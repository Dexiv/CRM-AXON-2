"""Fixture for a real cluster restart. No external services or client inputs."""
import json
from pathlib import Path
from subprocess import run, PIPE, STDOUT

from architecture.memory.reducer import Scope, Event, replay, context
from architecture.profiles.validator import load_profile
from architecture.exely import search, still_valid, normalize
from architecture.gate import submit
from architecture.test_flow import HOTEL, BINDING, DATE, payload
from dataclasses import replace

ID = "00000000-0000-0000-0000-000000000098"
SCOPE = Scope(ID,ID,ID,"hotel",1)
BASE = 1799553600
PREFIX = f"""
BEGIN;
SET LOCAL search_path = axon,pg_catalog;
SET LOCAL ROLE axon_runtime;
SET LOCAL axon.tenant_id='{ID}';
"""
PROFILE = load_profile(Path(__file__).parent/'profiles'/'hotel.json')
BIND = replace(BINDING,tenant=ID)


def execute(cmd, root, env, flags, script):
    result = run(cmd, cwd=root, env=env, creationflags=flags,
                 input=script.encode(), stdout=PIPE, stderr=STDOUT, timeout=12)
    if result.returncode:
        raise RuntimeError(result.stdout.decode('utf-8','replace'))
    return result.stdout.decode('utf-8').strip()


def sql_json(value):
    # Only fixed, repository-owned fixtures. Production uses bound parameters.
    return "'" + json.dumps(value,ensure_ascii=True).replace("'","''") + "'::jsonb"


def save(db):
    events = [
        ('fields',HOTEL),
        ('offer',dict(offer_id=ID,based_on=1,expires_at=BASE+60)),
        ('fields',dict(contact='tester@example.invalid')),
        ('consent',dict(offer_id=ID))]
    history = [(Event(SCOPE,'lab'+str(n),n,k,v),BASE+n) for n,(k,v) in enumerate(events,1)]
    q = search(replay(SCOPE,history[:1],PROFILE),BIND,DATE)
    old = normalize(q,payload(),http=200,observed=BASE+1,now=BASE+2,ttl=59).offers[0]
    db(f"""
    SET search_path=axon,pg_catalog;
    INSERT INTO organization VALUES ('{ID}','Hotel');
    INSERT INTO membership(id,tenant_id,user_id,role) VALUES ('{ID}','{ID}','{ID}','admin');
    """ + PREFIX + f"""
    INSERT INTO profile(id,tenant_id,name) VALUES ('{ID}','{ID}','hotel');
    INSERT INTO profile_version(id,tenant_id,profile_id,version,config,published_by)
    VALUES ('{ID}','{ID}','{ID}',1,{sql_json(PROFILE)},'{ID}');
    UPDATE profile SET active_version_id=id;
    INSERT INTO customer(id,tenant_id,display_name) VALUES ('{ID}','{ID}','test');
    INSERT INTO conversation(id,tenant_id,customer_id,profile_version_id)
    VALUES ('{ID}','{ID}','{ID}','{ID}');
    INSERT INTO request(id,tenant_id,conversation_id,revision) VALUES ('{ID}','{ID}','{ID}',2);
    INSERT INTO message(id,tenant_id,conversation_id,seq,channel,event_id,author,body)
    SELECT gen_random_uuid(),'{ID}','{ID}',n,'web','msg'||n,'client','synthetic '||n
    FROM generate_series(1,4) n WHERE n<>2;
    INSERT INTO request_revision(tenant_id,request_id,conversation_id,revision,stage_id,fields,source_message_id)
    SELECT tenant_id,'{ID}',conversation_id,1,'offered',{sql_json(HOTEL)},id FROM message WHERE seq=1;
    INSERT INTO request_revision(tenant_id,request_id,conversation_id,revision,stage_id,fields,source_message_id)
    SELECT tenant_id,'{ID}',conversation_id,2,'offered',{sql_json(HOTEL|events[2][1])},id FROM message WHERE seq=3;
    INSERT INTO source_snapshot(id,tenant_id,provider,property_key,query_hash,observed_at,valid_until,result,evidence)
    VALUES ('{ID}','{ID}','fixture','demo-property','lab',to_timestamp({BASE+1}),
    to_timestamp({BASE+60}),'available',{sql_json(json.loads(payload()))});
    INSERT INTO offer(id,tenant_id,request_id,revision,snapshot_id,item_key,rate_key,conditions,currency,
        line_count,total,created_at,expires_at)
    VALUES ('{ID}','{ID}','{ID}',1,'{ID}','room-t','rate-a','{{}}','KGS',1,{old.amount},
        to_timestamp({BASE+2}),to_timestamp({BASE+60}));
    INSERT INTO offer_line(tenant_id,offer_id,position,unit_key,amount)
    VALUES ('{ID}','{ID}',1,'stay',{old.amount});
    """ + "".join(f"""
    INSERT INTO case_event(tenant_id,request_id,conversation_id,seq,event_id,kind,payload,source_message_id,
        offer_id,recorded_at)
    VALUES ('{ID}','{ID}','{ID}',{e.seq},'{e.event_id}','{e.kind}',{sql_json(e.payload)},
        (SELECT id FROM message WHERE seq={e.seq}),
        CASE WHEN {e.seq} IN (2,4) THEN '{ID}'::uuid END,to_timestamp({t}));
    """ for e,t in history) + "COMMIT;")


def recover(db):
    doc = json.loads(db(PREFIX+"""
    SELECT json_build_object(
      'config',(SELECT config FROM profile_version),
      'source',(SELECT evidence FROM source_snapshot),
      'amount',(SELECT total::text FROM offer),
      'events',(SELECT json_agg(json_build_array(event_id,seq,kind,payload,
                         extract(epoch FROM recorded_at)::bigint) ORDER BY seq) FROM case_event));
    COMMIT;"""))
    history = [(Event(SCOPE,id_,n,k,v),t) for id_,n,k,v,t in doc['events']]
    state = replay(SCOPE,history,doc['config'])
    prior = replay(SCOPE,history[:1],doc['config'])
    old = normalize(search(prior,BIND,DATE),json.dumps(doc['source']),http=200,
                    observed=BASE+1,now=BASE+2,ttl=59).offers[0]
    now=BASE+10
    fresh = normalize(search(state,BIND,DATE),payload(),http=200,observed=now,now=now,ttl=60).offers[0]
    if (doc['config']!=PROFILE or str(old.amount)!=doc['amount'] or doc['amount']!='8500.00'
            or not still_valid(old,fresh,state,now) or context(state,now=BASE+61)['consented']):
        raise RuntimeError('Replayed state inconsistent')
    intent=submit(state,doc['config'],'offered',now=now,verified_offer_id=ID,
                  verified_seq=fresh.query.based_on,permitted=frozenset({'request'}))
    if intent.next_stage!='requested' or intent.consent_event!='lab4':
        raise RuntimeError('Consent lost')
    write = PREFIX + f"""
    WITH locked AS (
      SELECT c.tenant_id,c.id AS conversation_id,r.id AS request_id,r.revision
      FROM conversation c JOIN request r ON (r.tenant_id,r.conversation_id)=(c.tenant_id,c.id)
      WHERE c.mode='auto' AND c.epoch=0 AND r.revision=2 AND r.id='{ID}'
        AND (SELECT max(seq) FROM case_event WHERE request_id=r.id)={intent.expected_seq}
      FOR UPDATE OF c,r
    ), saved AS (
      INSERT INTO operation(tenant_id,request_id,offer_id,kind,action_key,state,receipt)
      SELECT tenant_id,request_id,'{ID}','request','accept-lab4','succeeded','ticket-1' FROM locked
      ON CONFLICT (tenant_id,action_key) DO NOTHING RETURNING request_id
    ), advanced AS (
      INSERT INTO request_revision(tenant_id,request_id,conversation_id,revision,stage_id,fields,source_message_id)
      SELECT v.tenant_id,v.request_id,v.conversation_id,3,'requested',v.fields,m.id
      FROM request_revision v JOIN saved USING(request_id)
      JOIN message m ON m.conversation_id=v.conversation_id AND m.seq=4
      WHERE v.revision=2 RETURNING request_id
    ) UPDATE request SET revision=3 WHERE id IN (SELECT request_id FROM advanced);
    COMMIT;
    """
    db(write)
    db(write)
    if db(PREFIX + """
        SELECT count(*) FROM operation o JOIN request r ON r.id=o.request_id
        JOIN request_revision v ON (v.request_id,v.revision)=(r.id,r.revision)
        WHERE v.stage_id='requested' AND o.kind='request' AND o.state='succeeded';
        COMMIT;""")!='1':
        raise RuntimeError('Expected one submitted request')
    print('PostgreSQL restart + profile, evidence, 4 events, consent, expiry and one submission passed')

