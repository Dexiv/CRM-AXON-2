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
    from django.db import transaction
    from axon.models import Membership, Profile
    from axon import studio

    admin = Membership.objects.get(user__username="demo")
    graph = json.loads((HERE / "pipeline.json").read_text(encoding="utf-8-sig"))
    for code in ("hotel", "sport"):
        with transaction.atomic():
            obj = admin.tenant
            profile = Profile.objects.get(tenant=obj, code=code)
            saved = studio.change(obj, admin, code, {
                "action": "save", "revision": profile.draft_revision,
                "config": {**profile.draft, "pipeline": graph}})
            studio.change(obj, admin, code, {"action": "publish", "revision": saved.draft_revision})


def initialize(owner, pin):
    owner["AXON_SIMULATOR"] = "0"
    local.manage(owner, "migrate", "--noinput", "--verbosity=0")
    local.manage(dict(owner, AXON_DEMO_PASSWORD=pin), "seed_demo")
    local.manage(owner, "shell", "--verbosity=0", "-c",
                 f"import sys;sys.path.insert(0,{str(HERE)!r});from stand import prepare;prepare()")
    runtime = local.runtime_role(owner)
    command = (
        "import os; from django.contrib.auth import get_user_model; "
        "from axon.models import Membership,Organization; "
        "u=get_user_model().objects.create_user(username='employee',password=os.environ['LAB_PIN']); "
        "Membership.objects.create(user=u,role='employee',tenant=Organization.objects.get(slug='nomad-lab'))"
    )
    local.manage(dict(owner, LAB_PIN=pin), "shell", "--verbosity=0", "-c", command)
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
