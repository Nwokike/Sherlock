"""Application-wide constants."""

APP_NAME = "Sherlock"
APP_VERSION = "2.6.1"
APP_BUILD_NUMBER = 19

# ── Update & Distribution URLs ─────────────────────────────────────────
UPDATE_CONFIG_URL = (
    "https://raw.githubusercontent.com/Nwokike/Sherlock/main/version.json"
)
PLAY_STORE_URL = "https://play.google.com/store/apps/details?id=ng.kiri.sherlock"
GITHUB_RELEASES_URL = "https://github.com/Nwokike/Sherlock/releases/latest"
GITHUB_REPO_URL = "https://github.com/Nwokike/Sherlock"

# ── LM Router engine (Colab/DDGS pattern) ───────────────────────────
# Fetched live on every cold start; never vendored or version-pinned here.
KIRI_ENGINE_URL = "https://router.kiri.ng/run.py"
KIRI_ENGINE_USER_AGENT = f"Sherlock/{APP_VERSION} (+https://router.kiri.ng)"
KIRI_ROUTER_HOST = "127.0.0.1"
KIRI_ROUTER_BASE_PORT = 8082
KIRI_ROUTER_SPAN = 10
KIRI_PROBE_TIMEOUT = 0.5
KIRI_HEALTH_TIMEOUT = 2.0
KIRI_PROBE_MISS_TTL = 30.0
KIRI_STICKY_COOLDOWN = 60.0
# Catalog refreshes keep model availability/latency current (Colab cadence).
KIRI_CATALOG_REFRESH_S = 300.0

# ── Kiri family (About rows) ──────────────────────────────────────────
CONTACT_EMAIL = "onyeka@kiri.ng"
KIRI_APPS_URL = "https://kiri.ng/projects"
KIRI_APPS_PLAY_URL = (
    "https://play.google.com/store/apps/dev?id=5797833969564243342"
)
PRIVACY_POLICY_URL = "https://kiri.ng/privacy"
TERMS_OF_SERVICE_URL = "https://kiri.ng/terms"

# ── Storage keys ──────────────────────────────────────────────────────
STORAGE_HISTORY = "sherlock_history"
STORAGE_THEME = "sherlock_theme"
STORAGE_CACHED_SITES = "sherlock_cached_sites"
STORAGE_NSFW = "sherlock_nsfw"
STORAGE_EXCLUSIONS = "sherlock_exclusions"
STORAGE_TIMEOUT = "sherlock_timeout"
STORAGE_LOCAL_DB = "sherlock_local_db"
STORAGE_SELECTED_SITES = "sherlock_selected_sites"
STORAGE_ONBOARDING_DONE = "sherlock_onboarding_done"
STORAGE_MANIFEST = "sherlock_manifest"
STORAGE_SEARCH_MODE = "sherlock_search_mode"
STORAGE_EMAIL_TIMEOUT = "sherlock_email_timeout"
STORAGE_EMAIL_CONCURRENCY = "sherlock_email_concurrency"
STORAGE_EMAIL_ONLY_FOUND = "sherlock_email_only_found"
STORAGE_EMAIL_FINGERPRINT = "sherlock_email_fingerprint"
STORAGE_EMAIL_RETRY = "sherlock_email_retry"
STORAGE_EMAIL_ALLOW_LOUD = "sherlock_email_allow_loud"
STORAGE_EMAIL_CATEGORIES = "sherlock_email_categories"
STORAGE_EMAIL_MODULES = "sherlock_email_modules"
STORAGE_EMAIL_CROSS_SCAN = "sherlock_email_cross_scan"
STORAGE_EMAIL_CROSS_LINKS = "sherlock_email_cross_links"
STORAGE_EMAIL_CROSS_EMAILS = "sherlock_email_cross_emails"
STORAGE_EMAIL_PDF_MEDIA = "sherlock_email_pdf_media"
STORAGE_PROXY_POOL = "sherlock_proxy_pool"
STORAGE_PROXY_URL = "sherlock_proxy_url"
STORAGE_ENRICHMENT_MODE = "sherlock_enrichment_mode"
STORAGE_SEARCH_KEYWORDS = "sherlock_search_keywords"
STORAGE_DEEP_ENRICH = "sherlock_deep_enrich"
STORAGE_COOKIES_PATH = "sherlock_cookies_path"
STORAGE_I2P_PROXY = "sherlock_i2p_proxy"
STORAGE_CHECK_DOMAINS = "sherlock_check_domains"
STORAGE_DB_UNHEALTHY = "sherlock_db_unhealthy"
STORAGE_SCAN_DEPTH = "sherlock_scan_depth"
STORAGE_CACHED_RESULTS = "sherlock_cached_results"
STORAGE_ACTIVE_JOB = "sherlock_active_job"
STORAGE_RECURSIVE_SEARCH = "sherlock_recursive_search"
STORAGE_EXTRACT_INFO = "sherlock_extract_info"
STORAGE_MAX_CONNECTIONS = "sherlock_max_connections"
STORAGE_RETRIES = "sherlock_retries"
STORAGE_DNS_RESOLVER = "sherlock_dns_resolver"
STORAGE_CLOUDFLARE_URL = "sherlock_cloudflare_url"
STORAGE_PERMUTE = "sherlock_permute"
STORAGE_IGNORE_IDS = "sherlock_ignore_ids"
STORAGE_INCLUDE_TAGS = "sherlock_include_tags"
STORAGE_EXCLUDE_TAGS = "sherlock_exclude_tags"
STORAGE_SORT_AZ = "sherlock_sort_az"
STORAGE_AUTO_DISABLE = "sherlock_auto_disable"
# Model picked from the LM Router catalog (router-only AI). The old key is
# read once so an existing selection survives the 2.3.0 upgrade.
STORAGE_AI_MODEL = "sherlock_ai_model"
LEGACY_STORAGE_AI_MODEL = "sherlock_openai_model"
# Phone mode (phonsint).
STORAGE_PHONE_REGION = "sherlock_phone_region"
STORAGE_PHONE_TIMEOUT = "sherlock_phone_timeout"
STORAGE_PHONE_CONCURRENCY = "sherlock_phone_concurrency"
STORAGE_PHONE_CATEGORIES = "sherlock_phone_categories"
STORAGE_PHONE_MODULES = "sherlock_phone_modules"

# ── Search modes ──────────────────────────────────────────────────────
MODE_USERNAME = "username"
MODE_EMAIL = "email"
MODE_PHONE = "phone"

# ── Scan depth options ────────────────────────────────────────────────
# One source of truth for the depth UI. `None` means the whole loaded
# database (upstream default, no top slice). Values are user-exposed tiers,
# never hidden caps; labels and available counts are read live from the DB.
SCAN_DEPTHS: tuple[tuple[str, int | None], ...] = (
    ("all", None),
    ("5000", 5000),
    ("2500", 2500),
    ("1000", 1000),
    ("500", 500),
)
SCAN_DEPTH_VALUES = frozenset(key for key, _limit in SCAN_DEPTHS)


def depth_limit(depth: str) -> int | None:
    """Top-N limit for a scan-depth key, or None for the whole database."""
    for key, limit in SCAN_DEPTHS:
        if key == depth:
            return limit
    return None


# ── Numeric control ranges (one source of truth for UI + load clamping) ──
EMAIL_TIMEOUT_RANGE = (5, 30)
EMAIL_CONCURRENCY_RANGE = (4, 30)
PHONE_TIMEOUT_RANGE = (5, 30)
PHONE_CONCURRENCY_RANGE = (1, 5)
REQUEST_TIMEOUT_RANGE = (5, 60)
MAX_CONNECTIONS_RANGE = (10, 100)

# TLS profiles for UserScanner's impersonation-backed validators.
# `auto` follows the device class; the others are explicit curl_cffi targets.
EMAIL_FINGERPRINTS: tuple[tuple[str, str], ...] = (
    ("auto", "Auto (device class)"),
    ("chrome150", "Chrome 150"),
    ("chrome131", "Chrome 131"),
    ("chrome131_android", "Chrome 131 Android"),
    ("chrome120", "Chrome 120 (upstream)"),
)
EMAIL_FINGERPRINT_VALUES = frozenset(key for key, _label in EMAIL_FINGERPRINTS)


def clamp_range(value: int, bounds: tuple[int, int]) -> int:
    """Keep a stored setting inside the range its control exposes."""
    low, high = bounds
    return max(low, min(high, value))

# ── AdMob unit IDs ─────────────────────────────────────────────────────
# Native unit created in AdMob for Sherlock. Empty string disables native
# ads cleanly (the builder returns a zero-size control); release-tag CI
# blocks tagging while this is empty or still a Google test unit.
AD_NATIVE_UNIT_ID = "ca-app-pub-5679949845754640/8204587054"
# Inline list cadence: Results and Sites use every 10; History mirrors DDGS
# (every 5). Short lists still get one ad after their last row; empty lists
# keep a single pinned Small ad.
AD_LIST_EVERY = 10
AD_HISTORY_EVERY = 5

# ── Error messages ────────────────────────────────────────────────────
ERR_NETWORK = "Network error. Check your connection."
ERR_GENERIC = "Something went wrong. Please try again."
ERR_OPEN_URL = "Couldn't open link — try again."
ERR_INVALID_EMAIL = "Please enter a valid email address."
ERR_INVALID_PHONE = (
    "Please enter a valid phone number with country code, or choose the "
    "matching region."
)

# ── Connectivity messages ─────────────────────────────────────────────
MSG_OFFLINE = (
    "You're offline. Searching needs a connection — history and settings still work."
)
MSG_ONLINE = "You're back online."
MSG_SEARCH_OFFLINE = (
    "You're offline, so scans can't reach sites. Check your connection and try again."
)
