"""Disposable AXON stand. Run from this folder with the project's Python requirements."""
import json
import os
import secrets
import sys
import threading
import webbrowser
from pathlib import Path
from wsgiref.simple_server import WSGIServer, make_server


class StandServer(WSGIServer):
    # The card loads several panels at once; the default backlog of 5 made Windows refuse extra connections.
    request_queue_size = 64

HERE = Path(__file__).resolve().parent
# Inside the repository (CRM-AXON-2/part1) the CRM core is the parent folder; the old lab sat next to CRM-AXON-2.
REPO = HERE.parent if (HERE.parent / "axon").is_dir() else HERE.parents[1] / "CRM-AXON-2"
sys.path.insert(0, str(REPO))
sys.dont_write_bytecode = True
os.environ["PYTHONDONTWRITEBYTECODE"] = "1"

from tools import local

RUNTIME = None


def prepare():
    """Two organizations for the isolation stand: each has an administrator and two employees.

    demo is the administrator of Nomad Lab and an employee of Steppe Hostel, to check that
    switching the organization switches the role and clears the screens.
    """
    from django.contrib.auth import get_user_model
    from django.db import transaction
    from axon.models import Membership, Organization, Profile
    from axon import studio

    pin = os.environ["LAB_PIN"]
    users = get_user_model().objects
    graph = json.loads((HERE / "pipeline.json").read_text(encoding="utf-8-sig"))

    def publish_graph(tenant, actor, code):
        with transaction.atomic():
            profile = Profile.objects.get(tenant=tenant, code=code)
            saved = studio.change(tenant, actor, code, {
                "action": "save", "revision": profile.draft_revision,
                "config": {**profile.draft, "pipeline": graph}})
            studio.change(tenant, actor, code, {"action": "publish", "revision": saved.draft_revision})

    def staff(tenant, *names):
        for name in names:
            Membership.objects.create(user=users.create_user(username=name, password=pin),
                                      role="employee", tenant=tenant)

    admin = Membership.objects.get(user__username="demo")
    first = admin.tenant
    for code in ("hotel", "sport"):
        publish_graph(first, admin, code)
    staff(first, "employee", "employee_b")
    if not os.environ.get("LAB_EXPERIMENT"):
        # C01: a universal schema v2 profile, made and published through AXON's own builder.
        from general import create_general
        create_general(first, admin)

    second = Organization.objects.create(name="Steppe Hostel", slug="steppe-hostel")
    boss = Membership.objects.create(tenant=second, role="admin",
                                     user=users.create_user(username="admin2", password=pin))
    with transaction.atomic():
        studio.change(second, boss, "hotel", {"action": "create", "template": "hotel", "revision": 0})
        studio.change(second, boss, "hotel", {"action": "publish", "revision": 1})
    publish_graph(second, boss, "hotel")
    staff(second, "staff2a", "staff2b")
    Membership.objects.create(user=admin.user, role="employee", tenant=second)

    task = os.environ.get("LAB_EXPERIMENT")
    if task:
        # The participant starts from a confirmed default set: confirming it is not part of the task.
        from experiment import TASKS
        from scenarios import default_set, save
        code = TASKS[task]["code"]
        with transaction.atomic():
            draft = Profile.objects.get(tenant=first, code=code).draft
            save(first, admin, code, {"version": 0, "scenarios": default_set(code)}, studio.service(draft).valid)


def initialize(owner, pin):
    owner["AXON_SIMULATOR"] = "0"
    local.manage(owner, "migrate", "--noinput", "--verbosity=0")
    local.manage(dict(owner, AXON_DEMO_PASSWORD=pin), "seed_demo")
    extra = {key: os.environ[key] for key in ("LAB_EXPERIMENT",) if key in os.environ}
    local.manage(dict(owner, LAB_PIN=pin, **extra), "shell", "--verbosity=0", "-c",
                 f"import sys;sys.path.insert(0,{str(HERE)!r});from stand import prepare;prepare()")
    runtime = local.runtime_role(owner)
    import ops
    ops.check_runtime(runtime)
    global RUNTIME
    RUNTIME = runtime
    app = local.load_runtime(runtime)
    from django.conf import settings
    from django.urls import clear_url_caches
    settings.ROOT_URLCONF = "lab_urls"
    settings.CSRF_COOKIE_NAME = "axon_part1_csrf"
    settings.SESSION_COOKIE_NAME = "axon_part1_session"
    clear_url_caches()
    return app


def option(name, choices=None):
    if name not in sys.argv:
        return None
    value = sys.argv[sys.argv.index(name) + 1]
    if choices and value not in choices:
        raise SystemExit(f"{name}: expected one of {', '.join(choices)}")
    return value


def experiment_settings():
    """--experiment A|B --participant ID --interface wizard|direct. Results stay on this disk."""
    task = option("--experiment", ("A", "B"))
    if "--verify-experiment" in sys.argv:
        task = "A"
    if task is None:
        return None
    participant = option("--participant") or "AUTO"
    if not participant.replace("-", "").replace("_", "").isalnum():
        raise SystemExit("--participant: letters, digits, - and _ only")
    results = HERE / "results"
    results.mkdir(exist_ok=True)
    return {"LAB_EXPERIMENT": task, "LAB_PARTICIPANT": participant,
            "LAB_INTERFACE": option("--interface", ("wizard", "direct")) or "direct",
            "LAB_RESULTS": str(results / ("verify.csv" if "--verify-experiment" in sys.argv else "experiment.csv"))}


def record(owner, settings, started):
    local.manage(dict(owner, **settings, LAB_STARTED=started), "shell", "--verbosity=0", "-c",
                 f"import sys;sys.path.insert(0,{str(HERE)!r});from experiment import record;record()")


def main():
    if not (HERE / "dist/index.html").is_file():
        raise SystemExit("Missing frontend. Run npm ci and npm run build.")
    settings = experiment_settings()
    for key in [k for k in os.environ if k.startswith("LAB_")]:
        del os.environ[key]  # only this run's flags decide the mode
    print("Starting isolated PostgreSQL and AXON...", flush=True)
    pin = secrets.token_hex(6)
    with local.cluster(local.WIN_BIN) as owner:
        if settings:
            os.environ.update(settings)
        app = initialize(owner, pin)
        if "--ops-check" in sys.argv:
            return ops_check(owner)
        from datetime import datetime, timezone
        started = datetime.now(timezone.utc).isoformat()
        from django.db import connections
        try:
            with make_server("127.0.0.1", 0, app, server_class=StandServer) as http:
                url = f"http://127.0.0.1:{http.server_port}/part1/"
                if "--verify-experiment" in sys.argv:
                    from verify import verify_experiment
                    worker = threading.Thread(target=http.serve_forever, daemon=True)
                    worker.start()
                    try:
                        verify_experiment(url, pin)
                    finally:
                        http.shutdown()
                        worker.join()
                elif "--verify" in sys.argv:
                    from verify import verify
                    worker = threading.Thread(target=http.serve_forever, daemon=True)
                    worker.start()
                    def owner_sql(query):
                        with local.connect(owner) as db:
                            cursor = db.execute(query)
                            return cursor.fetchall() if cursor.description else None
                    # E04: the operator's team command needs one owner connection for its transaction.
                    owner_sql.connect = lambda: local.connect(owner)
                    try:
                        verify(url, pin, owner_sql)
                    finally:
                        http.shutdown()
                        worker.join()
                else:
                    # Telegram and the model only from part1/.env.stand, only here: automated runs never read it.
                    from stand_channels import start_manual
                    # The browser first: a process started later would inherit the channel and model secrets.
                    if "--no-browser" not in sys.argv:
                        webbrowser.open(url)
                    stop_channels = start_manual(HERE / ".env.stand", http.server_port)
                    print(f"Open {url}\nDemo password for this run: {pin}\nCtrl+C stops AXON and discards the test database.", flush=True)
                    try:
                        http.serve_forever()
                    finally:
                        stop_channels()
        except KeyboardInterrupt:
            print("Stopping AXON.")
        finally:
            connections.close_all()
            if settings:
                record(owner, settings, started)


def ops_check(owner):
    """Runtime role, RLS report and a restore into a fresh instance (main specification, 2.5 and 4.2)."""
    import tempfile
    import ops
    try:
        ops.check_runtime(owner)
    except RuntimeError as refused:
        print("Owner refused as expected:", refused, flush=True)
    else:
        raise AssertionError("the superuser owner must not be accepted as a runtime role")
    rep = ops.report(owner)
    ops.write(HERE / "results" / "ops-report.json", rep)
    assert not rep["findings"], rep["findings"]
    with tempfile.TemporaryDirectory(prefix="axon-dump-") as folder:
        restore = ops.restore_check(owner, folder)
    ops.write(HERE / "results" / "restore-report.json", restore)
    assert restore["counts_equal"] and restore["digests_equal"] and restore["report_equal"], restore
    assert not restore["runtime_problems"], restore
    print(f"RLS report: RLS and a policy on all {len(rep['tables'])} tenant tables, append-only triggers on "
          f"{len(ops.APPEND_ONLY)}; {len(rep['notes'])} tables use ENABLE without FORCE (owner bypass, see report)", flush=True)
    print(f"PASS: runtime role check, RLS report, restore into a clean instance in "
          f"{restore['dump_s'] + restore['restore_s']:.1f} s with equal rows, version digests and policies, isolation on the copy", flush=True)


def check_recorded():
    import csv
    path = HERE / "results" / "verify.csv"
    with path.open(encoding="utf-8-sig") as source:
        last = list(csv.DictReader(source))[-1]
    assert last["passed"] == last["total"] == "10", last
    assert last["publishes"] == "1" and int(last["rejected_checks"]) >= 1 and last["interface"] == "direct", last
    print("PASS: experiment mode, fixed interface, reference scored 10/10 by hidden checks, metrics recorded", flush=True)


if __name__ == "__main__":
    main()
    if "--verify-experiment" in sys.argv:
        check_recorded()
