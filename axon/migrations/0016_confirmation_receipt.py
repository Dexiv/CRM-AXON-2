"""A namespaced successful confirmation can belong to one case per organization."""
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("axon", "0015_web_opening")]
    operations = [
        migrations.AddConstraint(
            model_name="operation",
            constraint=models.UniqueConstraint(
                fields=["tenant", "receipt"],
                condition=models.Q(kind__in=["reserve", "manual_confirm"], state="succeeded"),
                name="axon_confirmation_receipt_once",
            ),
        ),
    ]
