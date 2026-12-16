-- Disposable database only. Run with psql -X -v ON_ERROR_STOP=1.
BEGIN;
SET LOCAL search_path = axon,pg_catalog;
INSERT INTO organization(tenant_id,name) VALUES
 ('00000000-0000-0000-0000-000000000001','Hotel Lab'),
 ('00000000-0000-0000-0000-000000000002','Sport Lab');
INSERT INTO membership(id,tenant_id,user_id,role)
 SELECT tenant_id,tenant_id,gen_random_uuid(),'admin' FROM organization;

SET LOCAL ROLE axon_runtime;
DO $$
BEGIN
    IF EXISTS(SELECT FROM organization) THEN RAISE EXCEPTION 'Missing context must deny reads'; END IF;
END $$;
SET LOCAL axon.tenant_id='00000000-0000-0000-0000-000000000001';
DO $$
DECLARE
    a uuid := current_setting('axon.tenant_id')::uuid;
    b uuid := '00000000-0000-0000-0000-000000000002';
    p uuid := gen_random_uuid();
    v uuid := gen_random_uuid();
    c uuid := gen_random_uuid();
    t uuid := gen_random_uuid();
    m uuid := gen_random_uuid();
    r uuid := gen_random_uuid();
    s uuid := gen_random_uuid();
    o uuid := gen_random_uuid();
    alt uuid := gen_random_uuid();
    failed int := 0;
BEGIN
    IF (SELECT count(*) FROM organization)<>1 OR NOT EXISTS(SELECT FROM organization WHERE tenant_id=a)
       THEN RAISE EXCEPTION 'RLS read'; END IF;
    BEGIN
        INSERT INTO customer(tenant_id,display_name) VALUES (b,'Other');
    EXCEPTION WHEN insufficient_privilege THEN failed:=failed+1; END;
    INSERT INTO profile(id,tenant_id,name) VALUES (p,a,'Test');
    INSERT INTO profile_version(id,tenant_id,profile_id,version,config,published_by)
        VALUES(v,a,p,1,'{}',a),(alt,a,p,2,'{}',a);
    UPDATE profile SET active_version_id=v WHERE id=p;
    BEGIN
        UPDATE profile_version SET config='{}' WHERE id=v;
    EXCEPTION WHEN insufficient_privilege THEN failed:=failed+1; END;
    INSERT INTO customer(id,tenant_id,display_name) VALUES(c,a,'TEST');
    INSERT INTO conversation(id,tenant_id,customer_id,profile_version_id) VALUES(t,a,c,v);
    UPDATE profile SET active_version_id=alt WHERE id=p;
    IF NOT EXISTS(SELECT FROM conversation WHERE id=t AND profile_version_id=v)
        THEN RAISE EXCEPTION 'Version pin lost'; END IF;
    BEGIN
        UPDATE conversation SET owner_id=b,mode='human' WHERE id=t;
    EXCEPTION WHEN foreign_key_violation THEN failed:=failed+1; END;
    INSERT INTO message(id,tenant_id,conversation_id,seq,channel,event_id,author,body)
        VALUES(m,a,t,1,'web','M1','client',repeat('я',8000));
    BEGIN
        INSERT INTO message(tenant_id,conversation_id,seq,channel,event_id,author,body)
            VALUES(a,t,2,'web','M1','client','duplicate');
    EXCEPTION WHEN unique_violation THEN failed:=failed+1; END;
    BEGIN
        INSERT INTO message(tenant_id,conversation_id,seq,channel,event_id,author,body)
            VALUES(a,t,2,'web','M2','client',repeat('я',8001));
    EXCEPTION WHEN check_violation THEN failed:=failed+1; END;

    INSERT INTO request(id,tenant_id,conversation_id) VALUES(r,a,t);
    INSERT INTO request_revision(tenant_id,request_id,conversation_id,revision,stage_id,fields,source_message_id)
        VALUES(a,r,t,1,'offered','{"adults":2}',m);
    INSERT INTO source_snapshot(id,tenant_id,provider,property_key,query_hash,observed_at,valid_until,result,evidence)
        VALUES(s,a,'fixture','H1','Q1',now(),now()+interval '10 minutes','available','{}'),
              (alt,a,'fixture','H1','Q2',now(),now()+interval '10 minutes','unknown','{}');
    BEGIN
        INSERT INTO offer(tenant_id,request_id,revision,snapshot_id,item_key,rate_key,conditions,currency,total,line_count,expires_at)
            VALUES(a,r,1,alt,'Twin','demo','{}','KGS',8500,2,now()+interval '5 minutes');
    EXCEPTION WHEN check_violation THEN failed:=failed+1; END;
    BEGIN
        INSERT INTO offer(tenant_id,request_id,revision,snapshot_id,item_key,rate_key,conditions,currency,total,line_count,expires_at)
            VALUES(a,r,1,s,'Twin','demo','{}','KGS',8500,2,now()+interval '11 minutes');
    EXCEPTION WHEN check_violation THEN failed:=failed+1; END;
    INSERT INTO offer(id,tenant_id,request_id,revision,snapshot_id,item_key,rate_key,conditions,currency,total,line_count,expires_at)
        VALUES(o,a,r,1,s,'Twin','demo','{}','KGS',8500,2,now()+interval '5 minutes');
    INSERT INTO offer_line(tenant_id,offer_id,position,unit_key,amount)
        VALUES(a,o,1,'2027-01-10',4000),(a,o,2,'2027-01-11',4500);
    SET CONSTRAINTS ALL IMMEDIATE;
    BEGIN
        INSERT INTO offer_line(tenant_id,offer_id,position,unit_key,amount)
            VALUES(a,o,3,'extra',0);
    EXCEPTION WHEN check_violation THEN failed:=failed+1; END;
    BEGIN
        INSERT INTO offer_line(tenant_id,offer_id,position,unit_key,amount)
            VALUES(a,o,3,'fake discount',-500);
    EXCEPTION WHEN check_violation THEN failed:=failed+1; END;
    BEGIN
        SET CONSTRAINTS ALL DEFERRED;
        INSERT INTO offer(id,tenant_id,request_id,revision,snapshot_id,item_key,rate_key,conditions,currency,total,line_count,expires_at)
            VALUES(alt,a,r,1,s,'Twin','demo','{}','KGS',8500,1,now()+interval '5 minutes');
        INSERT INTO offer_line(tenant_id,offer_id,position,unit_key,amount) VALUES(a,alt,1,'stay',8000);
        SET CONSTRAINTS ALL IMMEDIATE;
    EXCEPTION WHEN check_violation THEN failed:=failed+1; END;

    INSERT INTO case_event(tenant_id,request_id,conversation_id,seq,event_id,kind,payload,source_message_id)
        VALUES(a,r,t,1,'E1','fields','{"adults":2}',m);
    BEGIN
        INSERT INTO case_event(tenant_id,request_id,conversation_id,seq,event_id,kind,payload,source_message_id)
            VALUES(a,r,t,2,'E1','fields','{"adults":3}',m);
    EXCEPTION WHEN unique_violation THEN failed:=failed+1; END;
    BEGIN
        INSERT INTO case_event(tenant_id,request_id,conversation_id,seq,event_id,kind,payload,offer_id)
            VALUES(a,r,t,2,'E2','offer','{"offer_id":"wrong"}',o);
    EXCEPTION WHEN check_violation THEN failed:=failed+1; END;
    INSERT INTO operation(tenant_id,request_id,offer_id,kind,action_key,state,receipt)
        VALUES(a,r,o,'request','K1','succeeded','LAB-01');
    BEGIN
        INSERT INTO operation(tenant_id,request_id,offer_id,kind,action_key)
            VALUES(a,r,o,'reserve','K1');
    EXCEPTION WHEN unique_violation THEN failed:=failed+1; END;
    BEGIN
        INSERT INTO operation(tenant_id,request_id,offer_id,kind,action_key,state)
            VALUES(a,r,o,'reserve','K2','succeeded');
    EXCEPTION WHEN check_violation THEN failed:=failed+1; END;
    INSERT INTO operation(tenant_id,request_id,offer_id,kind,action_key,state)
        VALUES(a,r,o,'reserve','K2','unknown');
    BEGIN
        INSERT INTO operation(tenant_id,request_id,offer_id,kind,action_key,state,decided_by,receipt)
            VALUES(a,r,o,'manual_confirm','K3','succeeded',a,'operator');
    EXCEPTION WHEN unique_violation THEN failed:=failed+1; END;

    BEGIN
        UPDATE operation SET state='pending' WHERE action_key='K2';
    EXCEPTION WHEN check_violation THEN failed:=failed+1; END;
    UPDATE operation SET state='failed',receipt='declined' WHERE action_key='K2';
    BEGIN
        UPDATE operation SET state='succeeded',receipt='second result' WHERE action_key='K2';
    EXCEPTION WHEN check_violation THEN failed:=failed+1; END;
    BEGIN
        UPDATE operation SET receipt='overwritten' WHERE action_key='K1';
    EXCEPTION WHEN check_violation THEN failed:=failed+1; END;
    INSERT INTO outbox(tenant_id,conversation_id,epoch,event_key,topic,payload)
        VALUES(a,t,0,'evt-1','reply','{}');
    BEGIN
        INSERT INTO outbox(tenant_id,conversation_id,epoch,event_key,topic,payload)
            VALUES(a,t,0,'evt-1','reply','{}');
    EXCEPTION WHEN unique_violation THEN failed:=failed+1; END;
    INSERT INTO handoff(tenant_id,conversation_id,reason) VALUES(a,t,'operation_unknown');
    BEGIN
        INSERT INTO handoff(tenant_id,conversation_id,reason) VALUES(a,t,'duplicate');
    EXCEPTION WHEN unique_violation THEN failed:=failed+1; END;
    UPDATE conversation SET mode='waiting',epoch=epoch+1 WHERE id=t;
    UPDATE outbox SET state='cancelled' WHERE conversation_id=t AND epoch=0 AND topic='reply';
    UPDATE handoff SET accepted_by=a,accepted_at=now() WHERE conversation_id=t;
    UPDATE conversation SET mode='human',owner_id=a,epoch=epoch+1 WHERE id=t;
    IF EXISTS(SELECT FROM outbox WHERE state='queued') OR NOT EXISTS(SELECT FROM conversation WHERE mode='human' AND epoch=2)
       THEN RAISE EXCEPTION 'Handoff failed'; END IF;
    IF failed<>20 THEN RAISE EXCEPTION 'Expected 20 blocked cases, got %',failed; END IF;
    RAISE NOTICE '20 negative cases blocked and positive hotel flow passed';
END $$;
SET LOCAL axon.tenant_id='00000000-0000-0000-0000-000000000002';
DO $$
BEGIN
    IF EXISTS(SELECT FROM message) OR EXISTS(SELECT FROM offer) OR EXISTS(SELECT FROM outbox)
       OR (SELECT count(*) FROM organization)<>1 THEN RAISE EXCEPTION 'Tenant switch failed'; END IF;
    UPDATE customer SET display_name='invalid';
    IF FOUND THEN RAISE EXCEPTION 'Foreign customer updated'; END IF;
    RAISE NOTICE 'Tenant switch passed';
END $$;
ROLLBACK;

