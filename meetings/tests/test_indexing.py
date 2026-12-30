from datetime import date, timedelta
from unittest.mock import Mock, patch

import pytest
from django.utils import timezone

from meetings.indexing import update_run_document
from meetings.models import (
    BackfillProgress,
    IndexingRun,
    MeetingDocument,
    MeetingPage,
)
from meetings.services import _backfill_document_type
from meetings.tasks import backfill_incremental_task
from municipalities.models import Muni


@pytest.mark.django_db
class TestIndexingRunCompletion:
    @patch("meetings.tasks._enqueue_saved_search_checks")
    @patch("searches.cache.invalidate_search_cache_for_municipality")
    @patch("meetings.services._backfill_document_type")
    def test_incremental_completion_handles_uuid_and_updates_run(
        self, mock_backfill, mock_invalidate, mock_saved_checks
    ):
        muni = Muni.objects.create(
            subdomain="uuid-city",
            name="UUID City",
            state="CA",
            pages=2,
            source_hash="source-hash",
        )
        progress = BackfillProgress.objects.create(
            municipality=muni,
            document_type="agenda",
            mode="incremental",
            status="in_progress",
        )
        run = IndexingRun.objects.create(
            municipality=muni,
            source_pages=2,
            source_hash="source-hash",
            requested_mode="auto",
            status="running",
            documents={
                "agenda": {"status": "queued"},
                "minutes": {"status": "queued"},
            },
        )
        mock_backfill.return_value = (
            {
                "documents_created": 1,
                "documents_updated": 0,
                "pages_created": 2,
                "pages_updated": 0,
                "errors": 0,
            },
            None,
        )

        stats = backfill_incremental_task(muni.id, "agenda", progress.id, run.id)

        assert stats["pages_created"] == 2
        mock_invalidate.assert_called_once_with(muni.id)
        mock_saved_checks.assert_called_once_with(muni.id)

        progress.refresh_from_db()
        assert progress.status == "completed"

        muni.refresh_from_db()
        assert muni.last_indexed is not None
        assert muni.indexed_hash == ""

        run.refresh_from_db()
        assert run.documents["agenda"]["status"] == "completed"
        assert run.status == "running"

        update_run_document(
            run.id,
            "minutes",
            "completed",
            stats={
                "documents_created": 0,
                "documents_updated": 1,
                "pages_created": 0,
                "pages_updated": 1,
                "errors": 0,
            },
        )

        run.refresh_from_db()
        assert run.status == "completed"
        assert run.stats["pages_created"] == 2
        muni.refresh_from_db()
        assert muni.indexed_hash == "source-hash"

    @patch("meetings.tasks._enqueue_saved_search_checks")
    @patch("searches.cache.invalidate_search_cache_for_municipality")
    @patch("meetings.services._backfill_document_type")
    def test_completed_with_row_errors_does_not_mark_indexed_hash(
        self, mock_backfill, mock_invalidate, mock_saved_checks
    ):
        muni = Muni.objects.create(
            subdomain="row-error-city",
            name="Row Error City",
            state="CA",
            pages=2,
            source_hash="source-hash",
        )
        progress = BackfillProgress.objects.create(
            municipality=muni,
            document_type="agenda",
            mode="incremental",
            status="in_progress",
        )
        run = IndexingRun.objects.create(
            municipality=muni,
            source_pages=2,
            source_hash="source-hash",
            status="running",
            documents={
                "agenda": {"status": "queued"},
                "minutes": {"status": "completed", "stats": {"errors": 0}},
            },
        )
        mock_backfill.return_value = (
            {
                "documents_created": 0,
                "documents_updated": 0,
                "pages_created": 0,
                "pages_updated": 0,
                "errors": 1,
            },
            None,
        )

        backfill_incremental_task(muni.id, "agenda", progress.id, run.id)

        run.refresh_from_db()
        assert run.documents["agenda"]["status"] == "completed_with_errors"
        assert run.status == "completed_with_errors"
        muni.refresh_from_db()
        assert muni.indexed_hash == ""


@pytest.mark.django_db
class TestChangeAwarePageUpsert:
    @patch("meetings.services.httpx.Client")
    def test_unchanged_full_reconcile_does_not_bump_modified(self, mock_client_class):
        muni = Muni.objects.create(
            subdomain="same-city", name="Same City", state="CA", pages=1
        )
        document = MeetingDocument.objects.create(
            municipality=muni,
            meeting_name="Council",
            meeting_date=date(2024, 1, 15),
            document_type="agenda",
        )
        page = MeetingPage.objects.create(
            id="page-1",
            document=document,
            page_number=1,
            text="same text",
            page_image="/_agendas/Council/2024-01-15/1.png",
            legacy_id="legacy-1",
            content_hash="hash-1",
            municipality=muni,
            municipality_subdomain=muni.subdomain,
            municipality_name=muni.name,
            state=muni.state,
            meeting_name=document.meeting_name,
            meeting_date=document.meeting_date,
            document_type=document.document_type,
        )
        old_modified = timezone.now() - timedelta(days=2)
        MeetingPage.objects.filter(pk=page.pk).update(modified=old_modified)

        response = Mock()
        response.raise_for_status = Mock()
        response.json.return_value = {
            "rows": [
                {
                    "id": "page-1",
                    "meeting": "Council",
                    "date": "2024-01-15",
                    "page": 1,
                    "text": "same text",
                    "page_image": "/_agendas/Council/2024-01-15/1.png",
                    "legacy_id": "legacy-1",
                    "content_hash": "hash-1",
                }
            ],
            "next": None,
        }
        client = Mock()
        client.get.return_value = response
        mock_client_class.return_value.__enter__.return_value = client

        stats, _ = _backfill_document_type(muni, "agendas", "agenda")

        assert stats["pages_created"] == 0
        assert stats["pages_updated"] == 0
        page.refresh_from_db()
        assert page.text == "same text"
        assert page.modified == old_modified

    @patch("meetings.services.httpx.Client")
    def test_changed_page_text_updates_and_bumps_modified(self, mock_client_class):
        muni = Muni.objects.create(
            subdomain="edit-city", name="Edit City", state="CA", pages=1
        )
        document = MeetingDocument.objects.create(
            municipality=muni,
            meeting_name="Council",
            meeting_date=date(2024, 1, 15),
            document_type="agenda",
        )
        page = MeetingPage.objects.create(
            id="page-1",
            document=document,
            page_number=1,
            text="old text",
            page_image="/_agendas/Council/2024-01-15/1.png",
            legacy_id="legacy-1",
            content_hash="hash-old",
            municipality=muni,
            municipality_subdomain=muni.subdomain,
            municipality_name=muni.name,
            state=muni.state,
            meeting_name=document.meeting_name,
            meeting_date=document.meeting_date,
            document_type=document.document_type,
        )
        old_modified = timezone.now() - timedelta(days=2)
        MeetingPage.objects.filter(pk=page.pk).update(modified=old_modified)

        response = Mock()
        response.raise_for_status = Mock()
        response.json.return_value = {
            "rows": [
                {
                    "id": "page-1",
                    "meeting": "Council",
                    "date": "2024-01-15",
                    "page": 1,
                    "text": "new text",
                    "page_image": "/_agendas/Council/2024-01-15/1.png",
                    "legacy_id": "legacy-1",
                    "content_hash": "hash-new",
                }
            ],
            "next": None,
        }
        client = Mock()
        client.get.return_value = response
        mock_client_class.return_value.__enter__.return_value = client

        stats, _ = _backfill_document_type(muni, "agendas", "agenda")

        assert stats["pages_updated"] == 1
        page.refresh_from_db()
        assert page.text == "new text"
        assert page.content_hash == "hash-new"
        assert page.modified > old_modified
