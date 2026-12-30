"""Lifecycle helpers for durable indexing run records."""

from __future__ import annotations

import logging
from typing import Any

from django.db import transaction
from django.utils import timezone

logger = logging.getLogger(__name__)

TERMINAL_STATUSES = {"completed", "completed_with_errors", "failed", "skipped"}
DOCUMENT_TYPES = ("agenda", "minutes")


def _aggregate_stats(documents: dict[str, Any]) -> dict[str, int | float]:
    totals: dict[str, int | float] = {}
    for entry in documents.values():
        stats = entry.get("stats") if isinstance(entry, dict) else None
        if not isinstance(stats, dict):
            continue
        for key, value in stats.items():
            if isinstance(value, int | float):
                totals[key] = totals.get(key, 0) + value  # type: ignore[assignment]
    return totals


def initialize_run_documents(run_id, document_types=DOCUMENT_TYPES) -> None:
    """Mark a queued run as running with each document type waiting."""
    if not run_id:
        return

    from meetings.models import IndexingRun

    with transaction.atomic():
        try:
            run = IndexingRun.objects.select_for_update().get(pk=run_id)
        except IndexingRun.DoesNotExist:
            logger.warning("IndexingRun %s no longer exists", run_id)
            return

        documents = dict(run.documents or {})
        for document_type in document_types:
            entry = dict(documents.get(document_type) or {})
            if entry.get("status") not in TERMINAL_STATUSES:
                entry["status"] = "queued"
                documents[document_type] = entry

        run.documents = documents
        run.status = "running"
        if run.started_at is None:
            run.started_at = timezone.now()
        run.save(update_fields=["documents", "status", "started_at", "updated_at"])


def update_run_document(
    run_id,
    document_type: str,
    status: str,
    stats: dict[str, int] | None = None,
    error: str = "",
) -> None:
    """Record one document type's terminal state and recompute the run status."""
    if not run_id:
        return

    from meetings.models import IndexingRun

    with transaction.atomic():
        try:
            run = (
                IndexingRun.objects.select_for_update()
                .select_related("municipality")
                .get(pk=run_id)
            )
        except IndexingRun.DoesNotExist:
            logger.warning("IndexingRun %s no longer exists", run_id)
            return

        documents = dict(run.documents or {})
        entry = dict(documents.get(document_type) or {})
        entry["status"] = status
        if stats is not None:
            entry["stats"] = stats
        if error:
            entry["error"] = error[:2000]
        documents[document_type] = entry
        run.documents = documents

        doc_statuses = [
            item.get("status")
            for item in documents.values()
            if isinstance(item, dict) and item.get("status")
        ]

        if any(value == "failed" for value in doc_statuses):
            overall = "failed"
        elif any(value in {"queued", "running"} for value in doc_statuses):
            overall = "running"
        elif any(value == "completed_with_errors" for value in doc_statuses):
            overall = "completed_with_errors"
        elif doc_statuses and all(value == "skipped" for value in doc_statuses):
            overall = "skipped"
        else:
            overall = "completed"

        run.status = overall
        run.stats = _aggregate_stats(documents)
        errors = [
            str(item.get("error"))
            for item in documents.values()
            if isinstance(item, dict) and item.get("error")
        ]
        if errors:
            run.error_message = "; ".join(errors)[:4000]
        if overall in TERMINAL_STATUSES:
            run.finished_at = timezone.now()

        if overall == "completed" and run.source_hash:
            muni = run.municipality
            if muni.source_hash == run.source_hash:
                muni.indexed_hash = run.source_hash
                muni.save(update_fields=["indexed_hash"])

        run.save(
            update_fields=[
                "documents",
                "status",
                "stats",
                "error_message",
                "finished_at",
                "updated_at",
            ]
        )


def mark_run_failed(run_id, error: str) -> None:
    """Mark a run failed before document-level work could complete."""
    if not run_id:
        return

    from meetings.models import IndexingRun

    with transaction.atomic():
        try:
            run = IndexingRun.objects.select_for_update().get(pk=run_id)
        except IndexingRun.DoesNotExist:
            return

        documents = dict(run.documents or {})
        for document_type, entry in documents.items():
            if not isinstance(entry, dict):
                continue
            if entry.get("status") not in TERMINAL_STATUSES:
                entry = dict(entry)
                entry["status"] = "failed"
                entry["error"] = error[:2000]
                documents[document_type] = entry

        run.documents = documents
        run.status = "failed"
        run.error_message = error[:4000]
        run.finished_at = timezone.now()
        run.save(
            update_fields=[
                "documents",
                "status",
                "error_message",
                "finished_at",
                "updated_at",
            ]
        )


def mark_run_skipped(run_id, reason: str) -> None:
    """Mark a run skipped when its work is already covered by another job."""
    if not run_id:
        return

    from meetings.models import IndexingRun

    IndexingRun.objects.filter(pk=run_id).update(
        status="skipped",
        reason=reason[:255],
        finished_at=timezone.now(),
        updated_at=timezone.now(),
    )
