"""Two concurrent psql actors and an observer. Called inside the disposable cluster."""
from subprocess import PIPE, STDOUT, Popen, run
import time

TENANT = '00000000-0000-0000-0000-000000000099'
PREFIX = f"""
BEGIN;
SET LOCAL search_path=axon,pg_catalog;
SET LOCAL ROLE axon_runtime;
SET LOCAL statement_timeout='10s';
SET LOCAL axon.tenant_id='{TENANT}';
"""
SEED = f"""
SET search_path=axon,pg_catalog;
INSERT INTO organization VALUES ('{TENANT}','Race lab');
INSERT INTO membership(id,tenant_id,user_id,role)
 SELECT tenant_id,tenant_id,gen_random_uuid(),'employee' FROM organization;
INSERT INTO profile(id,tenant_id,name) VALUES ('{TENANT}','{TENANT}','demo');
INSERT INTO profile_version(id,tenant_id,profile_id,version,config,published_by)
 VALUES ('{TENANT}','{TENANT}','{TENANT}',1,'{{}}','{TENANT}');
INSERT INTO customer(id,tenant_id,display_name) VALUES ('{TENANT}','{TENANT}','demo');
INSERT INTO conversation(id,tenant_id,customer_id,profile_version_id)
 VALUES ('{TENANT}','{TENANT}','{TENANT}','{TENANT}');
"""
RUNS = [
    ("handoff_before_reply",
     "UPDATE conversation SET mode='human',owner_id=tenant_id,epoch=epoch+1 WHERE mode='auto';",
     """WITH locked AS (SELECT * FROM conversation WHERE mode='auto' AND epoch=0 FOR UPDATE)
        INSERT INTO message(tenant_id,conversation_id,seq,channel,event_id,author,body)
        SELECT tenant_id,id,1,'web','old','assistant','stale' FROM locked RETURNING 'written';""",
     "SELECT count(*) FROM message WHERE event_id='old';", "0"),
    ("draft_compare_and_swap",
     "UPDATE profile SET draft_revision=1,draft='{\"winner\":1}' WHERE draft_revision=0;",
     "UPDATE profile SET draft_revision=1,draft='{\"winner\":2}' WHERE draft_revision=0 RETURNING 'written';",
     "SELECT draft->>'winner' FROM profile;", "1"),
    ("repeated_event",
     """INSERT INTO message(tenant_id,conversation_id,seq,channel,event_id,author,body)
        SELECT tenant_id,id,2,'web','M','client','Hello' FROM conversation;""",
     """INSERT INTO message(tenant_id,conversation_id,seq,channel,event_id,author,body)
        SELECT tenant_id,id,3,'web','M','client','Hello' FROM conversation
        ON CONFLICT (tenant_id,channel,event_id) DO NOTHING RETURNING 'written';""",
     "SELECT count(*) FROM message WHERE event_id='M';", "1")
]


def exercise(cmd, root, env, flags):
    opts = dict(cwd=root, env=env, creationflags=flags, stdout=PIPE, stderr=STDOUT)
    def query(sql):
        result = run(cmd + ['-c',sql],timeout=12,**opts)
        if result.returncode:
            raise RuntimeError(result.stdout)
        return result.stdout.decode().strip()
    query(SEED)
    for name, first, second, verify, expected in RUNS:
        with Popen(cmd, stdin=PIPE, **opts) as a:
            try:
                def await_state(condition):
                    until=time.monotonic()+6
                    while time.monotonic()<until:
                        if query("SELECT EXISTS(SELECT 1 FROM pg_stat_activity WHERE "+condition+");")=="t":
                            return
                        time.sleep(.04)
                    raise RuntimeError('missing concurrency barrier: '+name)
                a.stdin.write((PREFIX+"SET LOCAL application_name='axon_A';"+first+"\n").encode())
                a.stdin.flush()
                await_state("application_name='axon_A' AND state='idle in transaction'")
                with Popen(cmd+['-c',PREFIX+"SET LOCAL application_name='axon_B';"+second+'COMMIT;'],**opts) as b:
                    try:
                        await_state("application_name='axon_B' AND wait_event_type='Lock' AND cardinality(pg_blocking_pids(pid))>0")
                        log=a.communicate(b'COMMIT;\n',timeout=10)[0]
                        result=b.communicate(timeout=10)[0]
                        if a.returncode or b.returncode or b'written' in result:
                            raise RuntimeError((name,log,result))
                    finally:
                        if b.poll() is None:
                            b.kill()
            finally:
                if a.poll() is None:
                    a.kill()
        if query(PREFIX+verify+'COMMIT;')!=expected:
            raise RuntimeError(name)
        print(name,'passed')

