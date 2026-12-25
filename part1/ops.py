"""Operations checks: the runtime role, the RLS and integrity report, a verified restore.

Implements blocks 2.5 and 4.2 of the main specification for the stand. Nothing here
changes CRM-AXON-2; every check runs against a PostgreSQL instance given by an env dict
in the format of tools.local.cluster.
"""
import json
import os
import subprocess
import time
from pathlib import Path

from tools import local

SCOPED = ("profile", "profileversion", "customer", "conversation", "case", "message",
          "caseevent", "offer", "operation", "audit", "outbox", "dealtransition", "submission",
          "knowledgeedition", "channel", "channelthread", "channelinput", "channelsource", "channeldelivery",
          "aftercare", "requestreading")
# Migrations 0004 and 0011 protect the deal journal and the submission with axon_reject_history_change;
# 0017 and 0018 (AXON 0.77) protect aftercare and request readings with axon_protected.
APPEND_ONLY = ("profileversion", "message", "caseevent", "offer", "audit", "dealtransition", "submission",
               "aftercare", "requestreading")
# Tenant tables deliberately outside the RLS report. Any other table with a tenant column is a finding,
# so a table added by a later AXON release cannot slip past the report.
EXEMPT = {"membership": "access registry: read before the organization is chosen; the web role may only read it"}


def uncovered(tenant_tables, *, scoped=SCOPED, exempt=EXEMPT) -> list:
    """Tables with a tenant column that the report neither checks nor exempts."""
    return sorted(set(tenant_tables) - set(scoped) - set(exempt))


def role_problems(env):
    """Why a connection must not serve the application: superuser, BYPASSRLS or table owner."""
    with local.connect(env) as db:
        superuser, bypass = db.execute(
            "SELECT rolsuper, rolbypassrls FROM pg_roles WHERE rolname = current_user").fetchone()
        owned = db.execute("SELECT count(*) FROM pg_tables WHERE schemaname = 'public' "
                           "AND tablename LIKE 'axon\\_%' AND tableowner = current_user").fetchone()[0]
    problems = []
    if superuser:
        problems.append("superuser")
    if bypass:
        problems.append("bypassrls")
    if owned:
        problems.append(f"owns {owned} axon tables")
    return problems


def check_runtime(env):
    """Refuse to start on a role that would bypass row level security."""
    problems = role_problems(env)
    if problems:
        raise RuntimeError(f"Role {env['AXON_USER']} must not serve AXON: " + ", ".join(problems))


def report(owner):
    """RLS flags, policies and append-only triggers of every tenant table, plus runtime role attributes."""
    with local.connect(owner) as db:
        tables = {}
        for name in SCOPED:
            enabled, forced = db.execute(
                "SELECT relrowsecurity, relforcerowsecurity FROM pg_class WHERE relname = %s", ("axon_" + name,)).fetchone()
            policies = [{"name": n, "roles": list(r)} for n, r in db.execute(
                "SELECT policyname, roles FROM pg_policies WHERE tablename = %s ORDER BY policyname", ("axon_" + name,))]
            triggers = db.execute(
                "SELECT count(*) FROM pg_trigger t JOIN pg_class c ON c.oid = t.tgrelid "
                "WHERE c.relname = %s AND NOT t.tgisinternal", ("axon_" + name,)).fetchone()[0]
            tables[name] = {"rls": enabled, "forced": forced, "policies": policies, "triggers": triggers}
        role = db.execute("SELECT rolsuper, rolbypassrls, rolcanlogin FROM pg_roles WHERE rolname = 'axon_runtime'").fetchone()
        tenant_tables = [r[0].removeprefix("axon_") for r in db.execute(
            "SELECT table_name FROM information_schema.columns WHERE table_schema = 'public' "
            "AND table_name LIKE 'axon\\_%' AND column_name = 'tenant_id'")]
    findings = [f"{t}: tenant table not covered by the RLS report" for t in uncovered(tenant_tables)]
    findings += [f"{t}: RLS is off" for t, v in tables.items() if not v["rls"]]
    findings += [f"{t}: no policy" for t, v in tables.items() if not v["policies"]]
    findings += [f"{t}: no append-only trigger" for t in APPEND_ONLY if not tables[t]["triggers"]]
    notes = [f"{t}: ENABLE without FORCE, the table owner bypasses the policy" for t, v in tables.items() if v["rls"] and not v["forced"]]
    return {"tables": tables, "runtime_role": {"exists": role is not None, "superuser": role and role[0],
            "bypassrls": role and role[1], "login": role and role[2]}, "findings": findings, "notes": notes}


def counts(env):
    with local.connect(env) as db:
        names = [r[0] for r in db.execute("SELECT tablename FROM pg_tables WHERE schemaname = 'public' "
                                          "AND tablename LIKE 'axon\\_%' ORDER BY tablename")]
        return {n: db.execute(f'SELECT count(*) FROM public."{n}"').fetchone()[0] for n in names}


def digests(env):
    with local.connect(env) as db:
        return sorted(tuple(r) for r in db.execute("SELECT tenant_id::text, profile_id::text, number, digest FROM axon_profileversion"))


def _pg(owner, tool, *args):
    exe = str(local.WIN_BIN / tool) if os.name == "nt" else tool
    env = dict(owner, PGPASSWORD=owner["AXON_PASSWORD"])
    subprocess.run([exe, "-h", owner["AXON_HOST"], "-p", owner["AXON_PORT"], "-U", owner["AXON_USER"], *args],
                   check=True, env=env, stdout=subprocess.DEVNULL, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))


def restore_check(source, folder):
    """Dump the source, restore into a fresh instance, compare, and run the isolation check there."""
    dump = Path(folder) / "axon.dump"
    started = time.monotonic()
    _pg(source, "pg_dump", "-Fc", "-d", source["AXON_DB"], "-f", str(dump))
    dumped = time.monotonic()
    with local.cluster(local.WIN_BIN) as target:
        runtime = dict(target, AXON_USER="axon_runtime", AXON_PASSWORD=os.urandom(24).hex())
        with local.connect(target) as db:
            # The role comes before the data: the dump grants it privileges.
            db.execute(f"CREATE ROLE axon_runtime LOGIN PASSWORD '{runtime['AXON_PASSWORD']}'")
        _pg(target, "pg_restore", "--exit-on-error", "-d", target["AXON_DB"], str(dump))
        restored = time.monotonic()
        source_counts, target_counts = counts(source), counts(target)
        result = {
            "dump_s": round(dumped - started, 2), "restore_s": round(restored - dumped, 2),
            "dump_bytes": dump.stat().st_size,
            "counts_equal": source_counts == target_counts, "counts": target_counts,
            "digests_equal": digests(source) == digests(target),
            "report_equal": report(source)["tables"] == report(target)["tables"],
            "runtime_problems": role_problems(runtime),
        }
        local.check_isolation(target, runtime)
        result["isolation"] = "RLS OK on the restored instance"
    return result


def write(path, data):
    Path(path).parent.mkdir(exist_ok=True)
    Path(path).write_text(json.dumps(data, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
