"""Bundled changelog shown by the update dialog when the app is up to
date — works fully offline. One line per release; keep the entry for the
current APP_VERSION in sync when bumping (guarded by tests)."""

CHANGELOG: dict[str, str] = {
    "2.6.1": (
        "• The app now opens immediately while the site database loads in the background, so onboarding and every screen stay responsive\n"
        "• Update checks run on every app open, resume and reconnect without duplicate requests, so a new release is offered without pressing Check for Updates\n"
        "• Lists now show native ads inline after every 10 items (History every 5, with one ad on short lists) instead of a pinned bottom ad\n"
        "• Large result lists reuse unchanged rows and only refresh when the visible window changes, keeping live scans responsive\n"
        "• Result cards no longer repeat the Found/Not Found status badge, and confidence levels (High / Medium / Low) are labelled and explained in the app\n"
        "• Changing site filters now reuses the already-loaded database instead of reloading it; DB-health and site-database log noise is aggregated into single summaries\n"
    ),
    "2.6.0": (
        "• Maigret 0.6.8: 32,000+ live sites, upstream false-positive fixes, and confidence badges on claimed profiles\n"
        "• Flet 1.2.3 upgrade: new Android/desktop runtime, smoother dialogs and Back handling, faster file operations, and Search now sends the keyboard's Search action\n"
        "• Banner ads replaced with native Medium and Small ads styled to match Sherlock, with no glass frames; settings, home, results, history, and site selection each use the right size, and interstitials run on Flet Ads 1.2's AdPreloader\n"
        "• Bundled Database now truly selects the database packaged with Maigret 0.6.8; Update Site Database switches to the downloaded copy\n"
        "• Scans now show Initializing until the first result lands instead of a frozen 0/N\n"
        "• Build 18: Android builds move to JDK 21; Windows installer metadata follows Flet's recommended setup\n"
    ),
    "2.5.1": (
        "• Username scans now reach 100%: Maigret timeout defaults are counted as errors instead of being silently dropped\n"
        "• Recursive search now opens a review sheet with discovered IDs; choose which target to scan instead of automatic full-database rescans and duplicate results\n"
        "• Maigret stays unpatched: false-positive site fixes arrive through upstream releases and the existing Update Site Database action\n"
    ),
    "2.5.0": (
        "• Email engine rebuilt on UserScanner: every installed validator and the WomanLog false positive is gone\n"
        "• Loud checks are a real switch: off by default, enable them in Settings or from the email search bar with live counts\n"
        "• Every email option exposed: categories, modules, timeout, concurrency, TLS profile, retries, NSFW scope, and PDF profile photos\n"
        "• Email and phone categories/modules are tappable searchable pickers, not comma-separated boxes\n"
        "• Loud checks require an explicit consent tap; exporting during a live scan says to wait for it to finish\n"
        "• Android Back now navigates (results → Home, Settings/History → Home tab) instead of closing the app\n"
        "• Email PDF and XMind exports join CSV, JSON, TXT, Markdown, and HTML\n"
        "• Pivot review on by default: after an email scan, tap the usernames and addresses found in profiles to scan them\n"
        "• Hudson Rock breach intelligence for username and email results, with an explicit consent step before any query\n"
        "• Proxy pool rotates one proxy per email scan; the single proxy still covers Maigret and other HTTP paths\n"
        "• Export sheets, the graph dialog, and the History confirm no longer reappear after dismissal or navigation\n"
        "• Removed Holehe and the Adobe-only recovery toggle; every email setting now maps to a live UserScanner option\n"
    ),
    "2.4.0": (
        "• New Phone mode (beta): silent account checks with masked email, display name, profile photo and regional datacenter hints\n"
        "• Phone results, history, cached reopen, exports and the shade notification are fully wired\n"
        "• Email checks retry through rate limits and render recovery details; TLS fingerprint bumped to chrome150\n"
        "• Every option verified against the engines: no dead settings\n"
    ),
    "2.3.1": (
        "• PDF Intelligence Dossier saves again: a corrupt cached avatar is now detected, discarded, and skipped instead of aborting the report\n"
        "• Identity Network Analysis scrolls properly on phones, so hubs and communities are no longer cut off\n"
        "• Interactive graph viewer works on Android: pyvis templates load from the packaged zip and the graph opens through a local loopback link instead of a file:// URI\n"
        "• Email export no longer offers PDF/XMind (username-only); email graph targets the email address with no phantom Unknown account\n"
        "• XMind category sheets generate cleanly without the addSheet warning\n"
        "• Same live database with 11,000+ platforms and every 2.3.0 feature; this patch is export and viewer fixes only\n"
    ),
    "2.3.0": (
        "• 11,000+ platforms: Maigret 0.6.7's live database; the exact count is shown in the app and grows with database updates\n"
        "• Every returned field is now shown — dossiers, cards, PDF/HTML/Markdown and graphs render the complete record\n"
        "• socid-extractor 0.1.2: 272 schemes, URL-aware extraction, fixed Gravatar hashes\n"
        "• Flet 1.1.4: real installed version/build, pull-to-refresh, themed inputs, responsive settings, smoother 10k-row lists\n"
        "• No artificial caps: full history and caches, every recursive target, all shared URLs; Top 5k/2.5k scopes added\n"
        "• Every Maigret engine option exposed: Cloudflare bypass, permutation, tags, ignored IDs, file import, DB update/stats, AI analysis through the built-in LM Router (live model list, report sent to the model you pick)\n"
        "• Recursive discoveries now join the main result set with a “via” tag instead of replacing it; the primary scan is never lost\n"
        "• Email: TLS profile choice, one retry of blocked checks, and a per-platform re-check from the dossier\n"
        "• AI Analysis opens a live preview: spinner while the router works, then a scrollable report with Save and Copy\n"
        "• The AI model list shows only models the router reports active; the export still tries the whole chat catalog before saying none answered\n"
        "• Run AI Analysis in the background and it reopens with the finished report; also one tap from the results toolbar\n"
        "• Username and email scans can run together; a second scan of the same type is blocked instead of silently cancelling the first\n"
        "• Full-database scans (11,000+ live sites) can take several minutes: keep them running in the background with a live Android notification, progress, and Cancel\n"
        "• A completion alert opens the same Results when you tap it; the screen wake lock releases when you leave, while a partial CPU lock keeps the scan running\n"
        "• Two live scans show stacked progress notifications; after Android destroys the activity the notification becomes a persistent “N scans running” summary that only Cancel or completion removes, and reopening lands on the scan still running (or Home when both are)\n"
        "• Notification permission is checked again before every scan or AI action, with a Proot-style Settings row when blocked\n"
        "• Interstitials now cover major actions with a 60-second global cooldown\n"
        "• The app reads the database size live; copy uses a 11,000+ floor instead of a hardcoded total\n"
        "• AI analysis is a background job now — the report reopens on the current page if Android recreates the activity\n"
        "• Email scans no longer freeze at 0% while the 181 validators load\n"
        "• Results and network lists render in chunks, so thousands of rows no longer freeze the screen\n"
        "• AI Analysis works on Android builds that ship dependencies as sitepackages.zip (the prompt is read through zip-aware resources)\n"
        "• Database statistics scrolls; compressed native libraries cut the APK download size back down\n"
        "• What's New shows one clean bullet per line, Proot-style\n"
        "• Biometric History lock removed — no fingerprint dependency, History opens directly"
    ),
    "2.2.0": (
        "• 5,200+ platforms: Maigret 0.6.6 database doubled\n"
        "• Recursive search on by default, category presets, scope-to-filter\n"
        "• Email rebuilt on holehe-v2: 181 validators, honest results, new exports\n"
        "• Bot-protection badges, tappable PDF links, interactive graph viewer\n"
        "• Biometric History lock, offline font, 21MB smaller, 229 tests + CI gates"
    ),
    "2.1.0": (
        "• Full dependency squeeze and 3,300+ platform polish\n"
        "• Full ecosystem integration on 3,300+ sites engine\n"
        "• Username engine upgraded to Maigret with 3,300+ platforms\n"
        "• Fix: msgpack-safe site selection (list instead of set)"
    ),
    "2.0.0": (
        "• Dual-Mode OSINT: Username & Email search\n"
        "• 120+ platforms email check via holehe\n"
        "• Profile enrichment (bio, location, followers)\n"
        "• Redesigned results with recovery hints\n"
        "• Privacy-first: 100% on-device OSINT"
    ),
}


def notes_for(version: str) -> str:
    """Changelog entry for a version, falling back to the newest entry.

    The dict is newest-first, so the fallback is the first value (not
    `reversed`, which returned the oldest release).
    """
    return CHANGELOG.get(version) or next(iter(CHANGELOG.values()), "")
