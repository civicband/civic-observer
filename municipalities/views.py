import hmac
import json
import logging
import os

from django.db.models import Count
from django.http import JsonResponse
from django.views import View
from neapolitan.views import CRUDView

from .countries import country_for_state, to_iso_code
from .filters import MuniFilter
from .models import Muni

logger = logging.getLogger(__name__)


class MuniCRUDView(CRUDView):
    model = Muni
    url_base = "munis:muni"  # type: ignore
    paginate_by = 25
    fields = [
        "subdomain",
        "name",
        "state",
        "country",
        "kind",
        "pages",
        "last_updated",
        "latitude",
        "longitude",
        "popup_data",
    ]
    list_display = [
        "name",
        "state",
        "kind",
        "pages",
        "last_updated",
        "saved_searches_count",
    ]
    search_fields = ["name", "subdomain", "state"]
    filterset_fields = ["state", "kind", "country"]

    def get_queryset(self):
        queryset = (
            super()
            .get_queryset()
            .annotate(saved_searches_count=Count("searches__saved_by", distinct=True))
        )

        # Apply filters
        self.filterset = MuniFilter(self.request.GET, queryset=queryset)
        queryset = self.filterset.qs

        # Handle sorting for HTMX requests
        sort_by = self.request.GET.get("sort", "name")
        sort_order = self.request.GET.get("order", "asc")

        # Define allowed sort fields with their database field names
        sort_fields = {
            "name": "name",
            "state": "state",
            "kind": "kind",
            "pages": "pages",
            "saved_searches": "saved_searches_count",
            "last_updated": "last_updated",
        }

        if sort_by in sort_fields:
            order_field = sort_fields[sort_by]
            if sort_order == "desc":
                order_field = f"-{order_field}"
            queryset = queryset.order_by(order_field)

        return queryset

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["filterset"] = getattr(self, "filterset", None)
        context["total_count"] = Muni.objects.count()

        # Get distinct values for filter dropdowns
        context["state_choices"] = Muni.STATE_FIELD_CHOICES
        context["kind_choices"] = (
            Muni.objects.values_list("kind", flat=True).distinct().order_by("kind")
        )
        return context

    def list(self, request, *args, **kwargs):
        """Override to handle HTMX requests for sorting."""
        # For HTMX requests, return just the table body
        if request.headers.get("HX-Request"):
            self.object_list = self.get_queryset()
            context = self.get_context_data()
            from django.template.loader import render_to_string

            html = render_to_string(
                "municipalities/partials/muni_table_body.html", context, request=request
            )
            from django.http import HttpResponse

            return HttpResponse(html)

        # For regular requests, use the default behavior
        return super().list(request, *args, **kwargs)

    def dispatch(self, request, *args, **kwargs):
        # Creating, updating, and deleting municipalities is staff-only.
        # Listing and detail remain public.
        if hasattr(self, "role") and self.role.name in ["CREATE", "UPDATE", "DELETE"]:
            if not request.user.is_authenticated:
                from django.contrib.auth.views import redirect_to_login

                return redirect_to_login(request.get_full_path())
            if not request.user.is_staff:
                from django.http import HttpResponseForbidden

                return HttpResponseForbidden(
                    "You do not have permission to modify municipalities."
                )
        return super().dispatch(request, *args, **kwargs)


class MuniWebhookUpdateView(View):
    """
    API endpoint for updating/creating municipalities via webhook.
    Accepts PUT/POST requests with optional webhook secret authentication.
    Creates a new municipality if subdomain doesn't exist, updates if it does.
    """

    def authenticate_webhook(self, request):
        """Check webhook secret if environment variable is set"""
        webhook_secret = os.environ.get("WEBHOOK_SECRET")
        if not webhook_secret:
            return False
        auth_header = request.headers.get("Authorization")
        if not auth_header:
            return False

        # Support both "Bearer <token>" and direct token formats
        if auth_header.startswith("Bearer "):
            token = auth_header[7:]
        else:
            token = auth_header

        # Constant-time comparison to avoid leaking the secret via timing.
        return hmac.compare_digest(token.encode(), webhook_secret.encode())

    def dispatch(self, request, *args, **kwargs):
        if not self.authenticate_webhook(request):
            return JsonResponse({"error": "Invalid webhook secret"}, status=401)
        return super().dispatch(request, *args, **kwargs)

    def put(self, request, subdomain):
        return self._update_or_create(request, subdomain)

    def post(self, request, subdomain):
        return self._update_or_create(request, subdomain)

    @staticmethod
    def _stored_country(subdomain: str) -> str:
        """Return the country already stored for ``subdomain``, or ``""``."""
        stored = (
            Muni.objects.filter(subdomain=subdomain)
            .values_list("country", flat=True)
            .first()
        )
        return to_iso_code(stored)

    def _update_or_create(self, request, subdomain):
        try:
            data = json.loads(request.body)
        except json.JSONDecodeError:
            return JsonResponse({"error": "Invalid JSON"}, status=400)

        if not isinstance(data, dict):
            return JsonResponse({"error": "Invalid JSON object"}, status=400)

        # Ensure subdomain in data matches URL parameter
        data["subdomain"] = subdomain

        # Extract only fields the deploy pipeline is allowed to write. In
        # particular, never let the sender set indexed_hash or last_indexed.
        webhook_fields = {
            "name",
            "state",
            "country",
            "kind",
            "pages",
            "last_updated",
            "latitude",
            "longitude",
            "popup_data",
        }
        muni_data = {k: v for k, v in data.items() if k in webhook_fields}
        content_hash = data.get("content_hash")
        if content_hash:
            muni_data["source_hash"] = str(content_hash)[:64]

        if not muni_data.get("name"):
            return JsonResponse({"error": "name field is required"}, status=400)

        # The deploy pipeline forwards sites.country verbatim, so it may be a
        # name ("Canada") rather than an ISO code. Muni.country is read as an
        # alpha-2 code throughout the app, so normalize before storing. Be
        # liberal in what we accept: an unresolvable country falls back to the
        # one implied by the state, then to the stored value, and only then to
        # the field default, rather than failing the webhook over one field.
        country = to_iso_code(data.get("country"))
        if not country:
            country = country_for_state(muni_data.get("state")) or self._stored_country(
                subdomain
            )
        if country:
            muni_data["country"] = country
        else:
            muni_data.pop("country", None)

        # Get previous state before updating so we can detect content updates.
        try:
            old_muni = Muni.objects.get(subdomain=subdomain)
            old_pages = old_muni.pages
            old_hash = old_muni.source_hash
        except Muni.DoesNotExist:
            old_pages = None
            old_hash = ""

        muni, created = Muni.objects.update_or_create(
            subdomain=subdomain, defaults=muni_data
        )

        new_pages = muni.pages
        new_hash = muni.source_hash
        pages_changed = old_pages is not None and old_pages != new_pages

        # Compare against what was actually indexed, not just the previous
        # webhook payload. Otherwise a retry after a failed enqueue sees the
        # new hash already stored and skips the update forever.
        hash_needs_index = bool(new_hash) and new_hash != muni.indexed_hash

        if created:
            should_backfill = True
            requested_mode = "auto"
            reason = "new municipality"
        elif new_hash:
            if hash_needs_index:
                should_backfill = True
                if pages_changed:
                    requested_mode = "auto"
                    reason = f"content and pages changed ({old_pages} → {new_pages})"
                else:
                    requested_mode = "full"
                    reason = "content hash changed with unchanged page count"
            elif pages_changed:
                should_backfill = True
                requested_mode = "auto"
                reason = f"pages changed ({old_pages} → {new_pages})"
            else:
                should_backfill = False
                requested_mode = "auto"
                reason = "unchanged"
        else:
            # Legacy senders do not provide content_hash. Preserve page-count
            # behavior, and retry when the most recent run for this muni failed
            # (e.g. the queue was unavailable on the first delivery).
            if pages_changed:
                should_backfill = True
                reason = f"pages changed ({old_pages} → {new_pages})"
            else:
                latest_run = (
                    muni.indexing_runs.order_by("-received_at").first()
                    if not created
                    else None
                )
                should_backfill = bool(
                    latest_run
                    and latest_run.status == "failed"
                    and latest_run.source_pages == new_pages
                )
                reason = (
                    "retrying failed indexing run" if should_backfill else "unchanged"
                )
            requested_mode = "auto"

        from django.utils import timezone

        from meetings.models import IndexingRun

        if should_backfill:
            run = IndexingRun.objects.create(
                municipality=muni,
                source_pages=new_pages,
                source_hash=new_hash,
                source_last_updated=muni.last_updated,
                pages_before=old_pages,
                hash_before=old_hash,
                requested_mode=requested_mode,
                action="queued",
                reason=reason,
            )
            # Refresh per-search tracking before the backfill inserts new pages.
            # This must run before the backfill is enqueued: update_search advances
            # last_checked_for_new_pages, and the completion-time check depends on
            # that cutoff predating the pages the backfill will create.
            try:
                muni.update_searches()

                import django_rq

                from meetings.tasks import backfill_municipality_meetings_task

                queue = django_rq.get_queue("default")
                job = queue.enqueue(
                    backfill_municipality_meetings_task, muni.id, run.id
                )
                job_id = str(getattr(job, "id", "") or "")
                run.rq_job_id = job_id
                run.action = (
                    "queued_full" if requested_mode == "full" else "queued_auto"
                )
                run.save(update_fields=["rq_job_id", "action", "updated_at"])
                logger.info(
                    "indexing webhook queued subdomain=%s run_id=%s job_id=%s "
                    "mode=%s reason=%s",
                    subdomain,
                    run.id,
                    job_id,
                    requested_mode,
                    reason,
                )
            except Exception as e:
                run.status = "failed"
                run.action = "enqueue_failed"
                run.error_message = str(e)
                run.finished_at = timezone.now()
                run.save(
                    update_fields=[
                        "status",
                        "action",
                        "error_message",
                        "finished_at",
                        "updated_at",
                    ]
                )
                logger.error(
                    "indexing webhook enqueue failed subdomain=%s run_id=%s error=%s",
                    subdomain,
                    run.id,
                    e,
                    exc_info=True,
                )
                return JsonResponse(
                    {
                        "error": "Failed to enqueue indexing",
                        "indexing_run_id": str(run.id),
                    },
                    status=503,
                )
        else:
            run = IndexingRun.objects.create(
                municipality=muni,
                source_pages=new_pages,
                source_hash=new_hash,
                source_last_updated=muni.last_updated,
                pages_before=old_pages,
                hash_before=old_hash,
                requested_mode=requested_mode,
                action="skipped",
                reason="unchanged",
                status="skipped",
                finished_at=timezone.now(),
            )
            logger.info(
                "indexing webhook skipped subdomain=%s run_id=%s pages=%s hash=%s",
                subdomain,
                run.id,
                new_pages,
                new_hash,
            )

        # Prepare response data
        response_data = {
            "id": str(muni.id),
            "subdomain": muni.subdomain,
            "name": muni.name,
            "state": muni.state,
            "country": str(muni.country),
            "kind": muni.kind,
            "pages": muni.pages,
            "last_updated": muni.last_updated if muni.last_updated else None,
            "latitude": muni.latitude,
            "longitude": muni.longitude,
            "popup_data": muni.popup_data,
            "created": muni.created,
            "modified": muni.modified,
            "action": "created" if created else "updated",
            "indexing_run_id": str(run.id),
            "indexing_status": run.status,
        }

        status_code = 201 if created else 200
        return JsonResponse(response_data, status=status_code)
