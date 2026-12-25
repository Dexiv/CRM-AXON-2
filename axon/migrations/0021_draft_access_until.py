from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("axon", "0020_conversation_reply_language")]
    operations = [
        migrations.AddField(
            model_name="conversation", name="draft_access_until",
            field=models.DateTimeField(blank=True, editable=False, null=True),
        ),
    ]
