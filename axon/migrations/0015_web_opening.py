"""Keep retry bindings on the existing RLS-protected conversation row."""
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("axon", "0014_message_groups")]
    operations = [
        migrations.AddField(model_name="conversation", name="opening_digest",
                            field=models.CharField(max_length=64, null=True, editable=False)),
        migrations.AddField(model_name="conversation", name="opening_browser",
                            field=models.CharField(max_length=64, null=True, editable=False)),
        migrations.AddConstraint(model_name="conversation", constraint=models.UniqueConstraint(
            fields=["tenant", "opening_digest"], condition=models.Q(opening_digest__isnull=False),
            name="axon_opening_unique")),
        migrations.AddConstraint(model_name="conversation", constraint=models.CheckConstraint(
            condition=models.Q(opening_digest__isnull=True, opening_browser__isnull=True)
            | models.Q(opening_digest__isnull=False, opening_browser__isnull=False,
                       opening_digest__regex="^[0-9a-f]{64}$", opening_browser__regex="^[0-9a-f]{64}$"),
            name="axon_opening_pair")),
        migrations.RunSQL("""
            CREATE TRIGGER axon_pin_opening BEFORE UPDATE ON axon_conversation
                FOR EACH ROW WHEN (OLD.opening_digest IS DISTINCT FROM NEW.opening_digest OR
                                   OLD.opening_browser IS DISTINCT FROM NEW.opening_browser)
                EXECUTE FUNCTION axon_reject_history_change();
        """, """
            DO $$ BEGIN
                IF EXISTS (SELECT 1 FROM axon_conversation WHERE opening_digest IS NOT NULL) THEN
                    RAISE EXCEPTION 'Cannot downgrade a database with web opening bindings';
                END IF;
            END $$;
            DROP TRIGGER axon_pin_opening ON axon_conversation;
        """),
    ]
