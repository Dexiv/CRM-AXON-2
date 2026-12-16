-- Standalone design fixture. Only in a fresh, disposable PostgreSQL cluster.
BEGIN;
CREATE ROLE axon_runtime NOLOGIN NOSUPERUSER NOBYPASSRLS;
CREATE SCHEMA axon;
REVOKE ALL ON SCHEMA axon FROM PUBLIC;
GRANT USAGE ON SCHEMA axon TO axon_runtime;
SET LOCAL search_path = axon, pg_catalog;

CREATE TABLE organization (
    tenant_id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    name text NOT NULL CHECK (btrim(name) <> '')
);

CREATE TABLE membership (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id uuid NOT NULL REFERENCES organization,
    user_id uuid NOT NULL, -- authentication service subject
    role text NOT NULL CHECK (role IN ('admin','employee')),
    enabled boolean NOT NULL DEFAULT true,
    UNIQUE (tenant_id,id), UNIQUE (tenant_id,user_id)
);

CREATE TABLE profile (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id uuid NOT NULL REFERENCES organization,
    name text NOT NULL,
    draft jsonb NOT NULL DEFAULT '{}' CHECK (jsonb_typeof(draft)='object'),
    draft_revision bigint NOT NULL DEFAULT 0 CHECK (draft_revision >= 0),
    active_version_id uuid,
    UNIQUE (tenant_id,id)
);

CREATE TABLE profile_version (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id uuid NOT NULL,
    profile_id uuid NOT NULL,
    version int NOT NULL CHECK (version > 0),
    config jsonb NOT NULL CHECK (jsonb_typeof(config)='object'),
    published_by uuid NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE (tenant_id,id), UNIQUE (tenant_id,profile_id,id),
    UNIQUE (tenant_id,profile_id,version),
    FOREIGN KEY (tenant_id,profile_id) REFERENCES profile(tenant_id,id),
    FOREIGN KEY (tenant_id,published_by) REFERENCES membership(tenant_id,id)
);
ALTER TABLE profile ADD FOREIGN KEY (tenant_id,id,active_version_id)
    REFERENCES profile_version(tenant_id,profile_id,id);

CREATE TABLE customer (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id uuid NOT NULL REFERENCES organization,
    display_name text NOT NULL,
    contacts jsonb NOT NULL DEFAULT '{}' CHECK (jsonb_typeof(contacts)='object'),
    UNIQUE (tenant_id,id)
);
CREATE INDEX customer_lookup ON customer (tenant_id, lower(display_name) text_pattern_ops);

CREATE TABLE conversation (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id uuid NOT NULL,
    customer_id uuid NOT NULL,
    profile_version_id uuid NOT NULL,
    mode text NOT NULL DEFAULT 'auto' CHECK (mode IN ('auto','waiting','human')),
    owner_id uuid,
    epoch bigint NOT NULL DEFAULT 0 CHECK (epoch >= 0),
    CHECK ((mode='human')=(owner_id IS NOT NULL)),
    UNIQUE (tenant_id,id),
    FOREIGN KEY (tenant_id,customer_id) REFERENCES customer(tenant_id,id),
    FOREIGN KEY (tenant_id,profile_version_id) REFERENCES profile_version(tenant_id,id),
    FOREIGN KEY (tenant_id,owner_id) REFERENCES membership(tenant_id,id)
);
CREATE INDEX customer_conversations ON conversation(tenant_id,customer_id);
CREATE INDEX owner_queue ON conversation(tenant_id,mode,owner_id);

CREATE TABLE message (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id uuid NOT NULL,
    conversation_id uuid NOT NULL,
    seq bigint NOT NULL CHECK (seq > 0),
    channel text NOT NULL,
    event_id text NOT NULL CHECK (btrim(event_id)<>''),
    author text NOT NULL CHECK (author IN ('client','assistant','employee','system')),
    employee_id uuid,
    body text NOT NULL CHECK (char_length(body) BETWEEN 1 AND 8000),
    created_at timestamptz NOT NULL DEFAULT now(),
    CHECK ((author='employee')=(employee_id IS NOT NULL)),
    UNIQUE (tenant_id,conversation_id,id),
    UNIQUE (tenant_id,conversation_id,seq),
    UNIQUE (tenant_id,channel,event_id),
    FOREIGN KEY (tenant_id,conversation_id) REFERENCES conversation(tenant_id,id),
    FOREIGN KEY (tenant_id,employee_id) REFERENCES membership(tenant_id,id)
);

-- Mutable pointer and immutable state history. Insert both before commit.
CREATE TABLE request (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id uuid NOT NULL,
    conversation_id uuid NOT NULL,
    revision bigint NOT NULL DEFAULT 1 CHECK (revision>0),
    created_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE (tenant_id,id), UNIQUE (tenant_id,id,conversation_id),
    FOREIGN KEY (tenant_id,conversation_id) REFERENCES conversation(tenant_id,id)
);
CREATE INDEX conversation_requests ON request(tenant_id,conversation_id,created_at DESC);

CREATE TABLE request_revision (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id uuid NOT NULL,
    request_id uuid NOT NULL,
    conversation_id uuid NOT NULL,
    revision bigint NOT NULL CHECK (revision>0),
    stage_id text NOT NULL CHECK (btrim(stage_id)<>''),
    assignee_id uuid,
    fields jsonb NOT NULL CHECK (jsonb_typeof(fields)='object'),
    source_message_id uuid,
    editor_id uuid,
    created_at timestamptz NOT NULL DEFAULT now(),
    CHECK (source_message_id IS NOT NULL OR editor_id IS NOT NULL),
    UNIQUE (tenant_id,request_id,revision),
    FOREIGN KEY (tenant_id,request_id,conversation_id) REFERENCES request(tenant_id,id,conversation_id),
    FOREIGN KEY (tenant_id,conversation_id,source_message_id) REFERENCES message(tenant_id,conversation_id,id),
    FOREIGN KEY (tenant_id,assignee_id) REFERENCES membership(tenant_id,id),
    FOREIGN KEY (tenant_id,editor_id) REFERENCES membership(tenant_id,id)
);
ALTER TABLE request ADD FOREIGN KEY (tenant_id,id,revision)
    REFERENCES request_revision(tenant_id,request_id,revision)
    DEFERRABLE INITIALLY DEFERRED;
CREATE INDEX stage_queue ON request_revision(tenant_id,stage_id,assignee_id,created_at DESC);

CREATE TABLE source_snapshot (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id uuid NOT NULL REFERENCES organization,
    provider text NOT NULL,
    property_key text NOT NULL,
    query_hash text NOT NULL,
    observed_at timestamptz NOT NULL,
    valid_until timestamptz NOT NULL,
    result text NOT NULL CHECK (result IN ('available','unavailable','unknown')),
    evidence jsonb NOT NULL CHECK (jsonb_typeof(evidence)='object'),
    CHECK (valid_until>=observed_at),
    UNIQUE (tenant_id,id)
);
CREATE INDEX snapshot_lookup ON source_snapshot(tenant_id,provider,property_key,query_hash,observed_at DESC);

-- Only actionable offers. Negative and uncertain lookups remain in source_snapshot.
CREATE TABLE offer (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id uuid NOT NULL,
    request_id uuid NOT NULL,
    revision bigint NOT NULL,
    snapshot_id uuid NOT NULL,
    item_key text NOT NULL,
    rate_key text NOT NULL,
    conditions jsonb NOT NULL CHECK (jsonb_typeof(conditions)='object'),
    currency text NOT NULL CHECK (currency ~ '^[A-Z]{3}$'),
    line_count int NOT NULL CHECK (line_count>0),
    total numeric(18,2) NOT NULL CHECK (total>=0 AND total<'Infinity'::numeric),
    created_at timestamptz NOT NULL DEFAULT now(),
    expires_at timestamptz NOT NULL,
    CHECK (expires_at>created_at),
    UNIQUE (tenant_id,id), UNIQUE (tenant_id,request_id,id),
    FOREIGN KEY (tenant_id,request_id,revision) REFERENCES request_revision(tenant_id,request_id,revision),
    FOREIGN KEY (tenant_id,snapshot_id) REFERENCES source_snapshot(tenant_id,id)
);
CREATE INDEX offers_by_request ON offer(tenant_id,request_id,revision);
CREATE FUNCTION check_source() RETURNS trigger LANGUAGE plpgsql SET search_path=axon,pg_catalog AS $$
BEGIN
    IF NOT EXISTS (SELECT FROM source_snapshot WHERE tenant_id=NEW.tenant_id AND id=NEW.snapshot_id
        AND result='available' AND observed_at<=NEW.created_at AND valid_until>=NEW.expires_at) THEN
        RAISE EXCEPTION 'Offer requires valid positive evidence' USING ERRCODE='23514';
    END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER offer_source BEFORE INSERT ON offer FOR EACH ROW EXECUTE FUNCTION check_source();

CREATE TABLE offer_line (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id uuid NOT NULL,
    offer_id uuid NOT NULL,
    position int NOT NULL CHECK (position>0),
    unit_key text NOT NULL,
    amount numeric(18,2) NOT NULL CHECK (amount>'-Infinity'::numeric AND amount<'Infinity'::numeric),
    discount_rule text,
    CHECK ((amount<0)=(discount_rule IS NOT NULL) AND (discount_rule IS NULL OR btrim(discount_rule)<>'')),
    UNIQUE (tenant_id,offer_id,position),
    FOREIGN KEY (tenant_id,offer_id) REFERENCES offer(tenant_id,id)
);

CREATE FUNCTION check_total() RETURNS trigger LANGUAGE plpgsql SET search_path=axon,pg_catalog AS $$
DECLARE target uuid;
BEGIN
    IF TG_TABLE_NAME='offer' THEN target=NEW.id; ELSE target=NEW.offer_id; END IF;
    IF NOT EXISTS (
        SELECT FROM offer o JOIN offer_line l ON (l.tenant_id,l.offer_id)=(o.tenant_id,o.id)
        WHERE o.tenant_id=NEW.tenant_id AND o.id=target
        GROUP BY o.id HAVING sum(l.amount)=o.total AND count(*)=o.line_count AND max(l.position)=o.line_count
    ) THEN RAISE EXCEPTION 'Incomplete or inconsistent offer' USING ERRCODE='23514'; END IF;
    RETURN NULL;
END $$;
CREATE CONSTRAINT TRIGGER verify_offer AFTER INSERT ON offer
    DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION check_total();
CREATE CONSTRAINT TRIGGER verify_line AFTER INSERT ON offer_line
    DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION check_total();

CREATE TABLE case_event (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id uuid NOT NULL,
    request_id uuid NOT NULL,
    conversation_id uuid NOT NULL,
    seq bigint NOT NULL CHECK (seq>0),
    event_id text NOT NULL CHECK (btrim(event_id)<>'' AND length(event_id)<=128),
    kind text NOT NULL CHECK (kind IN ('fields','offer','consent','invalidate','handoff','take')),
    payload jsonb NOT NULL CHECK (jsonb_typeof(payload)='object'),
    source_message_id uuid,
    employee_id uuid,
    offer_id uuid,
    recorded_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    CHECK (kind<>'fields' OR source_message_id IS NOT NULL OR employee_id IS NOT NULL),
    CHECK (kind<>'consent' OR source_message_id IS NOT NULL),
    CHECK (kind<>'take' OR employee_id IS NOT NULL),
    CHECK ((kind IN ('offer','consent','invalidate'))=(offer_id IS NOT NULL)),
    CHECK (offer_id IS NULL OR (payload->>'offer_id') IS NOT DISTINCT FROM offer_id::text),
    UNIQUE (tenant_id,request_id,seq), UNIQUE (tenant_id,request_id,event_id),
    FOREIGN KEY (tenant_id,request_id,conversation_id) REFERENCES request(tenant_id,id,conversation_id),
    FOREIGN KEY (tenant_id,conversation_id,source_message_id) REFERENCES message(tenant_id,conversation_id,id),
    FOREIGN KEY (tenant_id,employee_id) REFERENCES membership(tenant_id,id),
    FOREIGN KEY (tenant_id,request_id,offer_id) REFERENCES offer(tenant_id,request_id,id)
);

CREATE TABLE operation (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id uuid NOT NULL,
    request_id uuid NOT NULL,
    offer_id uuid NOT NULL,
    kind text NOT NULL CHECK (kind IN ('request','reserve','manual_confirm')),
    action_key text NOT NULL CHECK (btrim(action_key)<>''),
    state text NOT NULL DEFAULT 'pending' CHECK (state IN ('pending','succeeded','failed','unknown')),
    decided_by uuid,
    receipt text,
    changed_at timestamptz NOT NULL DEFAULT now(),
    CHECK ((kind='manual_confirm')=(decided_by IS NOT NULL)),
    CHECK (state<>'succeeded' OR (receipt IS NOT NULL AND btrim(receipt)<>'')),
    UNIQUE (tenant_id,action_key),
    UNIQUE (tenant_id,offer_id,kind),
    FOREIGN KEY (tenant_id,request_id,offer_id) REFERENCES offer(tenant_id,request_id,id),
    FOREIGN KEY (tenant_id,decided_by) REFERENCES membership(tenant_id,id)
);
-- One unresolved or successful confirmation per request, manual or external.
CREATE UNIQUE INDEX one_confirmation ON operation(tenant_id,request_id)
    WHERE kind IN ('reserve','manual_confirm') AND state<>'failed';

CREATE FUNCTION check_transition() RETURNS trigger LANGUAGE plpgsql SET search_path=axon,pg_catalog AS $$
BEGIN
    IF NOT ((OLD.state='pending' AND NEW.state IN ('succeeded','failed','unknown'))
         OR (OLD.state='unknown' AND NEW.state IN ('succeeded','failed'))) THEN
        RAISE EXCEPTION 'Illegal operation transition' USING ERRCODE='23514';
    END IF;
    NEW.changed_at:=clock_timestamp();
    RETURN NEW;
END $$;
CREATE TRIGGER operation_transition BEFORE UPDATE ON operation FOR EACH ROW EXECUTE FUNCTION check_transition();

CREATE TABLE handoff (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id uuid NOT NULL,
    conversation_id uuid NOT NULL,
    reason text NOT NULL CHECK (btrim(reason)<>''),
    created_at timestamptz NOT NULL DEFAULT now(),
    accepted_by uuid,
    accepted_at timestamptz,
    closed_at timestamptz,
    CHECK ((accepted_by IS NULL)=(accepted_at IS NULL)),
    CHECK (accepted_at IS NULL OR accepted_at>=created_at),
    CHECK (closed_at IS NULL OR closed_at>=coalesce(accepted_at,created_at)),
    FOREIGN KEY (tenant_id,conversation_id) REFERENCES conversation(tenant_id,id),
    FOREIGN KEY (tenant_id,accepted_by) REFERENCES membership(tenant_id,id)
);
CREATE UNIQUE INDEX open_handoff ON handoff(tenant_id,conversation_id) WHERE closed_at IS NULL;

CREATE TABLE outbox (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id uuid NOT NULL,
    conversation_id uuid NOT NULL,
    epoch bigint NOT NULL CHECK (epoch>=0),
    event_key text NOT NULL CHECK (btrim(event_key)<>''),
    topic text NOT NULL,
    payload jsonb NOT NULL CHECK (jsonb_typeof(payload)='object'),
    state text NOT NULL DEFAULT 'queued' CHECK (state IN ('queued','leased','sent','cancelled','dead')),
    attempts int NOT NULL DEFAULT 0 CHECK (attempts>=0),
    due_at timestamptz NOT NULL DEFAULT now(),
    lease_id uuid,
    CHECK ((state='leased')=(lease_id IS NOT NULL)),
    UNIQUE (tenant_id,event_key),
    FOREIGN KEY (tenant_id,conversation_id) REFERENCES conversation(tenant_id,id)
);
CREATE INDEX dispatch_ready ON outbox(tenant_id,due_at,id) WHERE state IN ('queued','leased');

-- Structural permissions only. Membership and business policy are enforced by the service.
DO $$
DECLARE t text;
BEGIN
    FOR t IN SELECT tablename FROM pg_tables WHERE schemaname='axon' LOOP
        EXECUTE format('ALTER TABLE axon.%I ENABLE ROW LEVEL SECURITY',t);
        EXECUTE format('ALTER TABLE axon.%I FORCE ROW LEVEL SECURITY',t);
        EXECUTE format($policy$CREATE POLICY tenant_scope ON axon.%I TO axon_runtime
            USING (tenant_id=nullif(current_setting('axon.tenant_id',true),'')::uuid)
            WITH CHECK (tenant_id=nullif(current_setting('axon.tenant_id',true),'')::uuid)$policy$,t);
    END LOOP;
END $$;
GRANT SELECT ON ALL TABLES IN SCHEMA axon TO axon_runtime;
GRANT INSERT ON profile,profile_version,customer,conversation,message,request,request_revision,
    source_snapshot,offer,offer_line,case_event,operation,handoff,outbox TO axon_runtime;
GRANT UPDATE (name,draft,draft_revision,active_version_id) ON profile TO axon_runtime;
GRANT UPDATE (display_name,contacts) ON customer TO axon_runtime;
GRANT UPDATE (mode,owner_id,epoch) ON conversation TO axon_runtime;
GRANT UPDATE (revision) ON request TO axon_runtime;
GRANT UPDATE (state,receipt) ON operation TO axon_runtime;
GRANT UPDATE (accepted_by,accepted_at,closed_at) ON handoff TO axon_runtime;
GRANT UPDATE (state,attempts,due_at,lease_id) ON outbox TO axon_runtime;
COMMIT;

