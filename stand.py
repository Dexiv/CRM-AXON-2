"""Disposable AXON stand. Run from this folder with the project's Python requirements."""
import json
import os
import secrets
import sys
import threading
import webbrowser
from pathlib import Path
from wsgiref.simple_server import make_server

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1] / "CRM-AXON-2"
sys.path.insert(0, str(REPO))
sys.dont_write_bytecode = True
os.environ["PYTHONDONTWRITEBYTECODE"] = "1"

from tools import local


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

    second = Organization.objects.create(name="Steppe Hostel", slug="steppe-hostel")
    boss = Membership.objects.create(tenant=second, role="admin",
                                     user=users.create_user(username="admin2", password=pin))
    with transaction.atomic():
        studio.change(second, boss, "hotel", {"action": "create", "template": "hotel", "revision": 0})
        studio.change(second, boss, "hotel", {"action": "publish", "revision": 1})
    publish_graph(second, boss, "hotel")
    staff(second, "staff2a", "staff2b")
    Membership.objects.create(user=admin.user, role="employee", tenant=second)


def initialize(owner, pin):
    owner["AXON_SIMULATOR"] = "0"
    local.manage(owner, "migrate", "--noinput", "--verbosity=0")
    local.manage(dict(owner, AXON_DEMO_PASSWORD=pin), "seed_demo")
    local.manage(dict(owner, LAB_PIN=pin), "shell", "--verbosity=0", "-c",
                 f"import sys;sys.path.insert(0,{str(HERE)!r});from stand import prepare;prepare()")
    runtime = local.runtime_role(owner)
    app = local.load_runtime(runtime)
    from django.conf import settings
    from django.urls import clear_url_caches
    settings.ROOT_URLCONF = "lab_urls"
    settings.CSRF_COOKIE_NAME = "axon_part1_csrf"
    settings.SESSION_COOKIE_NAME = "axon_part1_session"
    clear_url_caches()
    return app


def main():
    if not (HERE / "dist/index.html").is_file():
        raise SystemExit("Missing frontend. Run npm ci and npm run build.")
    print("Starting isolated PostgreSQL and AXON...", flush=True)
    pin = secrets.token_hex(6)
    with local.cluster(local.WIN_BIN) as owner:
        app = initialize(owner, pin)
        from django.db import connections
        try:
            with make_server("127.0.0.1", 0, app) as http:
                url = f"http://127.0.0.1:{http.server_port}/part1/"
                if "--verify" in sys.argv:
                    from verify import verify
                    worker = threading.Thread(target=http.serve_forever, daemon=True)
                    worker.start()
                    try:
                        verify(url, pin)
                    finally:
                        http.shutdown()
                        worker.join()
                else:
                    print(f"Open {url}\nDemo password for this run: {pin}\nCtrl+C stops AXON and discards the test database.", flush=True)
                    if "--no-browser" not in sys.argv:
                        webbrowser.open(url)
                    http.serve_forever()
        except KeyboardInterrupt:
            print("Stopping AXON.")
        finally:
            connections.close_all()


if __name__ == "__main__":
    main()
