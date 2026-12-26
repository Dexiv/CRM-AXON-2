"""Operations checks: the runtime role, the RLS and integrity report, a verified restore.

Implements blocks 2.5 and 4.2 of the main specification for the stand. Nothing here
changes CRM-AXON-2; every check runs against a PostgreSQL instance given by an env dict
in the format of tools.local.cluster.
"""
import json
import hashlib
import os
import subprocess
import time
from pathlib import Path

from tools import local

SCOPED = ("profile", "profileversion", "customer", "conversation", "case", "message",
          "caseevent", "offer", "operation", "audit", "outbox", "dealtransition", "submission",
          "knowledgeedition", "channel", "channelthread", "channelinput", "channelsource", "channeldelivery",
          "aftercare", "requestreading", "inventoryledger", "inventoryunit", "inventoryhold")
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


# Membership is security-significant even when its privileges are not inherited:
# a connection able to SET ROLE to an owner or BYPASSRLS role is not acceptable.
# Check both current_user and session_user (RESET ROLE is also possible).
ROLE_CHECK_SQL = """
SELECT EXISTS(SELECT 1 FROM pg_roles r WHERE r.rolsuper
              AND (pg_has_role(current_user,r.oid,'MEMBER') OR pg_has_role(session_user,r.oid,'MEMBER'))),
       EXISTS(SELECT 1 FROM pg_roles r WHERE r.rolbypassrls
              AND (pg_has_role(current_user,r.oid,'MEMBER') OR pg_has_role(session_user,r.oid,'MEMBER'))),
       (SELECT count(*) FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace
        WHERE n.nspname='public' AND c.relkind IN ('r','p') AND left(c.relname,5)='axon_'
          AND (pg_has_role(current_user,c.relowner,'MEMBER') OR pg_has_role(session_user,c.relowner,'MEMBER')))
"""


def role_problems(env):
    """Refuse direct OR inherited/assumable owner, superuser and BYPASSRLS."""
    with local.connect(env) as db:
        superuser, bypass, owned = db.execute(ROLE_CHECK_SQL).fetchone()
    problems = []
    if superuser:
        problems.append("superuser or membership")
    if bypass:
        problems.append("bypassrls or membership")
    if owned:
        problems.append(f"owns or can assume owner of {owned} axon tables")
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
                "SELECT c.relrowsecurity, c.relforcerowsecurity FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace WHERE n.nspname='public' AND c.relname = %s", ("axon_" + name,)).fetchone()
            policies = [{"name": pn, "roles": list(roles), "command": cmd, "permissive": permissive,
                         "using": qual, "check": check} for pn, roles, cmd, permissive, qual, check in db.execute(
                "SELECT policyname, roles, cmd, permissive, qual, with_check FROM pg_policies "
                "WHERE schemaname='public' AND tablename = %s ORDER BY policyname", ("axon_" + name,))]
            trigger_defs = [r[0] for r in db.execute(
                "SELECT pg_get_triggerdef(t.oid) FROM pg_trigger t JOIN pg_class c ON c.oid = t.tgrelid "
                "JOIN pg_namespace n ON n.oid=c.relnamespace WHERE n.nspname='public' "
                "AND c.relname = %s AND NOT t.tgisinternal ORDER BY t.tgname", ("axon_" + name,))]
            tables[name] = {"rls": enabled, "forced": forced, "policies": policies,
                            "triggers": len(trigger_defs), "trigger_defs": trigger_defs}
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


MAX_CONTENT_ROWS = 100_000  # the disposable restore check, not live workload


def content_digests(env):
    """Compare complete small-copy rows without bringing row payloads into Python.

    Both instances must be isolated and quiescent; intended only for the
    disposable rehearsal. Hashes stay in memory and are not written to reports.
    """
    from psycopg import sql
    result = {}
    with local.connect(env) as db:
        names = [r[0] for r in db.execute(
            "SELECT tablename FROM pg_tables WHERE schemaname='public' AND "
            "(left(tablename,5)='axon_' OR left(tablename,5)='auth_' OR left(tablename,7)='django_') "
            "ORDER BY tablename")]
        for name in names:
            table = sql.Identifier("public",name)
            count=db.execute(sql.SQL("SELECT count(*) FROM (SELECT 1 FROM {} LIMIT %s) bounded").format(table),
                             (MAX_CONTENT_ROWS+1,)).fetchone()[0]
            if count>MAX_CONTENT_ROWS:
                raise RuntimeError("restore_content_check_limit")
            h=hashlib.sha256()
            # PostgreSQL canonical jsonb text includes every column. Per-row
            # SHA-256 is fixed length, sorted including duplicates; no PII leaves DB.
            cur=db.execute(sql.SQL(
                "SELECT encode(sha256(convert_to(to_jsonb(t)::text,'UTF8')),'hex') AS row_hash "
                "FROM {} t ORDER BY row_hash").format(table))
            for row_hash, in cur:
                h.update(bytes.fromhex(row_hash))
            result[name]=h.hexdigest()
    return result


def _pg(owner, tool, *args):
    exe = str(local.WIN_BIN / tool) if os.name == "nt" else tool
    env = dict(owner, PGPASSWORD=owner["AXON_PASSWORD"])
    subprocess.run([exe, "-h", owner["AXON_HOST"], "-p", owner["AXON_PORT"], "-U", owner["AXON_USER"], *args],
                   check=True, env=env, stdout=subprocess.DEVNULL, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))


def canonical_trigger_def(value):
    """PG18 dump/restore may deparse this exact immutable terminal predicate
    with an array-level or element-level text cast. Those two SQL forms have
    the same typed constants. Only normalize this known equivalent rendering;
    never strip arbitrary casts, conditions or functions."""
    prefix="CREATE TRIGGER axon_outbox_terminal BEFORE UPDATE ON public.axon_outbox FOR EACH ROW WHEN "
    first="((ARRAY['sent'::character varying, 'cancelled'::character varying])::text[])"
    second="ARRAY[('sent'::character varying)::text, ('cancelled'::character varying)::text]"
    if value.startswith(prefix):
        value=value.replace(first,"(ARRAY['sent'::text, 'cancelled'::text])").replace(second,"ARRAY['sent'::text, 'cancelled'::text]")
    return value


def schema_value(report,name,key):
    value=report.get(name,{}).get(key)
    return [canonical_trigger_def(v) for v in value] if key=="trigger_defs" and isinstance(value,list) else value


def check_restored_outbox_guard(owner,runtime):
    """Exercise the normalized trigger's actual behavior on restored PG.
    This runs after content parity, in an isolated target disposable database.
    Both terminal states must refuse a re-open; no transport is invoked."""
    from uuid import uuid4
    from psycopg.errors import CheckViolation
    with local.connect(owner) as db:
        tenant,version=db.execute("SELECT tenant_id,id FROM axon_profileversion ORDER BY id LIMIT 1").fetchone()
    customer,chat=uuid4(),uuid4()
    with local.connect(runtime) as db,db.transaction():
        db.execute("SELECT set_config('axon.tenant_id',%s,true)",(str(tenant),))
        db.execute("INSERT INTO axon_customer(id,tenant_id,name,contacts,entitlements) VALUES (%s,%s,'restore probe','{}','[]')",(customer,tenant))
        db.execute("INSERT INTO axon_conversation(id,tenant_id,customer_id,version_id,mode,epoch,created_at) "
                   "VALUES (%s,%s,%s,%s,'auto',0,now())",(chat,tenant,customer,version))
        for terminal in ("sent","cancelled"):
            item=uuid4()
            db.execute("INSERT INTO axon_outbox(id,tenant_id,conversation_id,epoch,topic,event_key,payload,state,created_at) "
                       "VALUES (%s,%s,%s,0,'restore.probe',%s,'{}','queued',now())",(item,tenant,chat,str(item)))
            assert db.execute("UPDATE axon_outbox SET state=%s WHERE id=%s",(terminal,item)).rowcount==1
            try:
                with db.transaction():
                    db.execute("UPDATE axon_outbox SET state='queued' WHERE id=%s",(item,))
            except CheckViolation:
                pass
            else:
                raise RuntimeError("restore_terminal_trigger_failed")
            assert db.execute("SELECT state FROM axon_outbox WHERE id=%s",(item,)).fetchone()[0]==terminal
    return True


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
        source_content, target_content=content_digests(source),content_digests(target)
        if source_content != target_content:
            raise RuntimeError("restore_content_mismatch")
        source_report,target_report=report(source)["tables"],report(target)["tables"]
        report_differences=[{"table":name,"field":key}
            for name in sorted(set(source_report)|set(target_report))
            for key in sorted(set(source_report.get(name,{}))|set(target_report.get(name,{})))
            if schema_value(source_report,name,key)!=schema_value(target_report,name,key)]
        result = {
            "dump_s": round(dumped - started, 2), "restore_s": round(restored - dumped, 2),
            "dump_bytes": dump.stat().st_size,
            "counts_equal": source_counts == target_counts, "counts": target_counts,
            "digests_equal": digests(source) == digests(target),
            "content_equal": True, "content_tables": len(target_content),
            "report_equal": not report_differences,"report_differences":report_differences,
            "runtime_problems": role_problems(runtime),
        }
        result["terminal_guard_verified"]=check_restored_outbox_guard(target,runtime)
        local.check_isolation(target, runtime)
        result["isolation"] = "RLS OK on the restored instance"
    return result


def write(path, data):
    Path(path).parent.mkdir(exist_ok=True)
    Path(path).write_text(json.dumps(data, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
