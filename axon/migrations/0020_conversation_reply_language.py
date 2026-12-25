from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("axon", "0019_conversation_preferred_name")]
    operations = [
        migrations.AddField(
            model_name="conversation", name="reply_language",
            field=models.CharField(blank=True, editable=False, max_length=2, null=True),
        ),
    ]
