"""Run once after migrations, as the table owner: the runtime role, its grants and the RLS report.

The grants are the same list the stand uses (tools/local.py: PERMISSIONS); the checks are part1/ops.py.
Refuses to finish if any tenant table lacks RLS or a policy, or if the runtime role could bypass RLS.
"""
import os
import sys

from psycopg import sql

from tools import local
from tools.local import PERMISSIONS
import ops


def owner_env() -> dict[str, str]:
    return {"AXON_HOST": os.environ["AXON_HOST"], "AXON_PORT": os.environ.get("AXON_PORT", "5432"),
            "AXON_DB": os.environ["AXON_DB"], "AXON_USER": os.environ["AXON_OWNER_USER"],
            "AXON_PASSWORD": os.environ["AXON_OWNER_PASSWORD"]}


def provision(owner: dict[str, str], runtime_password: str) -> None:
    with local.connect(owner) as db:
        exists = db.execute("SELECT 1 FROM pg_roles WHERE rolname = 'axon_runtime'").fetchone()
        statement = ("ALTER ROLE axon_runtime LOGIN NOSUPERUSER NOBYPASSRLS NOCREATEROLE NOCREATEDB NOREPLICATION NOINHERIT PASSWORD {}" if exists
                     else "CREATE ROLE axon_runtime LOGIN NOSUPERUSER NOBYPASSRLS NOCREATEROLE NOCREATEDB NOREPLICATION NOINHERIT PASSWORD {}")
        db.execute(sql.SQL(statement).format(sql.Literal(runtime_password)))
        db.execute(PERMISSIONS)


def main() -> None:
    owner = owner_env()
    runtime_password = os.environ["AXON_PASSWORD"]
    provision(owner, runtime_password)
    report = ops.report(owner)
    if report["findings"]:
        print("RLS report findings:", "; ".join(report["findings"]), file=sys.stderr)
        sys.exit(1)
    ops.check_runtime(dict(owner, AXON_USER="axon_runtime", AXON_PASSWORD=runtime_password))
    print(f"axon_runtime ready; RLS and a policy on all {len(report['tables'])} checked tenant tables", flush=True)


if __name__ == "__main__":
    main()
