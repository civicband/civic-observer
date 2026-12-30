"""Exit nonzero when the deploy → backfill indexing pipeline is unhealthy.

Like ``check_watch_health``, this command owns the once-per-day alert email and
stays silent when healthy so cron wrappers do not mail status output.
"""

from __future__ import annotations

from django.core.management.base import BaseCommand, CommandError

from meetings.health import health_status, send_indexing_alert


class Command(BaseCommand):
    help = (
        "Check indexing pipeline health for cron monitoring. Records/sends a "
        "guarded daily alert email on problems, prints only unhealthy status, "
        "and exits nonzero when issues exist."
    )

    def handle(self, *args, **options):
        status = health_status()
        if status["healthy"]:
            return

        alert_sent = send_indexing_alert(status)
        counts = status["counts"]
        assert isinstance(counts, dict)
        self.stdout.write(
            "indexing health: "
            f"failed_runs={counts['failed_runs']} "
            f"stuck_runs={counts['stuck_runs']} "
            f"lagging_munis={counts['lagging_munis']} "
            f"page_count_mismatches={counts['page_count_mismatches']} "
            f"alert_email_sent={alert_sent}"
        )
        raise CommandError("indexing pipeline is unhealthy")
