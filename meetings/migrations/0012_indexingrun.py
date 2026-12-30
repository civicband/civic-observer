import uuid

import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("meetings", "0011_add_meetingpage_modified_index"),
        ("municipalities", "0007_muni_content_hashes"),
    ]

    operations = [
        migrations.CreateModel(
            name="IndexingRun",
            fields=[
                (
                    "id",
                    models.UUIDField(
                        default=uuid.uuid4,
                        editable=False,
                        primary_key=True,
                        serialize=False,
                    ),
                ),
                ("received_at", models.DateTimeField(auto_now_add=True, db_index=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("source_pages", models.IntegerField(blank=True, null=True)),
                (
                    "source_hash",
                    models.CharField(blank=True, default="", max_length=64),
                ),
                (
                    "source_last_updated",
                    models.DateTimeField(blank=True, null=True),
                ),
                ("pages_before", models.IntegerField(blank=True, null=True)),
                (
                    "hash_before",
                    models.CharField(blank=True, default="", max_length=64),
                ),
                (
                    "requested_mode",
                    models.CharField(
                        choices=[
                            ("auto", "Automatic"),
                            ("full", "Full"),
                            ("incremental", "Incremental"),
                        ],
                        default="auto",
                        max_length=20,
                    ),
                ),
                ("action", models.CharField(blank=True, default="", max_length=40)),
                ("reason", models.CharField(blank=True, default="", max_length=255)),
                (
                    "status",
                    models.CharField(
                        choices=[
                            ("queued", "Queued"),
                            ("running", "Running"),
                            ("completed", "Completed"),
                            ("completed_with_errors", "Completed with errors"),
                            ("failed", "Failed"),
                            ("skipped", "Skipped"),
                        ],
                        db_index=True,
                        default="queued",
                        max_length=24,
                    ),
                ),
                ("rq_job_id", models.CharField(blank=True, default="", max_length=255)),
                ("started_at", models.DateTimeField(blank=True, null=True)),
                ("finished_at", models.DateTimeField(blank=True, null=True)),
                ("documents", models.JSONField(blank=True, default=dict)),
                ("stats", models.JSONField(blank=True, default=dict)),
                ("error_message", models.TextField(blank=True, default="")),
                (
                    "municipality",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="indexing_runs",
                        to="municipalities.muni",
                    ),
                ),
            ],
            options={
                "verbose_name": "Indexing Run",
                "verbose_name_plural": "Indexing Runs",
                "ordering": ["-received_at"],
                "indexes": [
                    models.Index(
                        fields=["municipality", "-received_at"],
                        name="indexingrun_muni_received_idx",
                    ),
                    models.Index(
                        fields=["status", "received_at"],
                        name="idxrun_status_recv_idx",
                    ),
                ],
            },
        ),
    ]
