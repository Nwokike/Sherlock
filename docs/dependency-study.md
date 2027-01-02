# Sherlock Dependency Deep-Study

> **Date:** 2026-09-23 · **Method:** six sub-agent study packets, each reading the
> installed `.venv\Lib\site-packages` source *and* upstream git/PyPI history, cross-referenced
> against a three-agent audit of the app's integration surface, venv inventory, and demand-side
> pain list (TOP-10). Upstream versions studied: flet 1.0.1, flet-ads 1.0.1, maigret 0.6.6,
> holehe-v2 1.0.3, curl-cffi 0.16.3, socid-extractor 0.1.1 + all 79 sub-dependencies
> (83 lock packages, ~126 MB site-packages).
>
> Findings tagged **[FIXED]** were already landed in Phase 2 of this update.

---

## 0. 2.5.0 update — UserScanner replaces Holehe (2026-12-13)

The historical sections below describe the 2.2/2.3 stack. Email is no longer
Holehe-based:

- **Dependency:** `holehe-v2` removed; `user-scanner 1.5.2.7` added (MIT,
  pure-Python wheel, active upstream). Its transitive set (`httpx<0.29`,
  `curl_cffi`, `socksio`, `colorama`, `rich`) was already installed, so the APK
  delta is the validator sources, not new native libraries.
- **Installed surface:** 220 email validators across 20 categories. 169 run by
  default; 51 are *loud* (`LOUD_MODULES["email"]`) and are opt-in through the
  app's Loud Checks switch (default off, live counts in Home and Settings).
- **Root cause fixed:** the reporter's WomanLog false positive came from
  Holehe's old `proactiveapp.com/account/login_native_v1` endpoint returning
  HTTP 200 `INCORRECT_PASSWORD` for a nonexistent address, which Holehe mapped
  to TAKEN. UserScanner posts to
  `womanlog.com/womanlogweb/service/sessions_v1`, which returns HTTP 401
  `EMAIL_NOT_FOUND`; the app now maps that to Not Registered. Verified live with
  `sherlock-probe-9f3a7c2e@example.com`.
- **Loader:** `importlib.resources.files("user_scanner").joinpath("email_scan")`
  + package imports. `pkgutil.walk_packages` is not enough because
  `email_scan/women_health/` has no `__init__.py`; `Path.glob` fails inside
  Android's `sitepackages.zip`. Covered by a zip-package regression test.
- **Not imported:** `user_scanner.core.email_orchestrator` (it monkeypatches
  every `httpx` client constructor process-wide) and the MCP server. The
  app-owned adapter replaces only
  `user_scanner.core.impersonate.impersonate_request_async` with a
  `curl_cffi.AsyncSession` contextvar so the 45 impersonation-backed validators
  keep proxy, timeout, TLS fingerprint, and cancellation.
- **Exposed options:** timeout, concurrency, TLS profile, NSFW scope,
  categories, module allow-list, loud checks, retry of blocked checks, profile
  photos in PDF, proxy pool rotation, pivot review (handles/addresses), and
  consent-gated Hudson Rock breach intelligence. Cross-scan's CLI-only
  depth/sweep batch orchestrator is deliberately not used; pivot review offers
  the same extracted targets as one-tap scans on the app's cancellable engines.
- **Removed dead controls:** `no_password_recovery` (the Adobe-only toggle from
  the Holehe era), method filtering, and the unused cross-scan depth/sweep
  state.
- **Username stays Maigret:** UserScanner's 2,550 username modules are mostly
  synchronous and run through a 250-thread executor; Maigret remains async,
  covers 11,000+ live sites, and supports true per-scan cancellation.

## 0. Executive summary

- The dependency bump (flet 0.86.5→1.0.1, maigret 0.6.5→0.6.6, holehe→holehe-v2 1.0.3) is
  complete and verified: **196 tests pass, ruff clean, CI gate added**.
- holehe-v2 is a full rewrite (181 validators vs 121, modern UAs, honest error messages) —
  `email_service.py` was ported to drive validators per-module under our own semaphore
  (v2's `run_all()` has no progress/cancel/timeout) **[FIXED]**.
- The study surfaced **~40 concrete capability proposals** ranked in §8, the biggest being:
  real recursive search (dead advertised toggle), maigret category/country presets, email
  dossier exports, interactive graph viewer, ~20 MB size trims, proxy-everywhere, and
  protection-badge UX.
- Bugs found & fixed along the way: compiled-DB pickle trusted across maigret versions, cache
  hash comparing pickle-bytes vs source-bytes (never matched), `socks5://` proxies silently
  broken on every httpx path (socksio missing → added `httpx[socks]`), stale CI pinning
  `holehe==1.61` wheels on Python 3.12.

---

## 1. P1 — flet 1.0.1 + flet-ads 1.0.1 + oauthlib

### Git history (0.86.5 → 1.0.1, 2026-08-01 → 2026-09-22)

| Tag | Highlights |
|---|---|
| 0.86.5 | flet-ads construction crash fixed (guard moved to `before_update`); Android `false` permissions emit manifest-remove |
| 1.0.0.dev0 | **All deprecated APIs removed** (#6693); InputBorder enum→class hierarchy; client actions; macOS signing lanes; component-diff fix (#6826) |
| 1.0.0 | **Client actions stable** (`action=` on 10 controls); flet-local-auth; exit contract `_exit` (no atexit/flush guarantee); `use_dialog` IndexError fix; `[tool.flet.boot_screen]` named screens |
| 1.0.1 | Service `init()` registration fix; **child-component click-loss fix** (#6859 — "Control with ID not found"); ListTile-in-Row fix; Pyodide 3.14 stack |

### Key verdicts

- **Render batching: NO change.** flet 1.0.1 still sends one wire patch per `page.update()`
  with no time-based coalescing (`messaging/session.py:663-750` drains a set per wake, then
  sends immediately). The app's 2 Hz render flusher stays. The real lever is
  **targeted `page.update(*controls)`** (`controls/page.py:819`) + `ft.memo` so each flush
  patches only the progress subtree.
- **oauthlib is inert** — only used by `flet.auth.AuthorizationService` (no login flow here).
  Prune-safe at build time (~0.7 MB).
- **`page.client_storage` is gone** — replacement `ft.SharedPreferences` service
  (`services/shared_preferences.py:13-97`). Our hasattr-guarded fallback means file storage
  runs everywhere we ship today (correct); web/Pyodide persistence would need SharedPreferences
  **[verified, no crash path]**.

### Unused capabilities mapped to pains

| # | Capability | API | Landing | Effort | UX |
|---|---|---|---|---|---|
| P1-1 | Targeted patching | `page.update(*controls)` + `ft.memo`/`use_memo`/`use_callback` | `main.py` flusher, progress bump sites | M | scan jank ↓ |
| P1-2 | `use_dialog` identity-preserving dialogs | `flet.use_dialog` (#6814 fix) | `app_shell.py` AlertDialog/BottomSheet | S | dialogs survive re-renders (cursor/focus) |
| P1-3 | **Client actions** (no Python round-trip) | `action=ft.OpenUrl(url)` / `ft.CopyToClipboard(data)` / `ft.ShareText(text)` — args precomputed at build | result cards, profile dialog, update dialog | S/button | snappier taps; fixes iOS Safari gesture gating |
| P1-4 | Biometric lock | separate pkg `flet-local-auth`: `LocalAuthentication().authenticate()` | History/settings gate | M (dep+perm) | optional app lock |
| P1-5 | `NativeAd` | `ft.NativeAd(unit_id, template_style=…)` | `ad_service.py` | M | higher-yield ad unit |
| P1-6 | **Offline font** | `page.fonts={"Outfit": "fonts/Outfit-Variable.ttf"}` (local asset path) | `main.py:228-234` | S | offline first paint, no webfont flash |
| P1-7 | TextField borders → `border=OutlineInputBorder(...)` | see §repairs | 4 screen sites | S | **[FIXED]** survives 1.3.0 removal |
| P1-8 | Consent order + `show_privacy_options_form` when REQUIRED | `ConsentManager` full API | `ad_service.py` | S | GDPR-correct revenue path |

Android risks: keep ads behind `is_mobile()` (they raise on desktop/web); InterstitialAd is
**one-shot** (new instance per show — our keep-alive pattern already does this); UMP
`request_consent_info_update()` must run first at every launch (it does).

---

## 2. P2 — holehe-v2 1.0.3 + curl-cffi 0.16.3 (historical — superseded by §0)

### Facts

- **181 validators** (`load_validators()` → `{name: async fn(email) -> Result}`), all
  module-owned clients; v2 core at `holehe_v2/core/{loader,runner,result,helpers,impersonate}.py`.
- Supply chain: **PyPI (1.0.3) is ahead of the public repo (frozen at 1.0.0)** — 2 commits,
  0 stars, license stub. Risk **MEDIUM** → pin `holehe-v2==1.0.3` via lock (done) and treat
  the 10 richest modules as smoke-test targets. curl-cffi risk LOW (active, MIT, ships
  **android arm64 wheels** — verified `cp314-android_24_arm64_v8a`).
- `run_all()` verdict: **do not use** — no callback, no cancel; only 1/181 honours
  `set_global_timeout()`; 18 impersonate-path modules have **no timeout at all**.

### Port (landed) — `src/services/email_service.py` **[FIXED]**

- Drives each validator under our `Semaphore(4..30)` + `asyncio.wait_for(timeout)` on the
  existing worker-thread/private-loop architecture; cancel Event + task-cancel path preserved.
- `Result` → buckets: `is_taken→found`, `is_available→not_found`, `is_error→` message
  classifier `_is_rate_limited` (`429|rate.?limit|waf|cloudflare|datadome|captcha|forbidden|
  bot challenge|ip flagged|403` word-bounded) → `rate_limited`, else `unavailable`.
  This **replaces** the old contextvar HTTP-status hack with v2's honest messages.
- `method_filter` **removed everywhere** (user decision — v2 has no method metadata);
  `no_password_recovery` kept (only `adobe` of the original 4 exists in v2).
- Enrichment arrives **in-band**: `Result.extra/media` → `EmailResult.others` (gravatar
  bio/verified_accounts/phones/emails, github login, etsy stats, avatar URLs — 4 media producers).
- Proxy: v2 ignores it (0/181 accept the param) → **env injection** (`HTTP(S)_PROXY`) scoped
  to the scan + `httpx[socks]` added so socks5 works (P5 found it was silently broken).
- Fingerprint: wrapped `impersonate_request_async` pre-load; stealth toggle now picks
  **chrome131** (UI labels updated) vs upstream chrome120.
- Domain: `urlparse(url)` or name-derived (`chess_com→chess.com`); walmart's prose-url bug
  and rappi's `reason=` TypeError handled/tested.

### Unused capabilities → proposals

| # | Proposal | Effort | UX |
|---|---|---|---|
| P2-1 | Stream `extra`/`media` into email dossier cards (avatar thumbnails, k/v fields) — extends results_screen's existing `others` rendering | M | richer email results |
| P2-2 | gravatar `profile_url` → real profile-URL enrichment (fixes the documented 0% email-enrichment gap for the ~1 producer that has one) | S | email mode gets avatars/bios |
| P2-3 | Fingerprint rotation per scan (chrome131 / chrome131_android / safari184…) — inventory in §2.1 | S | stealth ↑ |
| P2-4 | Pin + smoke-test the 10 richest validators in CI-live | S | regression safety |

### curl-cffi 0.16.3 fingerprint inventory (this wheel)

`edge99-101, chrome99-150 (+android99/131), safari153-2601 (+ios), firefox133-147, tor145`
+ aliases `chrome→chrome150, firefox→firefox147, safari→safari2601, chrome_android→chrome131_android`.
Rotation cost: new connection per fingerprint → keep ONE per scan.

---

## 3. P3 — maigret 0.6.6 + aiohttp stack + socid-extractor

### Facts

- DB census: **5,897 total / 5,203 enabled / 23 engines** (was 3,302/2,611) — app copy
  "3,300+"/"All 3.3k" is stale everywhere (README, pyproject description, settings labels,
  tests). ~300 sites (6%) bot-walled (`protection` tags) — the badge population.
- `maigret()` signature (`checking.py:1209-1234`) exposes **cookies, tor_proxy, i2p_proxy,
  check_domains, cloudflare_bypass, keywords, id_type, forced` — none wired today.
- **Connector injection: NOT possible** (checker built internally, `checking.py:337-344`,
  per-site sessions, no shared DNS cache — prewarm-300 warms a cache nobody reads). Clean
  fix = monkeypatch `SimpleAiohttpChecker.check` (same pattern as `_SilentBar`) with a
  shared connector (`ttl_dns_cache=300, limit_per_host=6`) or upstream PR `connector_kwargs`.
- socid-extractor: 164 schemes, 52 url_mutations; app harvests the display fields but leaves
  **all id-bearing schemes** (orcid, yandex, steam, 77 `*username` schemes) unused — they are
  the recursion fuel.

### Proposals

| # | Proposal (P3 design sketches in study source) | Theme | Effort | UX |
|---|---|---|---|---|
| P3-1 | **Recursive search, for real**: pass 2 via `maigret.maigret.extract_ids_from_results(container, db)` + `ranked_sites_dict(id_type=…)`, depth ≤2, cap 20 new targets, gated by the existing `state.recursive_search` toggle | features | M | **high** (advertised-but-dead toggle becomes real) |
| P3-2 | **Preset chips that re-query**: `ranked_sites_dict(tags=[…])` — coding 332, crypto 95, dating 47, gaming 518, social 803; country tags ru 1398/de 131/ua 126/us 115… (consider dropping `ru` from default row — dwarfs all) | features | M | high |
| P3-3 | **Deep-enrich toggle** (Off / Parse / Parse+Mutations): `is_enrich_enabled=True` → `run_url_mutations` (≤3 extra GETs per CLAIMED site, cap `MAX_MUTATIONS_PER_SITE=3`, cross-site filter); surface `enrich_requests` count in header | features | S | med (costs traffic — metered warning) |
| P3-4 | **Protection badges**: bridge `result.error` (CheckError `.type/.desc`) + `site.protection` into `SiteResult`; BOT set → "bot-walled", `Connecting failure` → "dead"; show `errors.py:solution_of()` advice on tap | UX | M | high (honest error triage) |
| P3-5 | **One-tap report exports** via `maigret.report` (CSV/TXT/JSON simple+ndjson/Markdown/HTML/XMind/Neo4j all work with installed deps; PDF needs absent `xhtml2pdf`) + `generate_report_context()` | features | M | high |
| P3-6 | **Sampled DB-health panel**: `self_check()` on N=50 random enabled sites off-scan-path; `get_db_stats()` counters (`sites.py:678-730`) → Coverage cards; auto-disable failing sites next-scan | features | M | med |
| P3-7 | Cookies jar TextField → `cookies=` (0.6.6 fixed multi-domain import); i2p proxy field; `check_domains` toggle desktop-only (aiodns dies on Android). **Tor field REMOVED by owner — it breaks on Android** | stealth | M | med |
| P3-8 | Shared-connector monkeypatch (`ttl_dns_cache=300`, `limit_per_host=6`) + keep prewarm; retune defaults: mobile scan depth → 500 (upstream default; full scans now 2× longer), max_connections 25 on metered | perf | M | med |
| P3-9 | `keywords=` field → KeywordMatch badge (`KeywordMatchStatus`) | features | S | low-med |

### Risks (P3 §G)

- **Pickle schema skew confirmed**: `MaigretSite` has no `__slots__`, but 0.6.6 added
  `stated_fields`/`url_regexp` with no class defaults → old pickles crash in
  `update_from_engine`. Version check **[FIXED]** + source-hash fix **[FIXED]**.
- 3,424 sites (58%) ship no `checkType` (engine-injected at load) — `ValueError Unknown check
  type` path at `checking.py:893-897` should be verified against executor worker error path.
- `#`-in-username now percent-encoded upstream (probe + display) — inherited automatically.

---

## 4. P4 — reporting cluster (reportlab, pillow, networkx, pyvis, xmind, jinja2, pycountry, lxml)

- **reportlab 5.0.1: all 8 of our imports verified present with unchanged signatures** —
  no breakage (tests green). `pillow>=9` now a hard dep (unconditional `from PIL import` in
  `lib/utils.py:15`) → 15 MB rides along with PDF feature.
- **networkx pinned <3.0.0 by maigret** (`METADATA:37`) — our call set is 3.x-safe
  (zero-kwarg `node_link_data`), upgrade blocked upstream only. Unused algos available now:
  **louvain** (alt-account clustering), **pagerank**, betweenness (cap-gate).
- **pyvis 0.3.2 (dormant, 2023)**: interactive viewer path = `Network(cdn_resources="in_line")`
  → self-contained HTML → needs **flet-webview** (no WebView in core flet; Markdown can't run
  JS) with url_launcher fallback. pyvis hard-imports `IPython.display.IFrame` at module top
  → ipython subtree cannot be pruned while maigret's graph report exists (unless stub-shimmed —
  P5 rates that **high risk**).
- **pycountry 20 MB of 22 MB is `locales/`** (gettext) — our calls (`countries.get`,
  `search_fuzzy`, `subdivisions`, `remove_accents`) are served by `databases/` only; nothing in
  `db.py` reads locales → **trim to `en` post-sync is safe** (smoke-test `flag`/`official_name`).
- jinja2: maigret ships `simple_report.tpl` — reusable shape for an offline HTML report.

| # | Proposal | Theme | Effort |
|---|---|---|---|
| P4-1 | Clickable PDF URLs (`<a href>`, drop 120-char truncation) | exports | S |
| P4-2 | Enrichment field/value Tables in PDF + XMind markers by evidence richness (priority-1..5, task-done) | exports | S |
| P4-3 | **Prune `pycountry/locales` → `en`** (~19 MB) + regression test | size | S |
| P4-4 | PDF footer/page numbers via `onLaterPages` + branded watermark | exports | S |
| P4-5 | Avatar thumbnails in PDF (PIL resize → `Image` flowable) | exports | M |
| P4-6 | **Interactive Graph Viewer** (pyvis in_line + flet-webview, clipboard fallback) | features | M |
| P4-7 | Louvain/PageRank identity analytics ("possible alt accounts") | features | M |
| P4-8 | Offline HTML report (vendored jinja2 template) — also unblocks **email-mode export** (app_shell hard-errors today) | exports | M |
| P4-9 | XMind relationships for shared evidence + fold Uncategorized | exports | M |
| P4-11 | XMind multi-sheet per category | exports | L |

---

## 5. P5 — dead weight + shared plumbing

### CRITICAL

- **`socks5://` was broken on every httpx path** — `socksio` absent → httpx raises
  `ImportError` on socks proxies, swallowed by broad excepts (silent no-proxy). aiohttp leg
  (main scan) and curl_cffi leg worked. → **fixed: `httpx[socks]` added [FIXED]**; shared-client
  work below completes it.

### Measured sizes (du, on-disk)

jedi 25M · pycountry 22M (locales 20M) · PIL 15M · networkx 11M · lxml 9M · reportlab 6.6M ·
pygments 5.5M · flet 4.6M · pyvis 3.8M · ipython-subtree ~33M total (shared pygments) ·
flask stack ~2.3M · alive-progress chain ~0.46M.

### Removal verdicts

| Target | Win | Mechanism | Risk |
|---|---|---|---|
| pycountry locales → `en` | ~19 MB | post-`uv sync` prune of staging dirs (exact placement pending P6's bundle-mechanism read) + keep `en/` dir present | med (data-only; smoke-test) |
| oauthlib | 0.7 MB | staging prune; function-level flet imports only (OAuth) | low |
| flask stack + click | ~2.3 MB | staging prune; only consumer is `maigret/web/app.py` | low |
| ipython subtree | ~33 MB | needs `IPython/display.py` IFrame stub after delete; breaks maigret graph-HTML only | **high** — behind APK `unzip -l` proof |
| alive-progress chain | 0.46 MB | **REJECT** — module-level import in `maigret/checking.py:16`, every scan needs it | high |
| msgpack-cache | 0 | **skip** — JSON debuggability wins | — |

### Plumbing proposals

| # | Proposal | Theme | Effort |
|---|---|---|---|
| P5-1 | **Shared httpx client**: `get_shared_client()` with `Limits(max_connections=50, keepalive=20)`, phased `Timeout`, `proxy=state.proxy_url` — replaces 3 throwaway pools (`update_service.py:61`, `cache_service.py:234`, email fallback) + socks fix | stealth/perf | S |
| P5-2 | pycountry locales prune (same as P4-3) | size | S |
| P5-3 | oauthlib prune | size | S |
| P5-4 | Bound `asyncio.to_thread` fan-out with `anyio.CapacityLimiter(8-16)` | perf | S |
| P5-5 | Lazy `networkx` import in `graph_service.py:17` (module-level today → RAM at startup) | perf | S |
| P5-6 | flask stack prune | size | S |
| P5-7 | ipython stub-prune (behind proof) | size | M/high |
| P5-C | CI size-report step (draft YAML in study) — `ls -l` artifacts + `du` top-15 + `unzip -l` prune verification | CI | S |

---

## 6. P6 — dev/test toolchain + flet build pipeline

- **Prune mechanism SOLVED**: flet packages deps via `dart run serious_python:package` with
  `-r <dep>` per **`project.dependencies`** (`build_base.py:2490-2531`) into
  `<build>/site-packages` — a post-build `rm` CANNOT shrink artifacts. The supported channel
  is **`[tool.flet.cleanup] package_files = [...]`** globs → `--cleanup-package-files`
  (`build_base.py:2679-2717`). `--exclude` is app-files only.
- **Dev deps never ship**: packager never reads `[dependency-groups]` — pytest/ruff cannot
  leak into artifacts; no flag needed.
- **Pytest hardening (P6-1)**: `strict_markers`, `strict_config`, `addopts=["-ra","-q"]`,
  `pytest-timeout>=2.4` + `timeout=60` for live hangs. **Warning policy (owner rule — no
  suppression, ever):** `filterwarnings` has NO `ignore` entries; warnings raised by OUR
  modules escalate to hard errors (must be fixed), third-party warnings print in every run's
  warnings summary and are never silenced. Do NOT add asyncio_mode or the flet pytest plugin
  (would provision a Flutter test host on every run — suite uses FakePage).
- **Ruff expansion (P6-2), measured**: adopt `UP,B,Q,C4,PERF,ERA,I,T20,DTZ` — counts
  UP 4 / I 18 / ERA 1 / C4 2 / PERF 3 (rest 0), all auto-fixable except 3 PERF401 rewrites +
  1 ERA reword → green. Reject `SIM(25: try/except/pass is our defensive style), RUF006
  (65 fire-and-forget tasks are correct Flet idiom), ARG(174 false positives), N(PascalCase
  components), S(605 — asserts in tests)`.
- **Offline font (P6-4)**: TTF → `src/assets/fonts/Outfit-Variable.ttf` (that's where
  `tool.flet.app.path="src"` + `assets_path=src/assets` points, `build_base.py:2047`), then
  `page.fonts={"Outfit": "fonts/Outfit-Variable.ttf"}` — relative asset paths are supported
  alongside URLs.
- Bytecode compile ON by default (`--compile-app/--compile-packages`); cleanup-packages ON;
  `FLET_LOG_LEVEL` is `flet run -v/-vv` only. Cheat-sheet: `flet run -v | flet clean |
  flet doctor | flet build apk --python-version 3.14 -v`.

| ID | Proposal | Theme | Effort |
|---|---|---|---|
| P6-1 | pytest strict config + warnings-as-errors + timeout | C | S |
| P6-2 | ruff UP/B/Q/C4/PERF/ERA/I/T20/DTZ adoption (+`--fix`) | C | S |
| P6-3 | pytest-timeout dev dep | C | S |
| P6-4 | Bundle Outfit TTF (offline first paint) | P | S |
| P6-5 | `[tool.flet.cleanup] package_files` prune list (enables P4-3/P5-3/P5-6 savings) | P | S |
| P6-6 | CI: `ruff --statistics` + artifact size-report + `unzip -l` prune verification | C | S |
| P6-7 | README dev cheat-sheet | C | S |

---

## 7. Demand-list → study crosswalk (TOP-10 from app audit)

| # | Demand item | Covered by | Status |
|---|---|---|---|
| 1 | Whole-tree re-render / 2 Hz flusher | P1 verdict: flusher stays; targeted patches + memo = the win (P1-1) | backlog |
| 2 | Non-preemptive sherlock cancel vs preemptive email cancel | email cancel preserved in port **[FIXED]**; sherlock drain noted, lower priority | partial |
| 3 | Dead `recursive_search` toggle | P3-1 design ready | backlog #1 candidate |
| 4 | Chrome-124 TLS staleness | chrome131 now; rotation P2-3 | **[FIXED]**/backlog |
| 5 | Proxy username-only | email env-proxy **[FIXED]** + socks **[FIXED]**; update/avatar still bare → P5-1 | partial |
| 6 | Export asymmetry (email/XLSX/graph/PDF top-10) | P4-1/4/5/6/8 + P3-5 | backlog |
| 7 | CI zero gates / holehe 1.61 pin / py3.12 drift | quality job + pin removal + py3.14 **[FIXED]** | done |
| 8 | Caps/truncations (history 50, cache 30, share 20, PDF 10) | revisit after features land | deferred |
| 9 | Mobile DNS fragility / prewarm-300 | P3-8 shared connector + P1-6 font | backlog |
| 10 | Rate-limit noise / thin error UX | v2 taxonomy **[FIXED]** + P3-4 badges | partial |

---

## 8. Consolidated ranked backlog

*Final ranking (all six packets in). Themes:* **F**=features/exports · **P**=perf/size ·
**S**=stealth/networking · **C**=CI/quality.

| Rank | ID | Item | Theme | Effort |
|---|---|---|---|---|
| 1 | P6-1/2/3 | Toolchain hardening: pytest strict+warnings-as-errors+timeout, ruff UP/B/Q/C4/PERF/ERA/I/T20/DTZ | C | S |
| 2 | P6-5 + P4-3/P5-3/6 | `[tool.flet.cleanup] package_files` prune list: pycountry locales→en, oauthlib, flask (~21 MB) | P | S |
| 3 | P6-4 | Bundle Outfit TTF → `src/assets/fonts/` (offline first paint) | P | S |
| 4 | P5-1 | Shared httpx client + proxy-everywhere (update/avatar) | S/P | S |
| 5 | P6-6 | CI: ruff --statistics + size report + unzip prune verification | C | S |
| 6 | copy | "3,300+" → "5,200+" everywhere (README, pyproject, settings, tests, version.json) | C | S |
| 7 | P3-1 | **Recursive search** (real, via extract_ids_from_results) | F | M |
| 8 | P3-2 | Preset chips that re-query (tags= engine filter) | F | M |
| 9 | P3-4 | Protection badges (CheckError bridge) | F | M |
| 10 | P4-1/2/4 | PDF polish: clickable URLs, enrichment tables, footer | F | S |
| 11 | P3-5 | One-tap report exports (maigret.report suite) | F | M |
| 12 | P4-8 | Offline HTML report + email-mode export | F | M |
| 13 | P1-3 | Client-action buttons (open/copy/share) | F | S |
| 14 | P3-8 | Shared DNS connector + mobile depth-500 default | P/S | M |
| 15 | P2-1/2 | Email dossier extras/avatars + gravatar enrichment | F | M/S |
| 16 | P1-1 | Targeted `page.update(*controls)` flush | P | M |
| 17 | P4-6 | Interactive graph viewer (flet-webview) | F | M |
| 18 | P4-7 | Louvain/PageRank alt-account analytics | F | M |
| 19 | P3-3 | Deep-enrich toggle (mutations) with metered warning | F | S |
| 20 | P2-3 | Fingerprint rotation (chrome131_android on mobile) | S | S |
| 21 | P1-2 | use_dialog for scan-surviving dialogs | P | S |
| 22 | P3-6 | Sampled DB-health panel | F | M |
| 23 | P3-7 | Cookies jar + i2p fields (Tor removed by owner) | S | M |
| 24 | P1-5 | NativeAd experiment | S/C | M |
| 25 | P1-4 | flet-local-auth biometric lock | F | M |
| 26 | P5-4/5 | anyio limiter + lazy networkx | P | S |
| 27 | P5-7 | ipython stub-prune (behind APK proof) | P | M/high |
| 28 | P6-7 | README dev cheat-sheet | C | S |

---

## 9. Phase 2 repairs log (landed in this update)

1. **Bump + sync**: flet/flet-ads 1.0.1, maigret 0.6.6, holehe-v2 1.0.3, reportlab 5.0.1,
   socksio 1.0.0; dead weight removed with old holehe (trio/tqdm/bs4/termcolor/outcome…).
2. **CI quality gate**: version-consistency check (pyproject ↔ version.json ↔ workflow),
   ruff + `pytest -m "not live"` gate before any build; `holehe==1.61`/`stem` pre-compile and
   Python 3.12 pins removed; metainfo copy refreshed; `build_number` dispatch default fixed.
3. **Email port to holehe-v2** (§2) — email mode restored, method-filter removed, proxy +
   chrome131 fingerprint wired, 181-module dynamic totals, 26 new/updated tests.
4. **flet 1.0 migrations**: boot_screen schema, 4× TextField borders, ElevatedButton in test
   helper, client_storage verified.
5. **Cache hardening**: maigret_version validation on load + source-hash comparison fix +
   site-count assertion refresh.
6. **Housekeeping**: phantom `sherlock-app` workspace member removed.

## 10. Implementation status (landed in v2.2.0 / build 12)

**Wave A**: toolchain hardening (pytest strict config, module-scoped warnings-as-errors with
**zero ignore entries** per owner rule, ruff UP/B/Q/C4/PERF/ERA/I/T20/DTZ, pytest-timeout) ·
`[tool.flet.cleanup] package_files` prune list (~21 MB: pycountry locales, oauthlib, flask
stack) · bundled Outfit font (offline first paint) · proxy threaded through update/avatar
httpx paths + avatar logs promoted to visible INFO/WARNING · CI `ruff --statistics` + artifact
size report + APK prune verification · copy sweep 3,300+→5,200+ / 121→181 (historical
changelog/version records untouched).

**Wave B**: **recursive search** (opt-in, depth-2 by construction, 20-target cap, 500-site
username scope, full-DB for rare id types, staleness-safe target appending) · **protection
badges** (CheckError bridge → WAF status, typed chips, `solution_of` advice line, protection
shield, keyword-hit chips, snapshot round-trip) · **category presets** (Dating + FR/GB/JP/IN
chips, "Scope to Filter" button via the O(1) tag index → selected-sites persistence).

**Wave C**: PDF tappable URLs (no truncation) + gold footer/page numbers + enrichment
field-tables + XMind evidence markers · **email-mode exports** CSV/JSON/TXT (replaces the
hard-error) with visible guidance for PDF/XMind · holehe-v2 `Result.extra/media` rendering
(avatars + ≤6 fact lines per card).

**Version**: 2.2.0 / build 12 consistent across pyproject, version.json, workflow defaults —
CI version gate passes. Suite: **212 passed + 1 live deselected, ruff clean, no ignored
warnings**.

**Wave D (owner: "do everything")**: every deferred item landed —
**P1-1** use_memo active-tab card lists (one hook per mode branch, membership-keyed) ·
**P1-2** use_dialog portals for AppShell export/graph dialogs + History confirm (page-overlay
dialogs in profile/update/settings keep show_dialog — they're re-render-immune and converting
them requires cross-file close-callback threading for zero behavioral gain) ·
**P1-3** client-side `ft.OpenUrl` actions with a page-context fallback (`core/actions.py` —
actions bind services at construction, so out-of-app builds fall back to the Python launcher
with its visible errors; copy operations stay Python-side for live-state payloads) ·
**P1-4** biometric History lock (`flet-local-auth` dep + service + Settings toggle + unlock UI +
`USE_BIOMETRIC` permission) · **P1-5** NativeAd preview in Settings/Troubleshooting (Google
TEST unit, mobile-gated, honest failure messages) · **P2-2** email avatar-cache warming ·
**P3-3** Deep Enrichment toggle (`is_enrich_enabled`, mutation-traffic logged per pass) ·
**P3-6** sampled DB-health check (Settings button → 25-site probe → persist flags → excluded on
load, healthy run clears) · **P3-7** cookies/i2p fields + desktop-only domain-check toggle
(Tor removed by owner — breaks on Android) ·
**P3-8** aiohttp connector patch (ttl_dns_cache=300s — prewarm now actually reused) + mobile
scan-depth default 500 · **P3-9** keywords field (KEYWORD badge already bridged) ·
**P4-6** interactive graph viewer (pyvis inline HTML → browser; 700 KB self-contained file) ·
**P4-7** evidence communities + capped betweenness in analytics dialog · **P4-8/P3-5**
Markdown + HTML dossiers (username **and** email modes, export sheet entries, cache-tiered) +
graph Cypher copy · **P4-5** cached-avatar embeds in PDF enrichment cards ·
**P4-9/P4-11** XMind shared-evidence relationships, folded Uncategorized, per-category sheets ·
**P5-1** shared pooled httpx client (proxy-keyed rebuild, closed on page close, per-test reset) ·
**P5-4** anyio CapacityLimiter(12) on enrichment thread offload · **P6-7** README dev
cheat-sheet.

**P1-5 NativeAd preview REMOVED at owner's direction (2026-09-23)**: ads must never be
user-toggleable — Sherlock's monetization is untouchable; `ad_service.py`/`banner_ad.py` were
byte-identical to their pre-update state (verified: empty git diff vs the original commit).
The later 2.6.0 banner-to-native replacement is tracked in §12; `ad_service.py` and UMP
consent remain untouched.
**Defaults restored at owner's direction**: the mobile Top-500 scan-depth default was reverted —
`scan_depth` defaults to `"all"` everywhere, exactly as before the update; new features are all
opt-in/off so out-of-the-box behavior matches the pre-update app.

**P5-7 remains physically blocked** (not deferred by choice): pyvis imports
`IPython.display` at module top; serious_python's cleanup channel only *deletes* files (no
negation/stub support — verified in `build_base.py`), so a partial IPython tree can't be
shipped. Unblocking requires a pyvis fork/override. The CI `/jedi/` probe in the size-report
step measures its presence on every build so the ~33 MB cost stays visible.

---

## 11. 2.3.0 re-study (2026-11-30) — full-utilization pass

**Method:** every declared dependency re-checked against PyPI/GitHub, wheels diffed at the AST/API
level, and a line-by-line app audit (main/shell/core, services, screens/components) cross-checked
against the installed `.venv` source. No API was written from memory.

### Versions

| Package | 2.2.0 | 2.3.0 | Why |
|---|---|---|---|
| flet | 1.0.1 | **1.1.4** | `Page.get_package_info`, `RefreshIndicator`, input/text-field/Markdown themes, `ResponsiveRow` breakpoints, `Semantics.identifier`, `text_input_action`; 1.1.3 scroll/control-id/worker-state fixes |
| flet-ads | 1.0.1 | **1.1.4** | Required by the `flet==1.1.4` pin; API unchanged |
| holehe-v2 | 1.0.3 | 1.0.3 | Already latest |
| httpx | 0.28.1 | **0.29.0** | `FunctionAuth` + min Python 3.10 only; hygiene bump |
| maigret | 0.6.6 | **0.6.7** | DB 5,203 → **10,335** enabled sites; aiohttp header cap fix; nested payload checks; checkType crash fix; `self_check(cookies=)` + recommendations; proxy-aware DB update |
| socid-extractor | 0.1.1 | **0.1.2** | 164 → **272** schemes; `extract(request_url=)`; Chrome 157 UA; ValueError-tolerant transforms; Gravatar hash fix |
| flet-local-auth | 1.0.1 | **removed** | Biometric History lock removed end-to-end (dependency, permission, service, state, UI, tests) |

**Python 3.15:** not adoptable — `flet-dev/python-build` (20261027) ships only
CPython 3.12.16 / 3.13.18 / 3.14.10 and `flet build` supports 3.12–3.14. Flet 1.1.4 bundles 3.14.10.
Revisit when python-build publishes 3.15 assets.

### Adopted capabilities

- **Dynamic field exposure (`core/fields.py`, `components/field_section.py`)** — every key the
  engines return is classified by generic token/value rules, humanised, formatted (dates, numbers,
  URLs, emails, phones, lists, nested maps) and rendered in ordered sections. No field allowlist;
  unknown keys appear under "More Intelligence". Used by profile/email dossiers, result cards,
  PDF/Markdown/HTML reports, XMind notes/evidence and the identity graph. `SiteResult.extra` now
  carries the JSON-safe maigret result + site metadata (rank, protection, keywords, extracted IDs,
  probe fields) through history snapshots.
- **Live data, not literals** — site totals, depth labels, Top-ranked preset, category chips
  (full tag census), email validator count, version/build/installer/signature all come from the
  loaded DB or `Page.get_package_info()`.
- **No artificial caps** — history, result cache, enrichments, recursive targets, shared URLs,
  graph communities and report rows are uncapped. Heavy caches are plain dicts so Flet 1.1's deep
  observable wrapping does not copy 10k-row snapshots.
- **Flet 1.1 behavior fixes** — same-object progress assignment no longer re-renders every tick;
  the worker→main bridge makes one thread-safe `run_coroutine_threadsafe` hop; the sites screen
  patches one row per selection instead of rebuilding 10k controls; graph analytics run off the
  main thread; one shared FilePicker/Clipboard/UrlLauncher/Share/Haptic instance per session.
- **Release pipeline** — `scripts/generate_release_notes.py` feeds the GitHub release body from
  `core/changelog.py`; `resolve-version` reads tag → dispatch input → pyproject (no hardcoded
  fallbacks); releases are always pre-release with `make_latest: false`; `version.json` is synced
  and guarded by tests; CI fails on Google TEST AdMob IDs.

### Android background jobs (2.3.0, flet-notifications 1.1.4)

A full-database sweep (11,000+ live sites) can take several minutes, so scan ownership is process-global. Username and
email scans use independent engines and may run together; a second scan of the same
mode is rejected while it is live, because each engine has one cancel event/worker slot. Scan
ownership lives in `services/job_registry.py` (process-global, no Page references), so a recreated
activity can cancel or reattach to the same work. `services/ui_binding.py` reattaches the current
page: job progress is published through `Page.run_task` so Flet's component scheduler resolves the
new session, never the destroyed old one; the new page gets the live snapshot immediately.
`services/notification_service.py` mounts a fresh page-bound `Notifications` + `ft.Wakelock` pair
per page (screen lock only while visible), and holds a process-global best-effort
`PowerManager.PARTIAL_WAKE_LOCK` through the same job registry so network work continues with the
screen off. The notification center keeps the FGS summary and per-mode progress notifications in
sync with the current page. The FGS uses the
plugin's `com.dexterous.flutterlocalnotifications.ForegroundService` declared as `dataSync`, a LOW
silent channel, progress, and a foreground Cancel action. Completion/failure use separate
auto-cancel IDs. Notification taps set process-global intent fields consumed by AppShell, and the
Results tab/filter now live in observable state, so a recreated page returns to the same surface.
AI export is a process-global job (`services/ai_job.py`) whose result survives the dialog; the
result dialog reopens on the new page. Cold process death is reported as an interrupted scan from
a small persisted descriptor, never as live progress.

### Deliberately not adopted

`socid_extractor.extract(use_ai_fallback=...)` (paid `openai` extra, sends page content off-device);
`MaterialTapTargetSize.SHRINK_WRAP` (shrinks mobile touch targets below 48 dp); DataTable/PWA/web
features (no such controls/target).

### All Maigret engine options (2.3.0)

Exposed and verified one-by-one against `maigret 0.6.7`: timeout, retries, max connections,
DNS resolver, parsing, enrichment, recursion, id ignore list, proxy, I2P, cookies, domain checks,
Cloudflare/FlareSolverr bypass, permutation, include/exclude tags, depth/top-sites, selected sites,
disabled sites, custom DB, live DB update (SHA-256 verified), DB statistics, self-check with
recommendations, A-Z vs engine result order, and AI analysis through the local LM Router
(live `/models` catalog; no API-key settings).
Tor remains intentionally excluded (broken on Android by owner decision). `tests/test_engine_options.py`
captures the kwargs Maigret receives so no option can silently become a no-op.

### AI is router-only (final 2.3.0 decision)

AI in Sherlock is not a chat assistant. It is one optional export that turns the finished
Markdown dossier into a narrative investigation summary. The app therefore ships no external
OpenAI-compatible key/base settings. The LM Router starts with the app and is supervised for the
whole session (attach to an existing router, otherwise fetch and embed `router.kiri.ng/run.py`),
and Settings shows its live status plus the full model catalog. Every real model the router
offers is selectable — high and medium rank first and the fastest of those is the default, but
low/minimal stay available. The router's own `auto` alias is not a model and is excluded.
Only rows the gateway reports **active** are offered, matching DDGS, Colab, and LM Router;
rate-limited/slow/failed rows stay out of the picker. The export walk has no attempt cap and no
wall-clock budget: it tries the active pool first, then refreshes the full chat catalog (active
first, failed excluded) so a temporary rate limit cannot end the analysis before every other
model has been tried. Per-attempt timeout remains 120 s, and the request carries the complete
report with no `max_tokens` or context truncation.

`services/ai_analysis.py` keeps maigret's analyst prompt but reads it through
`importlib.resources`, with a direct `zipfile` fallback for Android's `sitepackages.zip`, and
performs the same streaming chat-completions request itself with httpx. This avoids the upstream
filesystem loader (`Errno 20`) and its stdout token printing without patching upstream code. The
generated report is sent through the router to the selected upstream model; it is not a fully
offline analysis.

### Email option parity (holehe-v2 1.0.3)

The email engine is wrapped validator-by-validator, so the app exposes what the installed
library actually offers: per-validator timeout, concurrency, scoped proxy env injection,
progress/cancel, found-only, JSON/CSV/TXT/Markdown/HTML exports, a TLS-profile choice for the
18 impersonation-backed validators (auto / Chrome 131 / Chrome 131 Android / Chrome 120), a
one-pass retry of rate-limited or unavailable checks at half concurrency, and a targeted
re-check of a single platform from its dossier. `run_all(proxy=...)` is a no-op in 1.0.3 and is
not used; `method_filter`, "frequent rate limit" and a multi-platform password-recovery skip are
not claimed because v2 does not provide that metadata (only Adobe carries a recovery probe).

---

## 12. 2.6.0 re-study (2026-12-31) — Flet 1.2.3, Maigret 0.6.8, native ads

**Method:** re-read the installed `.venv` sources for Flet 1.2.3 / flet-ads 1.2.3 /
flet-notifications 1.2.3 / Maigret 0.6.8, checked the upstream release notes for Flet
1.2.0–1.2.3 and Maigret 0.6.8, and read Flet's current Windows packaging docs and build
template (`Runner.rc`, `cookiecutter.json`). Every API below was verified in source or by
execution, not written from memory.

### Versions

| Package | 2.5.1 | 2.6.0 | Why |
|---|---|---|---|
| flet | 1.1.4 | **1.2.3** | 1.2.0 (Dec 24): Flutter 3.50.4 / CPython 3.14.11 / JDK 21, new ads API, dialog/back fixes, Windows ICU fix; 1.2.1–1.2.3 bug fixes. Runtime-only break fixed: `SegmentedButton.selected` is now a client-updated `set[str]`. |
| flet-ads | 1.1.4 | **1.2.3** | Adds `NativeAd` (SMALL/MEDIUM templates), richer `AdErrorEvent.message/code/domain`, `AdLoadEvent.response_id/adapter`; `PaidAdEvent` unit change unused by app |
| flet-notifications | 1.1.4 | **1.2.3** | No API changes; picks up Flet 1.2's Windows ICU startup fix |
| maigret | 0.6.7 | **0.6.8** | 10,335 → **31,073** username-enabled sites (32,109 raw; 30,767 excluding porn), false-positive fixes, `MaigretCheckResult.confidence` (`high`/`medium`/`low`), optional PDF extra; lock keeps `curl-cffi 0.16.3` (`>=0.16,<0.17.1`) |

### Flet 1.2.3 findings

- **Breaking runtime shape:** `SegmentedButton.selected` is annotated `set[str]` and the docs
  state handlers receive values as a set after a client change. `settings_screen.py` used
  `selected[0]` in three handlers (retries, DNS resolver, enrichment mode); replaced with
  `_selected_segment(control, default)` accepting set/list/str/empty.
- **New API adopted:** `SearchBar.blur()` (async; hides the mobile keyboard). Both the
  SearchBar `on_submit` and the separate Scan button route through `_dismiss_search_keyboard`;
  the previous draft passed no event control, so the call was a no-op for the button.
  `text_input_action=ft.TextInputAction.SEARCH` was added to the Home SearchBar (the Results
  filter already used it), so the mobile keyboard shows a Search action. The fire-and-forget
  blur task awaits a wrapper that logs failures instead of leaking an unhandled task error.
- **NativeAd facts (from installed Python + upstream Dart):** only
  `NativeAdTemplateType.SMALL` (row; 100 dp Android, `max(100, width/4)` iOS) and `MEDIUM`
  (card with image/video; 350 dp Android, `width*9/16+182` iOS). There is **no large
  template**. `_NativeTemplateLayout` constrains width to 400 dp. It is mobile-only
  (`ensure_mobile` rejects web/desktop), auto-requests on mount, takes no space when
  unfilled, and only `adProperties` (`unit_id`, `request`, `template_style`,
  `ad_choices_placement`, `media_aspect_ratio`, `start_muted`) replace the ad — event-handler
  changes do not. `NativeAdTemplateTextStyle` has size/color/bgcolor/font_style only (no
  font family).
- **Dialogs/Back:** 1.2.0 fixed dialog removal/restoration, handler update ordering, two-view
  back pops, and Android Back closing both a dialog and its View. The root
  `View.can_pop`/`on_confirm_pop` handler is still required for in-app Results/Sites →
  dashboard navigation; kept, comments updated. Portal-dialog architecture unchanged.
- **Other 1.2.0 changes checked:** Windows ICU startup fix; Linux desktop client glibc
  2.31/2.35 requirement; `Mmap`/`FileStorage` large-transfer speedups; `use_page_size`;
  DataTable scrolling; WebView on Windows/Linux; WebAuth; CupertinoSheet; Fluent UI; charts.
  `PaidAdEvent.value` now currency units (app has no `on_paid` handler).
- **Not adopted:** `FileStorage`/`SharedPreferences`/`StoragePaths` (existing debounced
  atomic `storage.json` under `FLET_APP_STORAGE_DATA` is stable and tested; Flet docs
  recommend regular files for frequently written data on desktop/mobile; migrating risks
  existing user data); `ft.use_page_size` (responsive helper is called from plain Settings
  row functions, not a component; threading it through 48 `_setting_row` call sites is worse
  than the working `page.on_resize` viewport state); `MobileAds` (constructing the service
  would initialise the ads SDK before UMP consent has been gathered); `AppOpenAd`/`RewardedAd`
  (UX/owner direction); adaptive `BannerAd` sizes (banners removed); `extend_body_behind_appbar`
  (no visual need); consent-gating native ad rendering (preserves existing startup behaviour);
  WebAuth/WebView/CupertinoSheet/DataTable/charts/Fluent UI (not applicable or no benefit);
  SVG-path loading was not proven fixed, so the bytes workaround stays.

### Native ads (banner → native only)

- `components/banner_ad.py` removed; `components/native_ad.py` builds `fta.NativeAd` with
  `AD_NATIVE_UNIT_ID = "ca-app-pub-5679949845754640/8204587054"`. The old `AD_BANNER_UNIT_ID`
  is removed; no `BannerAd` remains anywhere.
- Theme: `SURFACE_CONTAINER_HIGHEST` card (matches app cards), `ON_SURFACE` 15 bold headline,
  `ON_SURFACE_VARIANT` 12 secondary/tertiary, `ON_PRIMARY` on `PRIMARY` 12 bold CTA. Layout-only
  centered wrapper with padding — no bgcolor/border/radius/blur ("no glass").
- Safe gates: desktop/web, missing page, missing `flet_ads`, or empty unit ID return a
  zero-size container. Load logs `response_id`/`adapter`; error logs `message`/`code`/`domain`.
  `_handlers(size)` is `lru_cache`d to module-level functions per size, so a parent re-render
  rebuilds an equal control and does not re-patch the live NativeAd's handlers.
- Placements (owner-confirmed): Home Medium after Recent + Small after feature cards; Settings
  8 alternating slots (Preferences M, Scan Parameters S, Email Intelligence M, Phone
  Intelligence S, Network & Proxy M, Enrichment S, Connection & Speed M, Maigret Engine S;
  Custom Manifest, AI Analysis, Troubleshooting and About ad-free); Results, Sites, History
  pinned bottom slots Small (100 dp; pinned Medium would take 350 dp permanently); Live
  Activity Terminal has no ad.
- The owner confirmed `AD_NATIVE_UNIT_ID` is a real Native unit created in AdMob. CI's
  tagged-release guard rejects empty/test IDs; branch builds may hide native ads while empty.
- UMP `ConsentManager`, the application ID and `main.py`'s consent/preload startup flow are
  unchanged; the interstitial engine now uses `AdPreloader` (below).

### Interstitials — `flet_ads.AdPreloader` (1.2)

- `services/ad_service.py` now uses `fta.AdPreloader(unit_id=…,
  ad_format=PreloadAdFormat.INTERSTITIAL, buffer_size=2)` instead of hand-rolled
  preload/fresh-instance rotation: the Google Mobile Ads SDK keeps the buffer loaded,
  replaces shown/expired ads and retries failed requests itself. The public contract
  (`gather_consent`, `show_privacy_options`, `preload_interstitial`, `show_interstitial`,
  `close`, `interstitial_id`, `USE_TEST_IDS`, 60 s global cooldown) is unchanged.
- `show_interstitial()` still enforces every gate (mobile, shutdown, UMP consent, cooldown),
  checks `get_available_count()` first, returns False without consuming the cooldown when the
  buffer is empty, stamps the cooldown only after `show()` succeeds, and logs
  `AdErrorEvent.message/code/domain` (plus `response_id`/`adapter` on load). Keep-alive uses
  `page.services`; `close()` releases the preloader and is idempotent.

### Maigret 0.6.8

- Release notes: over 31,000 live sites (up from 10,335), eight new engines (MyBB, Discuz!,
  PeerTube, Misskey, DLE, Chevereto, Invision Community, SMF), upstream false-positive fixes
  (0.17% measured on random usernames), `--confidence` levels, optional `maigret[pdf]`
  extra (11 fewer packages in a clean install), `curl-cffi` held `>=0.16,<0.17.1`.
- Measured bundled DB in the installed wheel: 32,109 raw sites; `ranked_sites_dict` gives
  31,073 username sites with adult enabled, 30,767 with `porn` excluded (app default), and
  32,085 when disabled sites are included.
- `MaigretCheckResult.confidence` is set by `checking.get_confidence()` for CLAIMED results:
  high = extracted profile data or profile+absence markers; medium = profile marker or page
  naming the user with no marker; low = status/redirect/absence-only, similar-name search, or
  error-status page. `SiteResult.confidence` carries it into cards (HIGH/MEDIUM/LOW chip,
  color only, tooltip), profile dossier scan metadata, history snapshots/cache restore, and
  Markdown/HTML/PDF/JSON/CSV/XMind exports. No filtering or suppression logic was added;
  Maigret remains unpatched.
- **Bundled Database fix:** previously `_resolve_local_db()` preferred an old
  `synced_data.json` (local copy: 16,606 raw sites) even when Settings said Bundled Database,
  making the toggle effectively dead. Now ON (default) always loads the database packaged
  with the installed Maigret release (existing Android zip-aware extraction copy still
  applies, keyed by content hash); OFF uses `synced_data.json` if present, otherwise falls
  back to bundled. A verified `update_database()` (SHA-256 checked, atomic write) sets
  `state.use_local_db = False`, reloads force, and `AppController.update_database()` persists
  `STORAGE_LOCAL_DB="false"`.
- Clean install kept (no `maigret[pdf]`); app reports remain on its separate `reportlab`.

### Windows packaging (Flet 1.2.3)

- Flet's current Windows guide confirms `flet build windows` leaves a self-contained folder
  and recommends Inno Setup (6.6+).
- Official installer script pattern adopted: extract `ProductName` and `ProductVersion` from
  the built exe via `GetStringFileInfo`, strip `+build` for `AppVersion`, set
  `VersionInfoVersion` from `GetVersionNumbersString`, plus explicit VersionInfo fields,
  upgrade cleanup (`InstallDelete` + `IsUpgrade`), `SafeAppName`, `NextButtonClick` non-empty
  folder guard, `WizardStyle=modern dynamic`, `DisableProgramGroupPage=yes`, standard
  `{cm:...}` messages and a post-install `[Run]` entry. Kept the existing AppId GUID,
  `OutputBaseFilename=Sherlock_Setup`, Start-menu group path (in-place upgrade stability),
  per-user install (`PrivilegesRequired=lowest`, with override dialog), and
  `AppPublisher=Kiri` (because the exe CompanyName is Flet's default `Your Company` — see
  next point). `SetupIconFile` now points at Flet's own generated
  `build\flutter\windows\runner\resources\app_icon.ico`, so the workflow's manual Pillow
  `.ico` step was removed. GitHub's Windows runner ships Inno Setup 6.7.1 with `iscc` on
  `PATH` (Chocolatey registers the shim).
- **Company deliberately not added:** Flet's build template default is
  `company_name = "Your Company"` and Windows stores app data under
  `%APPDATA%\<company>\<product>`; setting `[tool.flet].company` now would move existing
  users' storage. `copyright = "Copyright (C) 2026 Kiri"` was added (metadata only; does not
  affect the storage path). `[tool.flet.linux] categories` was added for the Linux desktop
  entry. Android CI moved from JDK 17 to **JDK 21** (Flet 1.2 / AGP 9.3 requirement).

### Release metadata

- Version **2.6.0 / build 18** in `pyproject.toml`, `core.constants`, and changelog;
  `version.json` intentionally stays at 2.5.1/build 17 until Play Store approval (repo
  policy, guarded by `test_version_json_matches_or_trails_the_app`). README/release copy uses
  the 32,000+ figure (32,109 raw DB entries); the app itself always shows the exact live
  count for the active scope.
- Native unit ID is the production ID confirmed by the owner; CI fails a tagged release if it
  is empty or a Google test ID.
- Deferred until after Play Store approval: `version.json` publish and the awesome-flutter
  PR updating the listed site count/changelog to 32k+.

---

## 14. 2.6.1 (2027-01-01) — non-blocking site DB startup + always-check updates

- **Onboarding/UI freeze:** the first 2.6.1 build gated the whole UI behind a startup
  splash until the site DB finished loading, which held onboarding/Home for up to ~20 s on
  phone. The splash gate and `state.app_ready` were removed: AppShell now renders
  onboarding/Home immediately after local state restore (`_load_saved_state` still restores
  cached site names/counts from storage). `_preload_sites` is scheduled after
  `page.render`/`page.update`, so the first frame is the real screen and the DB warm-up
  never gates the UX.
- **Off-loop load pipeline:** one `_load_sites_snapshot` worker (`asyncio.to_thread`)
  performs path resolution, compiled-DB load/parse, adult + main `ranked_sites_dict`,
  unhealthy filter, sorted site names, tags map, popular list, tag census, and
  `build_sites_indices` + save. Only service pointers and the plain snapshot publish on the
  main loop, with `sites_version` bumped last. The site collections are in
  `AppState._PLAIN_FIELDS` (no Flet wrapping/copying of 31k lists/dicts); `sites_loading`
  and `sites_error` track load status. `json.dumps` of cached site names also runs in a
  worker thread. Measured on this desktop before the change (compiled-DB cache present):
  8.8–9.5 s total, of which the compiled DB load was 7.2–7.6 s in a thread and ~0.9 s of
  synchronous post-processing (heartbeat max gap 0.89–0.92 s) blocked the event loop; the
  remaining wait is now entirely off-loop. After the change the same load kept the
  event-loop heartbeat max gap at 0.09 s (the remaining pause is cyclic GC in the worker,
  reduced from 0.21 s by reusing the read-only site tag objects instead of copying 31k
  lists).
- **Loading/retry UX:** SitesScreen renders the cached list immediately when available,
  shows Loading networks while a load is in flight, and shows a Retry button when a load
  fails. A scan started before the database is ready waits on the in-flight load while
  Results keeps showing Initializing.
- **Automatic update checks:** parity with Proot commit `6d7da7c` ("always-check updates"):
  `check_for_updates` runs on start (existing), on `RESUME`/`SHOW` (`_on_lifecycle_change`,
  scheduled before the connectivity probe) and on connectivity restore
  (`_on_connectivity_change` offline→online), with no throttle.
- Version **2.6.1 / build 19**; `version.json` stays at 2.6.0/build 18 until Play approves
  2.6.1 (repo policy).

---

## 15. 2.6.1 follow-up — inline list ads + Results memo/keying

- **Ad cadence (DDGS/Proot study):** DDGS `insert_history_ads`
  (`DDGS/src/components/native_ad.py:326-350`) inserts a native ad at 1-based position `p`
  when `p == total` or (`total > every and p % every == 0`): short lists still get one ad
  after the last item, longer lists get one every `every` plus a final ad; empty History
  keeps one pinned Small ad. Sherlock now uses that exact cadence in
  `insert_list_ads` for **Results** and **Sites** with `every=10` and **History** with
  `every=5`; sizes alternate **Small → Medium → Small** (owner choice) and controls are
  pooled per `(slot, size)` (`pooled_native_ad`, unavailable/zero-size controls are never
  cached; pool cleared from `AdService.close` and at each `AppController.init` page
  session). Proot's
  `insert_periodic` never adds an ad after the last row; its Display tab has one Medium
  ad after Distros, Apps uses `every=10`, Docker Hub search uses `every=5` (short list) —
  this study informed pooling and alternation, while DDGS supplied the short-list/end
  fallback.
- **Where applied:** Results `_build_result_list` (per-tab slot prefixes, footer/counts
  stay item-based), SitesScreen network rows, HistoryScreen Dismissible rows. The pinned
  bottom Small ad remains only for empty/loading/error/no-match lists; Home and Settings
  fixed ad placements are unchanged.
- **Results rendering optimization:** filtering/sorting is memoized per active mode/list
  with explicit dependencies (mode, list lengths/content signatures, filter, sort, scan
  generation, enrichment for username found tab; focused email rechecks replace
  same-length rows and are caught by the email content signature); inactive-mode
  resolvers are skipped; `_build_result_list` takes a direct `items[:visible_limit]` slice,
  reuses unchanged `ResultCard` controls from a component-scoped cache keyed by
  deterministic row identity (unique suffix on duplicates), and keeps footer counts
  separate. Result cards/ads/footers carry stable keys for Flet keyed reconciliation.
  Desktop benchmark (30k Not Found + 150 Found, real `ResultCard`s):
  before, a 0.5 s progress tick that changed list length rebuilt 150 cards (~0.14 s Python
  + ~0.09 s diff, 303 ops / ~41 KB patch); after, a tail append with unchanged visible
  rows costs ~0.007 s render + ~0.006–0.008 s diff (3–5 ops / under 1 KB), and the footer
  updates to “Showing 150 of … results”; a row entering the top 150 reuses 149/150 cached
  cards and emits only keyed add/move patches for the shifted window.
- **Not changed:** Maigret scan engine, timeouts, concurrency defaults, DNS prewarm,
  storage cache format. Version remains **2.6.1 / build 19**; `version.json` stays at
  2.6.0/build 18 until Play approval.

---

## 16. 2.6.1 follow-up (2027-01-02) — confidence clarity, DB filter reuse, log cleanup

- **Confidence is a level, not a score:** re-read Maigret 0.6.8
  `checking.get_confidence()` and the upstream "Confidence levels" docs / PR #3562.
  High = profile data extracted or the profile marker with no not-found marker; Medium = one
  marker or the page names the user; Low = status/redirect alone, similar-name search,
  or error page. The docs explicitly say it describes the page, not the person, is not
  a probability, and Low does not mean fake. The UI now shows a labelled
  `CONFIDENCE / HIGH|MEDIUM|LOW` badge, an info button opening a "Confidence levels"
  dialog, and a matching callout in the username dossier.
- **Result status badges:** `ResultCard` gained `show_status`; ResultsScreen hides the
  chip when the tab already implies the status (Found/Not Found, all email and phone
  tabs) and keeps it only on the username Errors tab, where WAF and Error rows mix.
  Every tab's status text was previously repeated on every row; email Rate Ltd even
  showed an "Error" chip. Direct `ResultCard` calls default to showing the chip.
- **Filter-only DB reloads:** the worker now computes a local source key
  `(resolved_path, st_mtime_ns, st_size)` and reuses `self._db` when the key matches and
  `force` is false; remote `http(s)` manifests are never reused, `update_database()`
  still forces a reload, and failures preserve the previous DB/key. Measured on this
  desktop with the real 32,109-site DB: compiled-cache unpickle **4.38 s**, one
  in-memory filter/rank pass **0.067 s** (phone log showed a ~14 s compiled reload).
- **Tag-filter fingerprint fix:** `_site_load_config()` previously omitted
  `include_tags` and `exclude_tags`, so settings changes triggered `refresh_sites()`
  but `load_sites()` returned early without applying them. Both are now in the config
  fingerprint and passed to the worker; tag changes re-rank the reused DB.
- **Log aggregation:** JSON parsing is wrapped in a targeted `logging.Filter` on
  `maigret.sites` that suppresses only shared-engine override warnings (`Site …
  overrides engine … field …` / `Engine … overrides … for site …`), counts them, and
  logs one INFO summary. A fresh desktop parse produced **443** such warnings on the
  bundled DB (MediaWikiJson 418, Mastodon 22, three others); all unrelated warnings and
  errors pass through. `run_db_health` now passes `_CountingLogger("sherlock.db_health")`
  to `self_check` (per-site INFO/dict lines go to DEBUG; `_CountingLogger.log` does the
  same for sub-WARNING levels) and logs one aggregated issue-count INFO line beside the
  existing final summary; the returned details and health dialog are unchanged.
- **Update-check coalescing:** `AppController` tracks foreground transitions and an
  in-flight guard. SHOW+RESUME on one foreground return schedules one check; a real
  background→foreground return and an offline→online reconnect still schedule checks;
  no time-based throttle was added. The dialog's manual Check for Updates button still
  calls `UpdateService` directly.
- **Not changed:** report exports, Maigret scan engine, scan settings, ad placements.
  Version remains **2.6.1 / build 19**; `version.json` stays at 2.6.0/build 18 until
  Play approval.
