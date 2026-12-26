"""Forward migration and restore rehearsal for populated local inventory schema.

Run with disposable PostgreSQL via tools.local only. Never connects to real DB.
"""
from datetime import date, datetime, timedelta, timezone
import secrets
import tempfile
from pathlib import Path
from uuid import uuid4

import stand  # adds repository root
import ops
from tools import local

FIELDS="id,tenant_id,unit_id,actor_id,request_id,arrival,departure,guests,state,expires_at,created_at"


def rows(db,tenant):
    return db.execute(f"SELECT {FIELDS} FROM axon_inventoryhold WHERE tenant_id=%s ORDER BY id",[tenant]).fetchall()


def verify(owner):
    local.manage(owner,"migrate","auth","--noinput","--verbosity=0")
    local.manage(owner,"migrate","sessions","--noinput","--verbosity=0")
    local.manage(owner,"migrate","--noinput","axon","0023_inventory_ledger","--verbosity=0")
    tenant,other,actor,old,old_request=uuid4(),uuid4(),uuid4(),uuid4(),uuid4()
    created=datetime(2030,1,10,5,tzinfo=timezone.utc)
    first=date(2030,1,12)
    expires=created+timedelta(minutes=15)
    with local.connect(owner) as db:
        for key,label in ((tenant,"migration-fixture"),(other,"other-fixture")):
            db.execute("INSERT INTO axon_organization (id,name,slug,enabled) VALUES (%s,%s,%s,true)",[key,label,label])
            db.execute("INSERT INTO axon_inventoryledger(id,tenant_id,start,\"end\",source) VALUES (%s,%s,%s,%s,'local_demo')",
                       [uuid4(),key,first,first+timedelta(days=31)])
        unit=db.execute("INSERT INTO axon_inventoryunit(tenant_id,code,category,capacity,in_service) VALUES (%s,'C301','comfort',3,true) RETURNING id",[tenant]).fetchone()[0]
        # Real auth/membership rows in the old schema, with deliberately synthetic identity.
        user=db.execute("INSERT INTO auth_user(password,last_login,is_superuser,username,first_name,last_name,email,is_staff,is_active,date_joined) VALUES ('!',NULL,false,'migration-test','','','',false,true,%s) RETURNING id",[created]).fetchone()[0]
        db.execute("INSERT INTO axon_membership(id,tenant_id,user_id,role,enabled) VALUES (%s,%s,%s,'admin',true)",[actor,tenant,user])
        for key,request,a,b,state,expiry in ((old,old_request,first,first+timedelta(days=2),"held",expires),
                (uuid4(),uuid4(),first+timedelta(days=5),first+timedelta(days=7),"confirmed",None)):
            db.execute(f"INSERT INTO axon_inventoryhold({FIELDS}) VALUES (%s,%s,%s,%s,%s,%s,%s,2,%s,%s,%s)",
                       [key,tenant,unit,actor,request,a,b,state,expiry,created])
        before=rows(db,tenant)
        assert len(before)==2

    local.manage(owner,"migrate","--noinput","axon","0024_inventory_replacement","--verbosity=0")
    with local.connect(owner) as db:
        assert rows(db,tenant)==before
        links=db.execute("SELECT replaces_id,replaces_state FROM axon_inventoryhold WHERE tenant_id=%s",[tenant]).fetchall()
        assert links==[(None,None),(None,None)]
    runtime=local.runtime_role(owner)
    new,new_request=uuid4(),uuid4()
    with local.connect(runtime) as db, db.transaction():
        db.execute("SELECT set_config('axon.tenant_id',%s,true)",[str(tenant)])
        db.execute("UPDATE axon_inventoryhold SET state='cancelled' WHERE tenant_id=%s AND id=%s",[tenant,old])
        db.execute(f"""INSERT INTO axon_inventoryhold({FIELDS},replaces_id,replaces_state)
                       VALUES (%s,%s,%s,%s,%s,%s,%s,2,'held',%s,%s,%s,'held')""",
                   [new,tenant,unit,actor,new_request,first+timedelta(days=1),first+timedelta(days=3),
                    expires,created+timedelta(minutes=1),old])
    with local.connect(owner) as db:
        after=rows(db,tenant)
        assert len(after)==3
        link=db.execute("SELECT replaces_id,replaces_state,expires_at FROM axon_inventoryhold WHERE id=%s",[new]).fetchone()
        assert link==(old,"held",expires)
        assert db.execute("SELECT state FROM axon_inventoryhold WHERE id=%s",[old]).fetchone()==("cancelled",)
        assert not ops.report(owner)["findings"]

    # Restore the actual replacement chain, not a fabricated empty schema.
    with tempfile.TemporaryDirectory(prefix="axon-replacement-dump-") as folder:
        dump=str(Path(folder)/"fixture.dump")
        ops._pg(owner,"pg_dump","-Fc","-d",owner["AXON_DB"],"-f",dump)
        with local.cluster(local.WIN_BIN) as target:
            role=dict(target,AXON_USER="axon_runtime",AXON_PASSWORD=secrets.token_hex(24))
            from psycopg import sql
            with local.connect(target) as db:
                db.execute(sql.SQL("CREATE ROLE axon_runtime LOGIN PASSWORD {}").format(sql.Literal(role["AXON_PASSWORD"])))
            ops._pg(target,"pg_restore","--exit-on-error","-d",target["AXON_DB"],dump)
            with local.connect(target) as db:
                assert rows(db,tenant)==after
                assert db.execute("SELECT replaces_id,replaces_state,expires_at FROM axon_inventoryhold WHERE id=%s",[new]).fetchone()==link
            with local.connect(role) as db:
                assert db.execute("SELECT count(*) FROM axon_inventoryhold").fetchone()==(0,)
                with db.transaction():
                    db.execute("SELECT set_config('axon.tenant_id',%s,true)",[str(other)])
                    assert db.execute("SELECT count(*) FROM axon_inventoryhold").fetchone()==(0,)
                with db.transaction():
                    db.execute("SELECT set_config('axon.tenant_id',%s,true)",[str(tenant)])
                    assert db.execute("SELECT count(*) FROM axon_inventoryhold").fetchone()==(3,)
            assert not ops.report(target)["findings"]
            assert not ops.role_problems(role)
    print("PASS: populated 0023 -> 0024, all old fields/states unchanged, nullable predecessor fields, "
          "restricted-role replacement preserving expiry, restored linked chain and tenant RLS")


if __name__=="__main__":
    with local.cluster(local.WIN_BIN) as source:
        verify(source)

