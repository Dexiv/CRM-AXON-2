"""Minimal, anonymous process/readiness probes; no guest data or diagnostics.

Liveness does not depend on the database. Readiness checks the code's installed
migration set and a least-privilege DB connection. It never pings providers;
provider and worker evidence is separate and tenant/admin-scoped.
"""
from functools import lru_cache

from django.db import connection, transaction
from django.http import JsonResponse
from django.views.decorators.http import require_safe

from ops import ROLE_CHECK_SQL, SCOPED


@lru_cache(maxsize=1)
def required_migrations():
    """Version-correct installed migration names, no DB query or hardcoded leaf.

    The current AXON build has no squashed replacements. A future squash should
    be handled explicitly rather than declaring an ambiguous migration set ready.
    """
    from django.db.migrations.loader import MigrationLoader
    loader = MigrationLoader(None, load=False)
    loader.load_disk()
    if any(m.replaces for m in loader.disk_migrations.values()):
        raise RuntimeError("squashed_migrations_require_review")
    expected=tuple(sorted(loader.disk_migrations))
    if not expected or not any(app=="axon" for app,_ in expected):
        raise RuntimeError("missing_migrations")
    return expected


def _status(value, status=200):
    reply = JsonResponse({"status": value}, status=status)
    reply["Cache-Control"] = "no-store"
    return reply


@require_safe
def live(request):
    return _status("live")


@require_safe
def ready(request):
    try:
        expected=required_migrations()
        slots=",".join(["(%s,%s)"]*len(expected))
        names=tuple("axon_"+name for name in SCOPED)
        # Connection timeout is defined by Django settings. A blocked catalog
        # read/migration must not occupy an HTTP worker indefinitely.
        with transaction.atomic(),connection.cursor() as cursor:
            cursor.execute("SET LOCAL statement_timeout = '1200ms'")
            cursor.execute("SET LOCAL lock_timeout = '800ms'")
            cursor.execute(ROLE_CHECK_SQL)
            if any(cursor.fetchone()):
                return _status("not_ready",503)
            cursor.execute("SELECT count(*) FROM (VALUES "+slots+") AS needed(app,name) "
                           "WHERE EXISTS (SELECT 1 FROM django_migrations m "
                           "WHERE m.app=needed.app AND m.name=needed.name)",
                           tuple(x for row in expected for x in row))
            if cursor.fetchone()[0]!=len(expected):
                return _status("not_ready",503)
            cursor.execute("""
                SELECT count(*) FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace
                WHERE n.nspname='public' AND c.relkind IN ('r','p') AND c.relname=ANY(%s)
                  AND c.relrowsecurity AND row_security_active(c.oid)
                  AND current_setting('row_security')='on'
                  AND has_table_privilege(current_user,c.oid,'SELECT')
                  AND EXISTS(SELECT 1 FROM pg_policy p WHERE p.polrelid=c.oid)
                """,[list(names)])
            if cursor.fetchone()[0]!=len(names):
                return _status("not_ready",503)
    except Exception:  # fail closed; internal SQL, roles, hostnames never leave the probe
        return _status("not_ready",503)
    return _status("ready")
