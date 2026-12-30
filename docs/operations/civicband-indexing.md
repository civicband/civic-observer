# CivicBand to Civic Observer Indexing Operations

CivicBand deploys call `post_deploy`, which POSTs site metadata and a content
hash to `/munis/api/update/<subdomain>/`. The observer records an
`IndexingRun`, enqueues the RQ backfill, and completes the run only after pages
are reconciled, search caches are invalidated, and saved-search checks are
queued.

## Environment

Observer:

| Variable | Purpose |
| --- | --- |
| `WEBHOOK_SECRET` | Bearer token accepted by the update webhook. Rotate if exposed. |
| `INDEXING_ALERT_EMAIL` | Comma-separated alert recipients. Empty disables email. |
| `INDEXING_QUEUED_STALE_MINUTES` | Default `30`. Queued runs older than this alert. |
| `INDEXING_RUNNING_STALE_HOURS` | Default `2`. Running runs with no update for this long alert. |

CivicBand:

| Variable | Purpose |
| --- | --- |
| `OBSERVER_URL` | Observer base URL (default `https://civic.observer`). |
| `CIVIC_OBSERVER_WEBHOOK_SECRET` | Must match observer `WEBHOOK_SECRET`. `WEBHOOK_SECRET` is accepted as a fallback. |

The sender raises after retries on network errors, 5xx, 429, or permanent
rejection, so a failed webhook fails the deploy job and is visible in Sentry.
The observer returns 503 when it cannot queue work, allowing sender retries.

## What triggers a backfill

- New municipality: full backfill.
- Page count changed: incremental backfill (±6 months).
- Content hash changed with the same page count (page text edit): full
  reconcile.
- Same page count and same content hash: recorded as a skipped `IndexingRun`.

Full reconciles only write rows that changed, so unchanged pages do not bump
`MeetingPage.modified` or re-fire saved-search alerts.

## Inspecting runs

Admin: `/admin/meetings/indexingrun/` shows decision, mode, status, per-document
stats, and errors. `Muni.source_hash` is the latest hash from CivicBand;
`Muni.indexed_hash` is the hash completed by a matching run.

```bash
python manage.py audit_indexing
python manage.py audit_indexing --json
```

`audit_indexing` is read-only and exits nonzero on problems.

## Monitoring

Run hourly (for example from `public-works` cron):

```bash
python manage.py check_indexing_health
```

It checks for failed or completed-with-errors runs (last 24h), stuck queued or
running runs, munis whose `source_hash != indexed_hash`, and page-count
mismatches for recently active munis. On problems it sends at most one email per
local day, prints a summary, and exits nonzero. When healthy it prints nothing
and exits zero.

Signals to watch:

- Webhook 401/503: sender raises and deploy job fails.
- `IndexingRun.status=failed`: task exception, visible in Sentry and the admin.
- `indexing_status=completed_with_errors`: some rows failed; hash is not marked
  indexed, so the health check keeps flagging it.
- `source_hash` never matches `indexed_hash`: queue/worker stall or skipped
  completion.
