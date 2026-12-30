"""Read-only audit of the deploy → backfill indexing pipeline."""

from __future__ import annotations

import json

from django.core.management.base import BaseCommand, CommandError

from meetings.health import health_status


class Command(BaseCommand):
    help = (
        "Print a read-only indexing pipeline audit. Never sends email or "
        "mutates data; exits nonzero when problems are found."
    )

    def add_arguments(self, parser):
        parser.add_argument(
            "--json",
            action="store_true",
            help="Emit the full status payload as JSON.",
        )

    def handle(self, *args, **options):
        status = health_status()
        if options["json"]:
            self.stdout.write(json.dumps(status, indent=2, default=str))
        else:
            self.stdout.write(f"indexing healthy: {status['healthy']}")
            counts = status["counts"]
            assert isinstance(counts, dict)
            for key, value in counts.items():
                self.stdout.write(f"{key}: {value}")
            for label, key in (
                ("failed", "failed_runs"),
                ("stuck", "stuck_runs"),
                ("hash_lag", "lagging_munis"),
                ("count_mismatch", "page_count_mismatches"),
            ):
                items = status[key]
                if not isinstance(items, list):
                    continue
                for item in items:
                    if not isinstance(item, dict):
                        continue
                    self.stdout.write(
                        f"{label}: {item.get('subdomain')} {item.get('id')}"
                    )
        if not status["healthy"]:
            raise CommandError("indexing pipeline is unhealthy")
