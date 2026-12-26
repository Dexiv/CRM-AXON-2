"""Run AXON against a fresh loopback-only PostgreSQL cluster, always discarded on exit."""
import argparse
from contextlib import contextmanager
import os
from pathlib import Path
import secrets
import socket
import subprocess
import sys
import tempfile
from threading import Event, Thread
from uuid import uuid4
from wsgiref.simple_server import make_server

import psycopg
from psycopg import sql

ROOT = Path(__file__).resolve().parents[1]
WIN_BIN = Path(r"C:\Program Files\PostgreSQL\18\bin")
PERMISSIONS = """
    GRANT USAGE ON SCHEMA public TO axon_runtime;
    GRANT SELECT ON axon_inventoryledger, axon_inventoryunit TO axon_runtime;
    GRANT SELECT, INSERT ON axon_inventoryhold TO axon_runtime;
    GRANT UPDATE(state) ON axon_inventoryhold TO axon_runtime;
    GRANT SELECT ON axon_organization, axon_membership, auth_user, django_migrations TO axon_runtime;
    GRANT UPDATE(last_login) ON auth_user TO axon_runtime;
    GRANT SELECT, INSERT, UPDATE, DELETE ON django_session TO axon_runtime;
    GRANT SELECT, INSERT ON axon_message, axon_profileversion, axon_knowledgeedition, axon_audit, axon_caseevent, axon_offer,
        axon_submission, axon_dealtransition, axon_aftercare, axon_requestreading
        TO axon_runtime;
      GRANT USAGE ON SEQUENCE axon_requestreading_id_seq TO axon_runtime;
    GRANT SELECT, INSERT, UPDATE ON axon_profile, axon_customer, axon_conversation,
        axon_case, axon_outbox, axon_operation, axon_channel, axon_channelthread,
        axon_channelinput, axon_channelsource, axon_channeldelivery TO axon_runtime;
"""


@contextmanager
def cluster(bin_dir):
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith(("PG", "AXON_", "DJANGO_"))}
    env.update(AXON_LOCAL="1", AXON_FIXTURES="1", AXON_SIMULATOR="1", AXON_SECRET_KEY=secrets.token_urlsafe(64),
               AXON_DB="postgres", AXON_USER="axon_owner", AXON_PASSWORD=secrets.token_urlsafe(40),
               AXON_HOST="127.0.0.1", PYTHONUTF8="1", LC_ALL="C")
    with tempfile.TemporaryDirectory(prefix="axon-local-") as root:
        def pg(name, *args):
            exe = str(bin_dir / name) if bin_dir else name
            subprocess.run([exe, *args], cwd=root, check=True, env=env, stdout=subprocess.DEVNULL,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))

        password = Path(root) / "init.pass"
        password.write_text(env["AXON_PASSWORD"] + "\n", encoding="ascii")
        pg("initdb", "-D", "pg", "-U", env["AXON_USER"], "-E", "UTF8", "--locale=C",
           "-A", "scram-sha-256", "--pwfile=init.pass", "--no-sync")
        password.unlink()
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            env["AXON_PORT"] = str(sock.getsockname()[1])
        options = "-h 127.0.0.1 -p " + env["AXON_PORT"] + ("" if os.name == "nt" else " -k ''")
        try:
            pg("pg_ctl", "start", "-D", "pg", "-l", "test.log", "-w", "-t", "30", "-o", options)
        except subprocess.CalledProcessError:
            log = Path(root) / "test.log"
            if log.is_file():
                print(log.read_text(errors="replace")[-1500:], file=sys.stderr)
            raise
        try:
            yield env
        finally:
            pg("pg_ctl", "stop", "-D", "pg", "-m", "fast", "-w")


def connect(env):
    return psycopg.connect(host=env["AXON_HOST"], port=env["AXON_PORT"], dbname=env["AXON_DB"],
                           user=env["AXON_USER"], password=env["AXON_PASSWORD"], autocommit=True)


def runtime_role(owner):
    runtime = dict(owner, AXON_USER="axon_runtime", AXON_PASSWORD=secrets.token_urlsafe(40))
    with connect(owner) as db:
        db.execute(sql.SQL("CREATE ROLE axon_runtime LOGIN PASSWORD {}").format(sql.Literal(runtime["AXON_PASSWORD"])))
        db.execute(PERMISSIONS)
        print("PostgreSQL", db.execute("SHOW server_version").fetchone()[0], flush=True)
    return runtime


def check_isolation(owner, runtime):
    tenants = [uuid4(), uuid4()]
    with connect(owner) as db:
        for tenant in tenants:
            db.execute("INSERT INTO axon_organization(id, name, slug, enabled) VALUES (%s,'test',%s,true)",
                       (tenant, str(tenant)))

    with connect(runtime) as db:
        def check_rows(expected):
            if db.execute("SELECT tenant_id FROM axon_customer").fetchall() != expected:
                raise RuntimeError("Unexpected tenant visibility")

        def add_customer(tenant):
            db.execute("""INSERT INTO axon_customer(id, tenant_id, name, contacts, entitlements)
                          VALUES (%s, %s, 'test', '{}', '[]')""", (uuid4(), tenant))

        @contextmanager
        def denied(reason):
            try:
                with db.transaction():
                    yield
            except psycopg.errors.InsufficientPrivilege:
                return
            raise RuntimeError(reason)

        check_rows([])
        with denied("Write without a tenant was accepted"):
            add_customer(tenants[0])
        with denied("Runtime can modify the access registry"):
            db.execute("UPDATE axon_membership SET enabled=true WHERE false")
        for tenant, other in (tenants, tenants[::-1]):
            with db.transaction():
                db.execute("SELECT set_config('axon.tenant_id', %s, true)", (str(tenant),))
                check_rows([])
                add_customer(tenant)
                check_rows([(tenant,)])
                with denied("Cross-tenant INSERT accepted"):
                    add_customer(other)
                with denied("Cross-tenant UPDATE accepted"):
                    db.execute("UPDATE axon_customer SET tenant_id=%s", (other,))
            check_rows([])
    print("RLS OK: runtime role, two organizations, isolated reads/writes, transaction reset", flush=True)


def manage(env, *args):
    subprocess.run([sys.executable, "manage.py", *args], cwd=ROOT, env=env, check=True)


def load_runtime(runtime):
    """Initialize Django with only the restricted role in this process."""
    sys.path.insert(0, str(ROOT))
    for key in list(os.environ):
        if key.upper().startswith(("AXON_", "DJANGO_")):
            del os.environ[key]
    os.environ.update(runtime, DJANGO_SETTINGS_MODULE="axon.settings")
    from axon.wsgi import application
    return application


@contextmanager
def pending_recovery(organization):
    """Local supervisor. The worker uses its own connection and never delivers messages."""
    from django.db import connection, connections
    from axon.management.commands.recover_pending import recover_batch

    stop = Event()

    def supervise():
        while not stop.is_set():
            try:
                with connection.cursor() as cursor:
                    cursor.execute("SET lock_timeout = '750ms'")
                    cursor.execute("SET statement_timeout = '2s'")
                count = recover_batch(organization, stop=stop)
                if count:
                    print(f"Recovered pending turns: {count}", flush=True)
            except Exception as error:
                # The next tick opens a fresh connection. Never print SQL parameters or guest text.
                print(f"Recovery unavailable ({type(error).__name__}), retrying.", file=sys.stderr, flush=True)
            finally:
                connections.close_all()
            stop.wait(1)

    worker = Thread(target=supervise, name="axon-local-recovery", daemon=True)
    worker.start()
    try:
        yield worker
    finally:
        stop.set()
        worker.join()


def serve(runtime):
    load_runtime(runtime)
    from django.core.management import call_command

    # Keep server and recovery in a single process. No duplicate supervisor on reload.
    with pending_recovery("nomad-lab"):
        call_command("runserver", "127.0.0.1:8000", use_reloader=False)


def live_check(runtime, password):
    from smoke import run, run_channels

    application = load_runtime(dict(runtime, AXON_DEMO_PASSWORD=password))

    with make_server("127.0.0.1", 0, application) as web:
        thread = Thread(target=web.serve_forever, daemon=True)
        thread.start()
        try:
            run(web.server_port, test_pipeline=True)
            run_channels(web.server_port)
        finally:
            web.shutdown()
            thread.join()
    with connect(runtime) as db:
        tenant, = db.execute("SELECT id FROM axon_organization WHERE slug='nomad-lab'").fetchone()
        for scope, expected in ((None, 0), (tenant, 2), (uuid4(), 0), (None, 0)):
            with db.transaction():
                if scope:
                    db.execute("SELECT set_config('axon.tenant_id', %s, true)", (str(scope),))
                count, = db.execute("SELECT count(*) FROM axon_dealtransition").fetchone()
                if count != expected:
                    raise RuntimeError("Unexpected deal journal visibility")
        print("RLS OK: deal history isolated across tenant scopes", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("serve", "test", "smoke"))
    parser.add_argument("--simulator", action="store_true", help="Serve legacy synthetic language rules")
    parser.add_argument("--bin", type=Path, help="PostgreSQL bin directory")
    args = parser.parse_args()
    if args.mode == "serve" and len(os.getenv("AXON_DEMO_PASSWORD", "")) < 12:
        parser.error("Set AXON_DEMO_PASSWORD (12+ characters) for the temporary demo account")
    bin_dir = args.bin.resolve() if args.bin else (WIN_BIN if os.name == "nt" and WIN_BIN.is_dir() else None)
    # psycopg also reads libpq settings from this process.
    for key in list(os.environ):
        if key.upper().startswith("PG"):
            del os.environ[key]
    with cluster(bin_dir) as owner:
        if args.mode == "serve":
            owner["AXON_SIMULATOR"] = "1" if args.simulator else "0"
            print("Legacy language simulator." if args.simulator else
                  "Model route, offline. Use test_chat with scripted proposals or the structured form.", flush=True)
        if args.mode == "test":
            manage(owner, "makemigrations", "--check", "--dry-run")
            manage(owner, "check")
        manage(owner, "migrate", "--noinput")
        runtime = runtime_role(owner)
        if args.mode == "test":
            check_isolation(owner, runtime)
            manage(owner, "test", "axon", "--noinput")
            return
        password = secrets.token_urlsafe(24) if args.mode == "smoke" else os.environ["AXON_DEMO_PASSWORD"]
        extra = ["--studio"] if args.mode == "serve" and not args.simulator else []
        manage(dict(owner, AXON_DEMO_PASSWORD=password), "seed_demo", *extra)
        if args.mode == "smoke":
            live_check(runtime, password)
            return
        print("Temporary DB. Stop with Ctrl+C to discard all demo data.", flush=True)
        serve(runtime)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        pass

