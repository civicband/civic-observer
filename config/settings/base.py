from pathlib import Path
from typing import Any

from environs import env

BASE_DIR: Path = Path(__file__).resolve().parent.parent.parent

INSECURE_SECRET_KEY: str = (
    "django-insecure-b-epto38!pfzefkm75o8^mi88b*=lu+r$bw^_op6frmhj$zo0m"
)

SECRET_KEY: str = env.str("SECRET_KEY", INSECURE_SECRET_KEY)

DEBUG: bool = env.bool("DJANGO_DEBUG", default=False)

ALLOWED_HOSTS: list[str] = env.list("ALLOWED_HOSTS", ["localhost", "127.0.0.1"])

DJANGO_APPS: list[str] = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
]

THIRD_PARTY_APPS: list[str] = [
    "django_tailwind_cli",
    "anymail",
    "widget_tweaks",
    "stagedoor",
    "django_rq",
]

LOCAL_APPS: list[str] = [
    "users",
    "municipalities",
    "searches",
    "meetings",
    # Migrations-only after Release 2; research.0004 depends on notebooks.0003.
    "notebooks",
    "apikeys",
    "notifications",
    "analytics",
    "clip",
    "research",
    "watch",
]

INSTALLED_APPS: list[str] = DJANGO_APPS + THIRD_PARTY_APPS + LOCAL_APPS

MIDDLEWARE: list[str] = [
    "django.middleware.security.SecurityMiddleware",
    "whitenoise.middleware.WhiteNoiseMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]

ROOT_URLCONF: str = "config.urls"

TEMPLATES: list[dict[str, Any]] = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [BASE_DIR / "templates"],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.debug",
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
                "analytics.context_processors.umami_context",
            ],
        },
    },
]

WSGI_APPLICATION: str = "config.wsgi.application"

DATABASES: dict[str, dict[str, Any]] = {
    "default": {
        "ENGINE": "django.db.backends.sqlite3",
        "NAME": BASE_DIR / "db.sqlite3",
    }
}

# PgBouncer compatibility: Disable server-side cursors for transaction pooling mode
# When using pgBouncer in transaction mode, server-side cursors cannot persist
# across transactions, so Django must use client-side cursors instead
DISABLE_SERVER_SIDE_CURSORS: bool = True

# Redis Cache Configuration
# Using django-redis for high-performance caching with compression
CACHES: dict[str, dict[str, Any]] = {
    "default": {
        "BACKEND": "django_redis.cache.RedisCache",
        "LOCATION": env.str("REDIS_URL", "redis://redis:6379/1"),
        "OPTIONS": {
            "CLIENT_CLASS": "django_redis.client.DefaultClient",
            # HiredisParser is optional - falls back to PythonParser if hiredis not installed
            # Removed PARSER_CLASS to allow automatic selection
            "SOCKET_CONNECT_TIMEOUT": 5,
            "SOCKET_TIMEOUT": 5,
            "COMPRESSOR": "django_redis.compressors.zlib.ZlibCompressor",
            "CONNECTION_POOL_KWARGS": {
                "max_connections": 50,
                "retry_on_timeout": True,
            },
        },
        "KEY_PREFIX": "civicobs",
        "TIMEOUT": 300,  # 5 minutes default
    }
}

# Absolute ceiling for an uncapped alert scan. A cutoff usually keeps this far
# below the ceiling; the ceiling only protects memory on pathological backfills.
SEARCH_MAX_RESULT_IDS = env.int("SEARCH_MAX_RESULT_IDS", 200_000)
# How many ids one backend round-trip fetches while paging an uncapped scan.
SEARCH_RESULT_PAGE_SIZE = env.int("SEARCH_RESULT_PAGE_SIZE", 10_000)

AUTHENTICATION_BACKENDS = (
    "stagedoor.backends.EmailTokenBackend",
    "django.contrib.auth.backends.ModelBackend",
)

STAGEDOOR_LOGIN_REDIRECT = "/searches/"
LOGIN_URL = "/login/"
LOGOUT_REDIRECT_URL = "/"
STAGEDOOR_REQUIRE_ADMIN_APPROVAL = False
STAGEDOOR_ENABLE_EMAIL_OVERRIDE = True
STAGEDOOR_SINGLE_USE_LINK = True
STAGEDOOR_SITE_NAME = "CivicObserver"
STAGEDOOR_SUPPORT_EMAIL = "noreply@civic.observer"

AUTH_PASSWORD_VALIDATORS: list[dict[str, str]] = [
    {
        "NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator",
    },
    {
        "NAME": "django.contrib.auth.password_validation.MinimumLengthValidator",
    },
    {
        "NAME": "django.contrib.auth.password_validation.CommonPasswordValidator",
    },
    {
        "NAME": "django.contrib.auth.password_validation.NumericPasswordValidator",
    },
]

LANGUAGE_CODE: str = "en-us"

TIME_ZONE: str = "UTC"

USE_I18N: bool = True

USE_TZ: bool = True

STATIC_URL: str = "/static/"
STATIC_ROOT: Path = BASE_DIR / "static"

# Only include static dir if it exists
_STATIC_DIR = BASE_DIR / "frontend"
STATICFILES_DIRS: list[Path] = [_STATIC_DIR] if _STATIC_DIR.exists() else []

TAILWIND_CLI_SRC_CSS = "frontend/css/source.css"

STATICFILES_STORAGE: str = "whitenoise.storage.CompressedManifestStaticFilesStorage"

MEDIA_URL = "/media/"
MEDIA_ROOT: Path = BASE_DIR / "media"

DEFAULT_AUTO_FIELD: str = "django.db.models.BigAutoField"

AUTH_USER_MODEL: str = "users.User"

# Email configuration
EMAIL_BACKEND = "anymail.backends.postmark.EmailBackend"
ANYMAIL = {
    "POSTMARK_SERVER_TOKEN": env.str("POSTMARK_SERVER_TOKEN", ""),
}

# Default email settings
DEFAULT_FROM_EMAIL = "Civic Observer <noreply@civic.observer>"
SERVER_EMAIL = "Civic Observer <server@civic.observer>"

# Django-RQ configuration
REDIS_URL = env.str("REDIS_URL", "redis://localhost:6379/0")
RQ_QUEUES: dict[str, dict[str, Any]] = {
    "default": {
        "URL": REDIS_URL,
        "DEFAULT_TIMEOUT": 600,  # 6 minutes for backfill tasks
    },
}
RQ_SHOW_ADMIN_LINK = True

# Research set materialization runs on its own queue so a 500k-row snapshot
# never delays alert delivery on ``default``.
RESEARCH_QUEUE = "research"
RQ_QUEUES["research"] = {
    "URL": REDIS_URL,
    "DEFAULT_TIMEOUT": 1800,
}

# Initial ceiling from the design; tune after research_benchmark results.
RESEARCH_SET_MAX_ITEMS = env.int("RESEARCH_SET_MAX_ITEMS", 500_000)
RESEARCH_INLINE_SET_MAX_ITEMS = env.int("RESEARCH_INLINE_SET_MAX_ITEMS", 1_000)
RESEARCH_JOB_TIMEOUT = env.int("RESEARCH_JOB_TIMEOUT", 1800)
RESEARCH_STATEMENT_TIMEOUT_MS = env.int("RESEARCH_STATEMENT_TIMEOUT_MS", 900_000)
RESEARCH_USE_SQL_MATERIALIZATION = env.bool("RESEARCH_USE_SQL_MATERIALIZATION", True)
RESEARCH_INLINE_EXPORT_MAX_ROWS = env.int("RESEARCH_INLINE_EXPORT_MAX_ROWS", 10_000)
# Above this many items in the current view, skip state/municipality/year/type
# facet counts on the set browser and show disposition counts only.
RESEARCH_FACET_SYNC_MAX = env.int("RESEARCH_FACET_SYNC_MAX", 100_000)

# Backfill Configuration
INCREMENTAL_BACKFILL_MONTHS = 6  # ±6 months from today
FULL_BACKFILL_BATCH_SIZE = 10  # API pages per job (10 pages = ~10k records)
BACKFILL_API_PAGE_SIZE = 1000  # Records per API request
# A batch may process ~10k rows with per-row upserts, so give it more than the
# queue's short default timeout.
BACKFILL_JOB_TIMEOUT = 900  # seconds

# API Key Validation
CORKBOARD_SERVICE_SECRET = env.str("CORKBOARD_SERVICE_SECRET", "")
CIVIC_BAND_DOMAINS = env.list(
    "CIVIC_BAND_DOMAINS",
    ["civic.band", "adversely-star-koala.edgecompute.app"],
)
CDN_URL = env.str("CDN_URL", "https://cdn.civic.band")

# Notification Channel Settings
DISCORD_BOT_TOKEN = env.str("DISCORD_BOT_TOKEN", "")
BLUESKY_BOT_HANDLE = env.str("BLUESKY_BOT_HANDLE", "")
BLUESKY_BOT_PASSWORD = env.str("BLUESKY_BOT_PASSWORD", "")
MASTODON_ACCESS_TOKEN = env.str("MASTODON_ACCESS_TOKEN", "")
MASTODON_INSTANCE_URL = env.str("MASTODON_INSTANCE_URL", "https://mastodon.social")

# CivicBand Watch
F5BOT_FEED_URL = env.str("F5BOT_FEED_URL", "")
WATCH_DATA_DIR = env.str("WATCH_DATA_DIR", str(BASE_DIR / ".cache" / "watch"))
WATCH_INGEST_LOCK_SECONDS = env.int("WATCH_INGEST_LOCK_SECONDS", 3600)
# Comma-separated recipients for stale-ingest alerts. Empty disables email.
WATCH_ALERT_EMAIL: list[str] = env.list("WATCH_ALERT_EMAIL", [])
# Comma-separated recipients for the weekly summary email.
WATCH_SUMMARY_EMAIL: list[str] = env.list("WATCH_SUMMARY_EMAIL", [])
# Hours without a successful ingest before the pipeline is considered stale.
WATCH_STALE_HOURS = env.int("WATCH_STALE_HOURS", 6)

# Optional LLM place classification. Disabled and unconfigured by default; the
# deterministic extractor must work on its own.
WATCH_LLM_ENABLED = env.bool("WATCH_LLM_ENABLED", False)
WATCH_LLM_BASE_URL = env.str("WATCH_LLM_BASE_URL", "")
WATCH_LLM_API_KEY = env.str("WATCH_LLM_API_KEY", "")
WATCH_LLM_MODEL = env.str("WATCH_LLM_MODEL", "")
WATCH_LLM_TIMEOUT = env.int("WATCH_LLM_TIMEOUT", 20)

# Deploy webhook → backfill indexing health
# Comma-separated recipients for indexing pipeline alerts. Empty disables email.
INDEXING_ALERT_EMAIL: list[str] = env.list("INDEXING_ALERT_EMAIL", [])
# A webhook run stuck queued longer than this triggers the health alert.
INDEXING_QUEUED_STALE_MINUTES = env.int("INDEXING_QUEUED_STALE_MINUTES", 30)
# A running run with no update for this long triggers the health alert.
INDEXING_RUNNING_STALE_HOURS = env.int("INDEXING_RUNNING_STALE_HOURS", 2)

# Umami Analytics
UMAMI_ENABLED: bool = False
UMAMI_WEBSITE_ID: str = "522b42fb-2e46-4ba3-9803-4e17c7824958"
UMAMI_SCRIPT_URL: str = "https://analytics.civic.band/sunshine"
