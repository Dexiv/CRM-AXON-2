"""PostgreSQL boundaries for UUID relations, immutable history and tenant access."""
from django.db import migrations


# These names and field lists are the state at 0001, independent of live Python models.
SCOPED = (
    "profile", "profileversion", "customer", "conversation", "case", "message",
    "caseevent", "offer", "operation", "audit", "outbox",
)
APPEND_ONLY = ("profileversion", "message", "caseevent", "offer", "audit")
# tenant_id is always the first column on both sides of the additional FK.
REFERENCES = (
    ("profile", "id, active_id", "profileversion", "profile_id, id"),
    ("profileversion", "profile_id", "profile", "id"),
    ("profileversion", "published_by_id", "membership", "id"),
    ("conversation", "customer_id", "customer", "id"),
    ("conversation", "owner_id", "membership", "id"),
    ("conversation", "version_id", "profileversion", "id"),
    ("case", "conversation_id", "conversation", "id"),
    ("case", "assignee_id", "membership", "id"),
    ("message", "conversation_id", "conversation", "id"),
    ("message", "employee_id", "membership", "id"),
    ("caseevent", "case_id", "case", "id"),
    ("offer", "case_id", "case", "id"),
    ("operation", "case_id", "case", "id"),
    ("operation", "case_id, offer_id", "offer", "case_id, id"),
    ("audit", "actor_id", "membership", "id"),
    ("outbox", "conversation_id", "conversation", "id"),
)


def tenant_boundary(table):
    # The table owner handles migrations. Serve requests as a non-owner without BYPASSRLS.
    equal = "tenant_id = NULLIF(current_setting('axon.tenant_id', true), '')::uuid"
    return migrations.RunSQL(
        f"ALTER TABLE axon_{table} ENABLE ROW LEVEL SECURITY;"
        f"CREATE POLICY tenant_scope ON axon_{table} USING ({equal}) WITH CHECK ({equal});",
        f"DROP POLICY tenant_scope ON axon_{table};"
        f"ALTER TABLE axon_{table} DISABLE ROW LEVEL SECURITY;",
    )


def same_tenant(table, columns, target, keys):
    name = "scope_" + columns.replace(", ", "_")
    return migrations.RunSQL(
        f"ALTER TABLE axon_{table} ADD CONSTRAINT {name} FOREIGN KEY (tenant_id, {columns}) "
        f"REFERENCES axon_{target} (tenant_id, {keys});",
        f"ALTER TABLE axon_{table} DROP CONSTRAINT {name};",
    )


def prohibit(table, events):
    return migrations.RunSQL(
        f"CREATE TRIGGER axon_protected BEFORE {events} ON axon_{table} "
        "FOR EACH ROW EXECUTE FUNCTION axon_reject_history_change();",
        f"DROP TRIGGER axon_protected ON axon_{table};",
    )


def pin(table, columns):
    changed = " OR ".join(f"NEW.{key} IS DISTINCT FROM OLD.{key}" for key in columns)
    return migrations.RunSQL(
        f"CREATE TRIGGER axon_pin BEFORE UPDATE ON axon_{table} "
        f"FOR EACH ROW WHEN ({changed}) EXECUTE FUNCTION axon_reject_history_change();",
        f"DROP TRIGGER axon_pin ON axon_{table};",
    )


class Migration(migrations.Migration):
    dependencies = [("axon", "0001_initial")]
    operations = [
        *(same_tenant(*relation) for relation in REFERENCES),
        *(tenant_boundary(table) for table in SCOPED),
        migrations.RunSQL(
            """
            CREATE FUNCTION axon_reject_history_change() RETURNS trigger
            LANGUAGE plpgsql SET search_path=pg_catalog AS $$
            BEGIN
                RAISE EXCEPTION 'Immutable record or binding' USING ERRCODE='23514';
            END $$;
            """,
            "DROP FUNCTION axon_reject_history_change();",
        ),
        *(prohibit(table, "UPDATE OR DELETE") for table in APPEND_ONLY),
        prohibit("operation", "DELETE"),
        prohibit("outbox", "DELETE"),
        pin("conversation", ("tenant_id", "customer_id", "version_id", "created_at")),
        pin("case", ("tenant_id", "conversation_id")),
        pin("operation", ("tenant_id", "case_id", "offer_id", "action_key", "kind", "created_at")),
        pin("outbox", ("tenant_id", "conversation_id", "topic", "event_key", "payload", "epoch", "created_at")),
        migrations.RunSQL(
            """
            CREATE TRIGGER axon_outbox_terminal BEFORE UPDATE ON axon_outbox
                FOR EACH ROW WHEN (OLD.state IN ('sent', 'cancelled'))
                EXECUTE FUNCTION axon_reject_history_change();
            """,
            "DROP TRIGGER axon_outbox_terminal ON axon_outbox;",
        ),
        migrations.RunSQL(
            """
            CREATE FUNCTION axon_check_action_transition() RETURNS trigger
            LANGUAGE plpgsql SET search_path=pg_catalog AS $$
            BEGIN
                IF (OLD.state = 'pending' AND NEW.state IN ('succeeded', 'failed', 'unknown'))
                  OR (OLD.state = 'unknown' AND NEW.state IN ('succeeded', 'failed')) THEN
                    RETURN NEW;
                END IF;
                RAISE EXCEPTION 'Illegal operation transition' USING ERRCODE='23514';
            END $$;
            CREATE TRIGGER axon_operation_transition BEFORE UPDATE ON axon_operation
                FOR EACH ROW EXECUTE FUNCTION axon_check_action_transition();
            """,
            """
            DROP TRIGGER axon_operation_transition ON axon_operation;
            DROP FUNCTION axon_check_action_transition();
            """,
        ),
    ]

