"""Forward migration + restore of populated channel state on disposable PostgreSQL."""
import secrets
import json
import tempfile
from pathlib import Path
from uuid import uuid4

import stand
import ops
from tools import local


def verify(owner):
    from psycopg import sql, errors
    local.manage(owner,"migrate","--noinput","auth","--verbosity=0")
    local.manage(owner,"migrate","--noinput","sessions","--verbosity=0")
    local.manage(owner,"migrate","--noinput","axon","0024_inventory_replacement","--verbosity=0")
    tenant, other, profile, alternate, other_profile, channel, foreign = [uuid4() for _ in range(7)]
    fields = "id,tenant_id,profile_id,provider,account,enabled,review_topics,guest_choices,choice_epoch,collect_seconds"

    def rows(db):
        return db.execute(f"SELECT {fields} FROM axon_channel ORDER BY id").fetchall()

    def audits(db):
        return db.execute("SELECT id,tenant_id,actor_id,topic,payload,created_at FROM axon_audit ORDER BY id").fetchall()

    def rev(db,cid):
        return db.execute("SELECT config_revision FROM axon_channel WHERE id=%s",[cid]).fetchone()

    with local.connect(owner) as db:
        for key, name, p in ((tenant,"config-migrate-fixture",profile),(other,"config-foreign-fixture",other_profile)):
            db.execute("INSERT INTO axon_organization (id,slug,name,enabled) VALUES (%s,%s,%s,true)",[key,name,name])
            db.execute("INSERT INTO axon_profile (id,tenant_id,code,draft,draft_revision,active_id) VALUES (%s,%s,'hotel','{}'::jsonb,0,NULL)",[p,key])
        db.execute("INSERT INTO axon_profile (id,tenant_id,code,draft,draft_revision,active_id) VALUES (%s,%s,'sport','{}'::jsonb,0,NULL)",[alternate,tenant])
        for cid, org, p, acc in ((channel,tenant,profile,"99881"),(foreign,other,other_profile,"99882")):
            db.execute(f"INSERT INTO axon_channel ({fields}) VALUES (%s,%s,%s,'telegram',%s,true,true,false,7,3)",[cid,org,p,acc])
        before=rows(db)
        for topic, payload in (("channel.created", {"id":str(channel),"enabled":True}),
                               ("part1.channel_greeting", {"channel":str(channel),"text":"Legacy greeting"})):
            db.execute("INSERT INTO axon_audit(id,tenant_id,actor_id,topic,payload,created_at) VALUES (%s,%s,NULL,%s,%s::jsonb,%s)",
                       [uuid4(),tenant,topic,json.dumps(payload),"2026-01-01T00:00:00Z"])
        before_audit=audits(db)
        assert len(before)==2 and len(before_audit)==2
    runtime=local.runtime_role(owner)
    # Existing restricted grants also apply to the additive column.
    local.manage(owner,"migrate","--noinput","axon","0025_channel_config_revision","--verbosity=0")
    with local.connect(owner) as db:
        assert rows(db)==before and audits(db)==before_audit and rev(db,channel)==rev(db,foreign)==(0,)
    new=uuid4()
    with local.connect(runtime) as db:
        assert rows(db)==[]
        with db.transaction():
            db.execute("SELECT set_config('axon.tenant_id',%s,true)",[str(tenant)])
            assert rev(db,foreign) is None
            assert db.execute("UPDATE axon_channel SET enabled=false WHERE id=%s",[foreign]).rowcount==0
            # Existing clients inserting without the new column still work (server default).
            db.execute(f"INSERT INTO axon_channel ({fields}) VALUES (%s,%s,%s,'telegram','99883',false,false,false,0,0)",[new,tenant,profile])
            assert rev(db,new)==(0,)
            db.execute("UPDATE axon_channel SET collect_seconds=5 WHERE id=%s",[channel])
            assert rev(db,channel)==(1,)
            db.execute("UPDATE axon_channel SET collect_seconds=5 WHERE id=%s",[channel])
            assert rev(db,channel)==(2,)
            db.execute("UPDATE axon_channel SET profile_id=%s WHERE id=%s",[alternate,channel])
            db.execute("UPDATE axon_channel SET profile_id=%s WHERE id=%s",[profile,channel])
            assert rev(db,channel)==(4,)  # direct rebind/ABA invalidates observed profile config
            # A revision is database-only. Rollbacks don't consume it.
            try:
                with db.transaction():
                    db.execute("UPDATE axon_channel SET config_revision=99 WHERE id=%s",[channel])
            except errors.CheckViolation:
                pass
            else:
                raise AssertionError("Client forged config revision")
            try:
                with db.transaction():
                    db.execute("UPDATE axon_channel SET enabled=false WHERE id=%s",[channel])
                    assert rev(db,channel)==(5,)
                    raise ValueError("Synthetic rollback")
            except ValueError:
                assert rev(db,channel)==(4,)
    with local.connect(owner) as db:
        after=rows(db)
        assert len(after)==3 and rev(db,channel)==(4,) and rev(db,foreign)==(0,) and rev(db,new)==(0,)
        db.execute("INSERT INTO axon_audit(id,tenant_id,actor_id,topic,payload,created_at) VALUES (%s,%s,NULL,%s,%s::jsonb,%s)",
                   [uuid4(),tenant,"part1.channel_greeting",json.dumps({"channel":str(channel),"text":"New greeting","sequence":2}),"2020-01-01T00:00:00Z"])
        after_audit=audits(db)
        assert len(after_audit)==3
    with tempfile.TemporaryDirectory(prefix="axon-channel-revision-dump-") as folder:
        dump=str(Path(folder)/"fixture.dump")
        ops._pg(owner,"pg_dump","-Fc","-d",owner["AXON_DB"],"-f",dump)
        with local.cluster(local.WIN_BIN) as target:
            role=dict(target,AXON_USER="axon_runtime",AXON_PASSWORD=secrets.token_hex(24))
            with local.connect(target) as db:
                db.execute(sql.SQL("CREATE ROLE axon_runtime LOGIN PASSWORD {}").format(sql.Literal(role["AXON_PASSWORD"])))
            ops._pg(target,"pg_restore","--exit-on-error","-d",target["AXON_DB"],dump)
            with local.connect(target) as db:
                assert rows(db)==after and audits(db)==after_audit and rev(db,channel)==(4,) and rev(db,foreign)==(0,)
            with local.connect(role) as db,db.transaction():
                db.execute("SELECT set_config('axon.tenant_id',%s,true)",[str(tenant)])
                assert rev(db,foreign) is None
                assert db.execute("UPDATE axon_channel SET enabled=false WHERE id=%s",[channel]).rowcount==1
                assert rev(db,channel)==(5,)
            assert not ops.role_problems(role)
    # Reversal is supported for lab schema only, NOT mixed-version writers:
    # the dropped revision resets on reupgrade, so outstanding tokens must
    # be invalidated outside this test (restart/rotate signing key).
    local.manage(owner,"migrate","--noinput","axon","0024_inventory_replacement","--verbosity=0")
    with local.connect(owner) as db:
        assert rows(db)==after and audits(db)==after_audit
        assert not db.execute("SELECT 1 FROM information_schema.columns WHERE table_name='axon_channel' AND column_name='config_revision'").fetchone()
    local.manage(owner,"migrate","--noinput","axon","0025_channel_config_revision","--verbosity=0")
    with local.connect(owner) as db:
        assert rows(db)==after and audits(db)==after_audit and rev(db,channel)==(0,)
        db.execute("UPDATE axon_channel SET collect_seconds=collect_seconds WHERE id=%s",[channel])
        assert rev(db,channel)==(1,)
    print("PASS populated 0024→0025→0024→0025, channel/audit history preserved, restricted grants/RLS, DB default, trigger, rollback and restored trigger")


if __name__=="__main__":
    with local.cluster(local.WIN_BIN) as owner:
        verify(owner)
