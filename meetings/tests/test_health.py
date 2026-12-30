from datetime import timedelta
from unittest.mock import patch

import pytest
from django.core.management import call_command
from django.core.management.base import CommandError
from django.utils import timezone

from meetings.health import health_status, send_indexing_alert
from meetings.models import IndexingRun, MeetingDocument, MeetingPage
from municipalities.models import Muni


def _run(muni, **overrides):
    defaults = {
        "municipality": muni,
        "source_pages": muni.pages,
        "source_hash": muni.source_hash,
        "requested_mode": "auto",
        "status": "completed",
    }
    defaults.update(overrides)
    return IndexingRun.objects.create(**defaults)


@pytest.mark.django_db
class TestIndexingHealth:
    def test_hash_lag_is_unhealthy(self):
        muni = Muni.objects.create(
            subdomain="lag-city",
            name="Lag City",
            state="CA",
            source_hash="source",
            indexed_hash="old",
        )
        _run(muni, source_hash="source")

        status = health_status()

        assert status["healthy"] is False
        assert status["counts"]["lagging_munis"] == 1

    def test_active_run_is_not_reported_as_hash_lag(self):
        muni = Muni.objects.create(
            subdomain="active-city",
            name="Active City",
            state="CA",
            source_hash="source",
            indexed_hash="old",
        )
        _run(muni, source_hash="source", status="running")

        status = health_status()

        assert status["counts"]["lagging_munis"] == 0

    def test_failed_run_is_unhealthy(self):
        muni = Muni.objects.create(
            subdomain="failed-city", name="Failed City", state="CA"
        )
        _run(muni, status="failed", error_message="boom")

        status = health_status()

        assert status["healthy"] is False
        assert status["counts"]["failed_runs"] == 1

    def test_stuck_queued_run_is_unhealthy(self):
        muni = Muni.objects.create(
            subdomain="stuck-city", name="Stuck City", state="CA"
        )
        run = _run(muni, status="queued")
        IndexingRun.objects.filter(pk=run.pk).update(
            received_at=timezone.now() - timedelta(hours=2)
        )

        status = health_status()

        assert status["healthy"] is False
        assert status["counts"]["stuck_runs"] == 1

    def test_recent_page_count_mismatch_is_unhealthy(self):
        muni = Muni.objects.create(
            subdomain="mismatch-city",
            name="Mismatch City",
            state="CA",
            pages=5,
            source_hash="same",
            indexed_hash="same",
        )
        document = MeetingDocument.objects.create(
            municipality=muni,
            meeting_name="Council",
            meeting_date=timezone.now().date(),
            document_type="agenda",
        )
        MeetingPage.objects.create(
            id="only-page", document=document, page_number=1, text="hello"
        )
        _run(muni, source_hash="same")

        status = health_status()

        assert status["healthy"] is False
        assert status["counts"]["page_count_mismatches"] == 1

    @patch("meetings.health.send_mail", return_value=1)
    @patch("meetings.health.cache.add", side_effect=[True, False])
    def test_alert_email_is_sent_at_most_once_per_day(
        self, mock_add, mock_mail, settings
    ):
        settings.INDEXING_ALERT_EMAIL = ["ops@example.com"]
        status = {
            "healthy": False,
            "counts": {
                "failed_runs": 1,
                "stuck_runs": 0,
                "lagging_munis": 0,
                "page_count_mismatches": 0,
            },
            "failed_runs": [{"subdomain": "x", "id": "run-1", "error": "boom"}],
            "stuck_runs": [],
            "lagging_munis": [],
            "page_count_mismatches": [],
        }

        assert send_indexing_alert(status) is True
        assert send_indexing_alert(status) is False
        mock_mail.assert_called_once()

    @patch("meetings.management.commands.check_indexing_health.send_indexing_alert")
    @patch("meetings.management.commands.check_indexing_health.health_status")
    def test_command_exits_nonzero_and_sends_alert(self, mock_status, mock_alert):
        mock_status.return_value = {
            "healthy": False,
            "counts": {
                "failed_runs": 1,
                "stuck_runs": 0,
                "lagging_munis": 0,
                "page_count_mismatches": 0,
            },
        }
        mock_alert.return_value = True

        with pytest.raises(CommandError):
            call_command("check_indexing_health")
        mock_alert.assert_called_once()

    @patch("meetings.management.commands.check_indexing_health.send_indexing_alert")
    @patch("meetings.management.commands.check_indexing_health.health_status")
    def test_command_is_silent_when_healthy(self, mock_status, mock_alert, capsys):
        mock_status.return_value = {"healthy": True, "counts": {}}

        call_command("check_indexing_health")

        mock_alert.assert_not_called()
        assert capsys.readouterr().out == ""

    @patch("meetings.management.commands.audit_indexing.health_status")
    def test_audit_command_json_is_read_only(self, mock_status, capsys):
        mock_status.return_value = {
            "healthy": True,
            "counts": {"failed_runs": 0},
        }

        call_command("audit_indexing", "--json")

        out = capsys.readouterr().out
        assert '"healthy": true' in out
