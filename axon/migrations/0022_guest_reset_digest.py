from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("axon", "0021_draft_access_until")]
    operations = [
        migrations.AddField(
            model_name="conversation", name="guest_reset_digest",
            field=models.CharField(editable=False, max_length=64, null=True),
        ),
    ]
