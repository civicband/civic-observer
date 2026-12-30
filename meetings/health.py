"""Health signals for the deploy webhook → backfill indexing pipeline."""

from __future__ import annotations

import logging
from datetime import datetime, timedelta

from django.conf import settings
from django.core.cache import cache
from django.core.mail import send_mail
from django.db.models import Count, F
from django.utils import timezone

from meetings.models import IndexingRun, MeetingPage
from municipalities.models import Muni

logger = logging.getLogger(__name__)

ALERT_CACHE_PREFIX = "indexing:health-alert:"
ALERT_CACHE_TIMEOUT = 86400
INDEXING_RUN_ADMIN_PATH = "/admin/meetings/indexingrun/"
ALERT_SUBJECT = "Civic Observer: indexing pipeline needs attention"

HealthStatus = dict[str, object]


def _iso(value: datetime | None) -> str | None:
    if value is None:
        return None
    return timezone.localtime(value).isoformat()


def _run_summary(run: IndexingRun) -> dict[str, object]:
    return {
        "id": str(run.id),
        "subdomain": run.municipality.subdomain,
        "status": run.status,
        "requested_mode": run.requested_mode,
        "action": run.action,
        "reason": run.reason,
        "source_pages": run.source_pages,
        "source_hash": run.source_hash,
        "received_at": _iso(run.received_at),
        "updated_at": _iso(run.updated_at),
        "finished_at": _iso(run.finished_at),
        "error": run.error_message,
    }


def health_status(now: datetime | None = None) -> HealthStatus:
    """Return failed, stuck, lagging, and count-mismatch indexing signals."""
    now = now or timezone.now()
    failed_cutoff = now - timedelta(hours=24)
    queued_cutoff = now - timedelta(
        minutes=getattr(settings, "INDEXING_QUEUED_STALE_MINUTES", 30)
    )
    running_cutoff = now - timedelta(
        hours=getattr(settings, "INDEXING_RUNNING_STALE_HOURS", 2)
    )

    failed_runs = list(
        IndexingRun.objects.filter(
            status__in=["failed", "completed_with_errors"],
            received_at__gte=failed_cutoff,
        )
        .select_related("municipality")
        .order_by("-received_at")[:50]
    )

    queued_stuck = IndexingRun.objects.filter(
        status="queued", received_at__lt=queued_cutoff
    )
    running_stuck = IndexingRun.objects.filter(
        status="running", updated_at__lt=running_cutoff
    )
    stuck_runs = list(
        (queued_stuck | running_stuck)
        .select_related("municipality")
        .order_by("received_at")[:50]
    )

    active_muni_ids = list(
        IndexingRun.objects.filter(status__in=["queued", "running"]).values_list(
            "municipality_id", flat=True
        )
    )
    lagging_munis = list(
        Muni.objects.exclude(source_hash="")
        .exclude(source_hash=F("indexed_hash"))
        .exclude(id__in=active_muni_ids)
        .order_by("-modified")[:50]
    )

    recent_cutoff = now - timedelta(hours=24)
    candidate_ids = list(
        IndexingRun.objects.filter(
            received_at__gte=recent_cutoff,
            status__in=["completed", "completed_with_errors", "failed"],
        )
        .exclude(municipality_id__in=active_muni_ids)
        .values_list("municipality_id", flat=True)
        .distinct()
    )
    local_counts = {
        row["document__municipality_id"]: row["total"]
        for row in MeetingPage.objects.filter(
            document__municipality_id__in=candidate_ids
        )
        .values("document__municipality_id")
        .annotate(total=Count("id"))
    }
    count_mismatches = []
    for muni in Muni.objects.filter(id__in=candidate_ids):
        local = local_counts.get(muni.id, 0)
        if local != muni.pages:
            count_mismatches.append(
                {
                    "id": str(muni.id),
                    "subdomain": muni.subdomain,
                    "source_pages": muni.pages,
                    "local_pages": local,
                    "last_indexed": _iso(muni.last_indexed),
                }
            )

    failed_payload = [_run_summary(run) for run in failed_runs]
    stuck_payload = [_run_summary(run) for run in stuck_runs]
    lagging_payload = [
        {
            "id": str(muni.id),
            "subdomain": muni.subdomain,
            "source_hash": muni.source_hash,
            "indexed_hash": muni.indexed_hash,
            "last_updated": _iso(muni.last_updated),
            "last_indexed": _iso(muni.last_indexed),
        }
        for muni in lagging_munis
    ]

    return {
        "checked_at": _iso(now),
        "healthy": not (
            failed_payload or stuck_payload or lagging_payload or count_mismatches
        ),
        "failed_runs": failed_payload,
        "stuck_runs": stuck_payload,
        "lagging_munis": lagging_payload,
        "page_count_mismatches": count_mismatches,
        "counts": {
            "failed_runs": len(failed_payload),
            "stuck_runs": len(stuck_payload),
            "lagging_munis": len(lagging_payload),
            "page_count_mismatches": len(count_mismatches),
        },
    }


def _alert_body(status: HealthStatus) -> str:
    counts = status.get("counts", {})
    if not isinstance(counts, dict):
        counts = {}
    failed = status.get("failed_runs") or []
    stuck = status.get("stuck_runs") or []
    lagging = status.get("lagging_munis") or []
    mismatches = status.get("page_count_mismatches") or []

    lines = [
        "The CivicBand → CivicObserver indexing pipeline has problems.",
        "",
        f"Failed/error runs in last 24h: {counts.get('failed_runs', 0)}",
        f"Stuck queued/running runs: {counts.get('stuck_runs', 0)}",
        f"Munis with unindexed source hash: {counts.get('lagging_munis', 0)}",
        f"Recent page-count mismatches: {counts.get('page_count_mismatches', 0)}",
        "",
    ]
    if isinstance(failed, list):
        for run in failed[:5]:
            if isinstance(run, dict):
                lines.append(
                    f"failed: {run.get('subdomain')} run={run.get('id')} "
                    f"mode={run.get('requested_mode')} error={run.get('error')}"
                )
    if isinstance(stuck, list):
        for run in stuck[:5]:
            if isinstance(run, dict):
                lines.append(
                    f"stuck: {run.get('subdomain')} run={run.get('id')} "
                    f"status={run.get('status')} received={run.get('received_at')}"
                )
    if isinstance(lagging, list):
        for muni in lagging[:10]:
            if isinstance(muni, dict):
                lines.append(
                    f"hash lag: {muni.get('subdomain')} "
                    f"source={muni.get('source_hash')} indexed={muni.get('indexed_hash')}"
                )
    if isinstance(mismatches, list):
        for item in mismatches[:10]:
            if isinstance(item, dict):
                lines.append(
                    f"count mismatch: {item.get('subdomain')} "
                    f"source={item.get('source_pages')} local={item.get('local_pages')}"
                )
    lines.extend(
        [
            "",
            f"Review indexing runs: {INDEXING_RUN_ADMIN_PATH}",
            "",
        ]
    )
    return "\n".join(lines)


def _release_alert_key(cache_key: str) -> None:
    try:
        cache.delete(cache_key)
    except Exception:
        logger.exception("indexing health alert cache delete failed")


def send_indexing_alert(status: HealthStatus) -> bool:
    """Send at most one indexing-health alert per local day."""
    if status.get("healthy"):
        return False

    recipients = list(getattr(settings, "INDEXING_ALERT_EMAIL", []))
    if not recipients:
        return False

    body = _alert_body(status)
    cache_key = f"{ALERT_CACHE_PREFIX}{timezone.localdate().isoformat()}"
    try:
        acquired = cache.add(cache_key, True, timeout=ALERT_CACHE_TIMEOUT)
    except Exception:
        logger.exception("indexing health alert cache add failed")
        return False
    if not acquired:
        return False

    try:
        sent = send_mail(
            ALERT_SUBJECT,
            body,
            settings.DEFAULT_FROM_EMAIL,
            recipients,
            fail_silently=False,
        )
    except Exception:
        logger.exception("indexing health alert send failed")
        _release_alert_key(cache_key)
        return False
    if not sent:
        _release_alert_key(cache_key)
        return False
    return True
