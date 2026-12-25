from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("axon","0018_request_reading")]
    operations = [
        migrations.AddField(model_name="conversation",name="preferred_name",
                            field=models.CharField(blank=True,editable=False,max_length=40,null=True)),
    ]
