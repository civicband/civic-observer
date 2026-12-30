import json
from datetime import date, timedelta
from unittest.mock import Mock, patch

import pytest
from django.test import Client
from django.urls import reverse
from django.utils import timezone

from meetings.models import IndexingRun, MeetingDocument, MeetingPage
from municipalities.models import Muni
from tests.factories import AdminUserFactory, MuniFactory, UserFactory


@pytest.fixture
def municipalities(db):
    """Create test municipalities."""
    now = timezone.now()
    return [
        Muni.objects.create(
            subdomain="oakland",
            name="Oakland",
            state="CA",
            kind="City",
            pages=100,
            last_updated=now,
        ),
        Muni.objects.create(
            subdomain="portland",
            name="Portland",
            state="OR",
            kind="City",
            pages=75,
            last_updated=now - timedelta(days=40),
        ),
    ]


class TestMuniListView:
    def test_list_all_municipalities(self, client: Client, municipalities):
        """List view shows all municipalities."""
        response = client.get(reverse("munis:muni-list"))
        assert response.status_code == 200
        assert "Oakland" in response.content.decode()
        assert "Portland" in response.content.decode()

    def test_filter_by_state(self, client: Client, municipalities):
        """Filter by state returns only matching municipalities."""
        response = client.get(reverse("munis:muni-list"), {"state": "CA"})
        assert response.status_code == 200
        content = response.content.decode()
        assert "Oakland" in content
        assert "Portland" not in content

    def test_search_by_name(self, client: Client, municipalities):
        """Search by name returns matching municipalities."""
        response = client.get(reverse("munis:muni-list"), {"q": "oak"})
        assert response.status_code == 200
        content = response.content.decode()
        assert "Oakland" in content
        assert "Portland" not in content

    def test_pagination_default_25_per_page(self, client: Client, db):
        """Pagination shows 25 municipalities per page."""
        # Create 30 municipalities
        for i in range(30):
            Muni.objects.create(
                subdomain=f"city-{i}",
                name=f"City {i}",
                state="CA",
                kind="City",
                pages=i,
            )
        response = client.get(reverse("munis:muni-list"))
        assert response.status_code == 200
        # Should have page_obj in context
        assert "page_obj" in response.context
        assert response.context["page_obj"].paginator.per_page == 25
        assert response.context["page_obj"].paginator.num_pages == 2

    def test_pagination_page_2(self, client: Client, db):
        """Can navigate to page 2."""
        for i in range(30):
            Muni.objects.create(
                subdomain=f"city-{i}",
                name=f"City {i:02d}",  # Zero-pad for sorting
                state="CA",
                kind="City",
                pages=i,
            )
        response = client.get(reverse("munis:muni-list"), {"page": "2"})
        assert response.status_code == 200
        assert response.context["page_obj"].number == 2


class TestMuniListViewLinks:
    def test_name_links_to_civic_band_with_utm(self, client: Client, db):
        """Municipality name links to civic.band with UTM parameters."""
        Muni.objects.create(
            subdomain="oakland",
            name="Oakland",
            state="CA",
            kind="City",
            pages=100,
            last_updated=timezone.now(),
        )
        response = client.get(reverse("munis:muni-list"))
        content = response.content.decode()
        assert "https://oakland.civic.band" in content
        assert "utm_source=civicobserver" in content
        assert "utm_medium=municipalities" in content
        assert "utm_campaign=municipality_list" in content


class TestMuniWebhookUpdateView:
    @pytest.mark.django_db
    @patch.dict("os.environ", {"WEBHOOK_SECRET": "test-secret"})
    @patch("django_rq.get_queue")
    def test_webhook_uses_new_backfill_system(self, mock_get_queue):
        """Test that webhook triggers new backfill orchestrator."""
        import json

        mock_queue = Mock()
        mock_get_queue.return_value = mock_queue
        mock_job = Mock(id="job123")
        mock_queue.enqueue.return_value = mock_job

        # Create new municipality via webhook
        client = Client()
        response = client.post(
            "/munis/api/update/new-city/",
            data=json.dumps(
                {
                    "name": "New City",
                    "state": "CA",
                    "pages": 100,
                }
            ),
            content_type="application/json",
            HTTP_AUTHORIZATION="Bearer test-secret",
        )

        assert response.status_code == 201

        # Verify backfill_municipality_meetings_task was enqueued
        mock_queue.enqueue.assert_called_once()
        call_args = mock_queue.enqueue.call_args[0]
        assert call_args[0].__name__ == "backfill_municipality_meetings_task"


class TestMuniCRUDPermissions:
    """Creating, updating, and deleting municipalities is staff-only."""

    def test_anonymous_cannot_create(self, client: Client, db):
        response = client.get(reverse("munis:muni-create"))
        assert response.status_code == 302
        assert "login" in response["Location"]

    def test_authenticated_non_staff_cannot_create(self, client: Client, db):
        client.force_login(UserFactory())
        response = client.get(reverse("munis:muni-create"))
        assert response.status_code == 403

    def test_authenticated_non_staff_cannot_update(self, client: Client, db):
        muni = MuniFactory()
        client.force_login(UserFactory())
        response = client.get(reverse("munis:muni-update", kwargs={"pk": muni.pk}))
        assert response.status_code == 403

    def test_authenticated_non_staff_cannot_delete(self, client: Client, db):
        muni = MuniFactory()
        client.force_login(UserFactory())
        response = client.get(reverse("munis:muni-delete", kwargs={"pk": muni.pk}))
        assert response.status_code == 403

    def test_staff_can_create(self, client: Client, db):
        client.force_login(AdminUserFactory())
        response = client.get(reverse("munis:muni-create"))
        assert response.status_code == 200


@pytest.fixture(autouse=True)
def _default_webhook_queue(monkeypatch):
    """Keep country/validation webhook tests from executing real RQ jobs."""
    queue = Mock()
    queue.enqueue.return_value = Mock(id="test-job")
    monkeypatch.setattr("django_rq.get_queue", lambda *args, **kwargs: queue)
    return queue


@pytest.fixture
def webhook_client(client, settings, monkeypatch):
    """Return an authenticated client for the deploy webhook."""
    monkeypatch.setenv("WEBHOOK_SECRET", "test-secret-123")
    client.defaults["HTTP_AUTHORIZATION"] = "Bearer test-secret-123"
    return client


def _post_webhook(client, subdomain, payload):
    url = reverse("munis:muni-webhook-update", kwargs={"subdomain": subdomain})
    return client.post(url, json.dumps(payload), content_type="application/json")


@pytest.mark.django_db
def test_webhook_stores_country_name_as_iso_code(webhook_client):
    """civic-band forwards sites.country verbatim, often as "Canada"."""
    payload = {
        "name": "Calgary",
        "state": "AB",
        "country": "Canada",
        "kind": "city",
        "pages": 10,
    }

    response = _post_webhook(webhook_client, "calgary.ab.canada", payload)

    assert response.status_code == 201
    muni = Muni.objects.get(subdomain="calgary.ab.canada")
    assert str(muni.country) == "CA"
    assert response.json()["country"] == "CA"


@pytest.mark.parametrize("country", ["CA", "ca", "CAN", " Canada ", "canada"])
@pytest.mark.django_db
def test_webhook_accepts_any_country_spelling(webhook_client, country):
    payload = {
        "name": "Calgary",
        "state": "AB",
        "country": country,
        "kind": "city",
        "pages": 10,
    }

    response = _post_webhook(webhook_client, "calgary.ab.canada", payload)

    assert response.status_code == 201
    assert str(Muni.objects.get(subdomain="calgary.ab.canada").country) == "CA"


@pytest.mark.django_db
def test_webhook_falls_back_to_the_state_for_an_unknown_country(webhook_client):
    """Postel's Law: one bad field must not fail the whole deploy webhook."""
    payload = {
        "name": "Calgary",
        "state": "AB",
        "country": "Atlantis",
        "kind": "city",
        "pages": 3,
    }

    response = _post_webhook(webhook_client, "calgary.ab.canada", payload)

    assert response.status_code == 201
    assert str(Muni.objects.get(subdomain="calgary.ab.canada").country) == "CA"


@pytest.mark.django_db
def test_webhook_keeps_the_stored_country_for_an_unknown_country(webhook_client):
    Muni.objects.create(
        subdomain="bryan.ga", name="Bryan", state="GA", country="US", kind="city"
    )
    payload = {
        "name": "Bryan County",
        "state": "GA",
        "country": "Atlantis",
        "kind": "county",
        "pages": 0,
    }

    response = _post_webhook(webhook_client, "bryan.ga", payload)

    assert response.status_code == 200
    muni = Muni.objects.get(subdomain="bryan.ga")
    assert muni.name == "Bryan County"
    assert str(muni.country) == "US"


@pytest.mark.django_db
def test_webhook_uses_the_default_for_an_unknown_country(webhook_client):
    payload = {
        "name": "Nowhere",
        "state": "GA",
        "country": "Atlantis",
        "kind": "city",
        "pages": 0,
    }

    response = _post_webhook(webhook_client, "nowhere.ga", payload)

    assert response.status_code == 201
    assert str(Muni.objects.get(subdomain="nowhere.ga").country) == "US"


@pytest.mark.django_db
def test_webhook_never_stores_an_unresolvable_country(webhook_client):
    payload = {
        "name": "Nowhere",
        "state": "GA",
        "country": "Atlantis",
        "kind": "city",
        "pages": 0,
    }

    _post_webhook(webhook_client, "nowhere.ga", payload)

    assert not Muni.objects.filter(country="Atlantis").exists()


@pytest.mark.django_db
def test_webhook_repairs_a_previously_unresolvable_country(webhook_client):
    Muni.objects.create(
        subdomain="calgary.ab.canada",
        name="Calgary",
        state="AB",
        country="US",
        kind="city",
    )
    payload = {
        "name": "Calgary",
        "state": "AB",
        "country": "Atlantis",
        "kind": "city",
        "pages": 0,
    }

    _post_webhook(webhook_client, "calgary.ab.canada", payload)

    muni = Muni.objects.get(subdomain="calgary.ab.canada")
    assert str(muni.country) == "CA"


@pytest.mark.django_db
def test_webhook_repairs_a_country_already_stored_as_a_name(webhook_client):
    muni = Muni.objects.create(
        subdomain="calgary.ab.canada",
        name="Calgary",
        state="AB",
        country="US",
        kind="city",
    )
    payload = {
        "name": "Calgary",
        "state": "AB",
        "country": "Canada",
        "kind": "city",
        "pages": 0,
    }

    response = _post_webhook(webhook_client, "calgary.ab.canada", payload)

    assert response.status_code == 200
    muni.refresh_from_db()
    assert str(muni.country) == "CA"


@pytest.mark.django_db
def test_webhook_infers_canada_when_country_is_omitted(webhook_client):
    payload = {"name": "Calgary", "state": "AB", "kind": "city", "pages": 0}

    response = _post_webhook(webhook_client, "calgary.ab.canada", payload)

    assert response.status_code == 201
    assert str(Muni.objects.get(subdomain="calgary.ab.canada").country) == "CA"


@pytest.mark.django_db
@patch("django_rq.get_queue")
def test_webhook_content_hash_change_with_same_pages_forces_full(
    mock_get_queue, webhook_client
):
    muni = Muni.objects.create(
        subdomain="hash-city",
        name="Hash City",
        state="CA",
        pages=10,
        source_hash="old-hash",
        indexed_hash="old-hash",
    )
    queue = Mock()
    queue.enqueue.return_value = Mock(id="job-hash")
    mock_get_queue.return_value = queue

    response = _post_webhook(
        webhook_client,
        "hash-city",
        {
            "name": "Hash City",
            "state": "CA",
            "kind": "city",
            "pages": 10,
            "content_hash": "new-hash",
        },
    )

    assert response.status_code == 200
    muni.refresh_from_db()
    assert muni.source_hash == "new-hash"
    assert muni.indexed_hash == "old-hash"

    run = IndexingRun.objects.get(municipality=muni)
    assert run.status == "queued"
    assert run.requested_mode == "full"
    assert run.source_hash == "new-hash"
    assert run.hash_before == "old-hash"
    assert run.pages_before == 10
    queue.enqueue.assert_called_once()
    task, muni_id, run_id = queue.enqueue.call_args[0]
    assert task.__name__ == "backfill_municipality_meetings_task"
    assert muni_id == muni.id
    assert run_id == run.id


@pytest.mark.django_db
@patch("django_rq.get_queue")
def test_webhook_unchanged_content_hash_skips_indexing(mock_get_queue, webhook_client):
    muni = Muni.objects.create(
        subdomain="same-hash-city",
        name="Same Hash City",
        state="CA",
        pages=10,
        source_hash="same-hash",
        indexed_hash="same-hash",
    )
    queue = Mock()
    mock_get_queue.return_value = queue

    response = _post_webhook(
        webhook_client,
        "same-hash-city",
        {
            "name": "Same Hash City",
            "state": "CA",
            "kind": "city",
            "pages": 10,
            "content_hash": "same-hash",
        },
    )

    assert response.status_code == 200
    queue.enqueue.assert_not_called()
    run = IndexingRun.objects.get(municipality=muni)
    assert run.status == "skipped"
    assert run.reason == "unchanged"


@pytest.mark.django_db
@patch("django_rq.get_queue")
def test_webhook_enqueue_failure_returns_503_and_records_failed_run(
    mock_get_queue, webhook_client
):
    muni = Muni.objects.create(
        subdomain="queue-fail-city",
        name="Queue Fail City",
        state="CA",
        pages=5,
    )
    queue = Mock()
    queue.enqueue.side_effect = RuntimeError("redis down")
    mock_get_queue.return_value = queue

    response = _post_webhook(
        webhook_client,
        "queue-fail-city",
        {
            "name": "Queue Fail City",
            "state": "CA",
            "kind": "city",
            "pages": 10,
        },
    )

    assert response.status_code == 503
    data = response.json()
    assert "indexing_run_id" in data
    run = IndexingRun.objects.get(municipality=muni)
    assert str(run.id) == data["indexing_run_id"]
    assert run.status == "failed"
    assert run.action == "enqueue_failed"
    assert "redis down" in run.error_message


@pytest.mark.django_db
@patch("django_rq.get_queue")
def test_webhook_retries_after_enqueue_failure_despite_stored_hash(
    mock_get_queue, webhook_client
):
    muni = Muni.objects.create(
        subdomain="retry-city",
        name="Retry City",
        state="CA",
        pages=5,
        source_hash="old-hash",
        indexed_hash="old-hash",
    )
    queue = Mock()
    queue.enqueue.side_effect = RuntimeError("redis down")
    mock_get_queue.return_value = queue
    payload = {
        "name": "Retry City",
        "state": "CA",
        "kind": "city",
        "pages": 10,
        "content_hash": "new-hash",
    }

    first = _post_webhook(webhook_client, "retry-city", payload)
    assert first.status_code == 503
    muni.refresh_from_db()
    assert muni.source_hash == "new-hash"
    assert muni.indexed_hash == "old-hash"

    queue.enqueue.side_effect = None
    queue.enqueue.return_value = Mock(id="retry-job")
    second = _post_webhook(webhook_client, "retry-city", payload)

    assert second.status_code == 200
    assert queue.enqueue.call_count == 2
    run = IndexingRun.objects.filter(municipality=muni).order_by("-received_at").first()
    assert run is not None
    assert run.status == "queued"
    assert run.requested_mode == "full"
    assert run.reason == "content hash changed with unchanged page count"


@pytest.mark.django_db
@patch("django_rq.get_queue")
def test_legacy_webhook_retries_after_failed_run_without_content_hash(
    mock_get_queue, webhook_client
):
    muni = Muni.objects.create(
        subdomain="legacy-retry-city",
        name="Legacy Retry City",
        state="CA",
        pages=5,
    )
    queue = Mock()
    queue.enqueue.side_effect = RuntimeError("redis down")
    mock_get_queue.return_value = queue
    payload = {
        "name": "Legacy Retry City",
        "state": "CA",
        "kind": "city",
        "pages": 10,
    }

    assert (
        _post_webhook(webhook_client, "legacy-retry-city", payload).status_code == 503
    )
    queue.enqueue.side_effect = None
    queue.enqueue.return_value = Mock(id="legacy-retry-job")

    retry = _post_webhook(webhook_client, "legacy-retry-city", payload)

    assert retry.status_code == 200
    assert queue.enqueue.call_count == 2
    latest = (
        IndexingRun.objects.filter(municipality=muni).order_by("-received_at").first()
    )
    assert latest is not None
    assert latest.status == "queued"
    assert latest.reason == "retrying failed indexing run"


class ImmediateQueue:
    def __init__(self):
        self.calls = []

    def enqueue(self, func, *args, **kwargs):
        self.calls.append((func, args, kwargs))
        kwargs.pop("job_timeout", None)
        func(*args, **kwargs)
        job = Mock()
        job.id = f"sync-{len(self.calls)}"
        return job


@pytest.mark.django_db
@patch("meetings.tasks._enqueue_saved_search_checks")
@patch("searches.cache.invalidate_search_cache_for_municipality")
@patch("meetings.services.httpx.Client")
@patch("django_rq.get_queue")
def test_webhook_same_count_edit_end_to_end_updates_page_and_search_hooks(
    mock_get_queue,
    mock_client_class,
    mock_invalidate,
    mock_saved_checks,
    webhook_client,
):
    muni = Muni.objects.create(
        subdomain="e2e-city",
        name="E2E City",
        state="CA",
        pages=1,
        source_hash="old-hash",
        indexed_hash="old-hash",
    )
    document = MeetingDocument.objects.create(
        municipality=muni,
        meeting_name="Council",
        meeting_date=date(2024, 1, 15),
        document_type="agenda",
    )
    page = MeetingPage.objects.create(
        id="page-e2e",
        document=document,
        page_number=1,
        text="old text",
        page_image="/_agendas/Council/2024-01-15/1.png",
        legacy_id="legacy-e2e",
        content_hash="page-old",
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

    def fake_get(url, params=None):
        response = Mock()
        response.raise_for_status = Mock()
        if "agendas.json" in url:
            rows = [
                {
                    "id": "page-e2e",
                    "meeting": "Council",
                    "date": "2024-01-15",
                    "page": 1,
                    "text": "new text",
                    "page_image": "/_agendas/Council/2024-01-15/1.png",
                    "legacy_id": "legacy-e2e",
                    "content_hash": "page-new",
                }
            ]
        else:
            rows = []
        response.json.return_value = {"rows": rows, "next": None}
        return response

    http_client = Mock()
    http_client.get.side_effect = fake_get
    mock_client_class.return_value.__enter__.return_value = http_client
    queue = ImmediateQueue()
    mock_get_queue.return_value = queue

    response = _post_webhook(
        webhook_client,
        "e2e-city",
        {
            "name": "E2E City",
            "state": "CA",
            "kind": "city",
            "pages": 1,
            "content_hash": "new-hash",
        },
    )

    assert response.status_code == 200
    muni.refresh_from_db()
    assert muni.indexed_hash == "new-hash"
    assert muni.last_indexed is not None

    page.refresh_from_db()
    assert page.text == "new text"
    assert page.content_hash == "page-new"
    assert page.modified > old_modified

    run = IndexingRun.objects.get(municipality=muni)
    assert run.status == "completed"
    assert run.documents["agenda"]["status"] == "completed"
    assert run.documents["minutes"]["status"] == "completed"
    assert mock_invalidate.call_count == 2
    assert all(call.args == (muni.id,) for call in mock_invalidate.call_args_list)
    assert mock_saved_checks.call_count == 2
    assert all(call.args == (muni.id,) for call in mock_saved_checks.call_args_list)
