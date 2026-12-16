"""Old conversations have exactly one case. Give it and its history number 1."""
import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("axon", "0009_unique_thread_receipt")]
    operations = [
        migrations.AddField(model_name="case", name="number", field=models.PositiveIntegerField(default=1)),
        migrations.AddField(model_name="message", name="case_number", field=models.PositiveIntegerField(default=1)),
        migrations.AddField(model_name="message", name="command_digest",
                            field=models.CharField(max_length=64, default="", blank=True)),
        migrations.AddConstraint(model_name="case", constraint=models.CheckConstraint(
            condition=models.Q(number__gt=0), name="axon_case_number_positive")),
        migrations.AddConstraint(model_name="case", constraint=models.UniqueConstraint(
            fields=["tenant", "conversation", "number"], name="axon_case_number")),
        migrations.AddIndex(model_name="message", index=models.Index(
            fields=["tenant", "conversation", "case_number", "seq"], name="axon_message_case_seq")),
        migrations.RunSQL("""
            ALTER TABLE axon_message ADD CONSTRAINT axon_message_case_fk
                FOREIGN KEY (tenant_id, conversation_id, case_number)
                REFERENCES axon_case (tenant_id, conversation_id, number);
            CREATE TRIGGER axon_pin_number BEFORE UPDATE ON axon_case
                FOR EACH ROW WHEN (OLD.number IS DISTINCT FROM NEW.number)
                EXECUTE FUNCTION axon_reject_history_change();
        """, """
            DROP TRIGGER axon_pin_number ON axon_case;
            ALTER TABLE axon_message DROP CONSTRAINT axon_message_case_fk;
        """),
        migrations.AlterField(model_name="case", name="conversation", field=models.ForeignKey(
            on_delete=django.db.models.deletion.PROTECT, related_name="cases", to="axon.conversation")),
        # Downgrade must never mislabel a second case's messages as the first.
        migrations.RunSQL(migrations.RunSQL.noop, """
            DO $$ BEGIN
                IF EXISTS(SELECT 1 FROM axon_case WHERE number <> 1) THEN
                    RAISE EXCEPTION 'Cannot downgrade a database with additional cases';
                END IF;
            END $$;
        """),
    ]
