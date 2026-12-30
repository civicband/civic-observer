from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("municipalities", "0006_repair_muni_countries"),
    ]

    operations = [
        migrations.AddField(
            model_name="muni",
            name="source_hash",
            field=models.CharField(
                blank=True,
                default="",
                help_text="Content hash most recently reported by the civic.band deploy webhook",
                max_length=64,
            ),
        ),
        migrations.AddField(
            model_name="muni",
            name="indexed_hash",
            field=models.CharField(
                blank=True,
                default="",
                help_text="Content hash most recently completed by a matching backfill run",
                max_length=64,
            ),
        ),
    ]
