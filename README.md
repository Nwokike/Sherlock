<p align="center">
  <img src="src/assets/icon.png" alt="Sherlock" width="320" />
</p>

<p align="center">
  Three-mode OSINT — hunt usernames across a live 32,000+ network database, emails across every installed UserScanner validator, and phone numbers through offline numbering metadata plus phonsint's silent checks
</p>

<p align="center">
  <a href="https://play.google.com/store/apps/details?id=ng.kiri.sherlock"><img src="https://img.shields.io/badge/Google_Play-Android-3DDC84?style=for-the-badge&logo=google-play&logoColor=white" alt="Google Play Store" /></a>
  <a href="https://github.com/Nwokike/Sherlock/releases/latest"><img src="https://img.shields.io/badge/Download-APK-orange?style=for-the-badge&logo=android&logoColor=white" alt="Download APK" /></a>
  <a href="https://github.com/Nwokike/Sherlock/releases/latest"><img src="https://img.shields.io/badge/Download_Windows-0078D6?style=for-the-badge&logo=windows&logoColor=white" alt="Windows" /></a>
  <a href="https://github.com/Nwokike/Sherlock/releases/latest"><img src="https://img.shields.io/badge/Download_Linux-FCC624?style=for-the-badge&logo=linux&logoColor=black" alt="Linux" /></a>
  <img src="https://img.shields.io/badge/Built%20with-Flet%201.2.3-00B0FF?style=for-the-badge&logo=flutter&logoColor=white" alt="Flet" />
  <img src="https://img.shields.io/badge/Python-3.14-3776AB?style=for-the-badge&logo=python&logoColor=white" alt="Python" />
</p>

---

## Download

| Platform | Download | Notes |
| :---: | :---: | :--- |
| 🤖 **Android** | [![Play Store](https://img.shields.io/badge/Google_Play-414141?style=flat-square&logo=google-play&logoColor=white)](https://play.google.com/store/apps/details?id=ng.kiri.sherlock) | Recommended for Android mobile users |
| 🪟 **Windows** | [![Windows Release](https://img.shields.io/badge/Download_Windows_Release-0078D6?style=flat-square&logo=windows&logoColor=white)](https://github.com/Nwokike/Sherlock/releases/latest/download/Sherlock_Setup.exe) | Automated standalone setup installer with desktop shortcut integration |
| 🐧 **Linux (Debian/Ubuntu)** | [![Linux DEB](https://img.shields.io/badge/Download_Linux_DEB-FCC624?style=flat-square&logo=linux&logoColor=black)](https://github.com/Nwokike/Sherlock/releases/latest/download/Sherlock_amd64.deb) | Desktop package tailored for Ubuntu, Debian, Linux Mint & Pop!_OS |
| 🎩 **Linux (Fedora/RHEL)** | [![Linux RPM](https://img.shields.io/badge/Download_Linux_RPM-E91E63?style=flat-square&logo=redhat&logoColor=white)](https://github.com/Nwokike/Sherlock/releases/latest/download/Sherlock_x86_64.rpm) | Desktop package tailored for Fedora, openSUSE, RHEL & CentOS |
| 📦 **Linux (Universal Portable)** | [![Linux TAR.GZ](https://img.shields.io/badge/Download_Linux_TAR.GZ-9C27B0?style=flat-square&logo=linux&logoColor=white)](https://github.com/Nwokike/Sherlock/releases/latest/download/Sherlock_linux_x86_64.tar.gz) | Universal standalone portable archive for Arch, Alpine, Steam Deck & all distros |

> **Windows signing note:** Flet does not sign Windows builds or create MSI/MSIX installers. Sherlock's Windows setup is an unsigned Inno Setup installer (Flet's recommended packaging flow), so SmartScreen may show **Windows protected your PC** → **More info** → **Run anyway**. Removing that prompt requires a CA-issued code-signing certificate and signing with `signtool`.

### Android Architecture Build Splits

| Variant | Download | Notes |
| :--- | :---: | :--- |
| 📱 **ARM64** (most phones) | [**sherlock-arm64-v8a.apk**](https://github.com/Nwokike/Sherlock/releases/latest/download/sherlock-arm64-v8a.apk) | Modern 64-bit Android devices |
| 💻 **x86_64** (emulators) | [**sherlock-x86_64.apk**](https://github.com/Nwokike/Sherlock/releases/latest/download/sherlock-x86_64.apk) | Chromebooks & Android emulators |

---

## Core Capabilities

| Capability | Description |
| :--- | :--- |
| **32,000+ Username Networks (live)** | Username OSINT via the Maigret 0.6.8 engine — GitHub, Instagram, Discord, Telegram, SoundCloud, and thousands more across international, regional, and specialized networks. Claimed profiles show Maigret's confidence label (high / medium / low) alongside the result. The app shows the exact live database count, which grows when you update the database. Recursive search collects discovered IDs into a review sheet so you choose what to scan next instead of rescanning the whole database automatically. |
| **Email Platforms (UserScanner)** | Email OSINT via `user-scanner` — every installed validator (220 at this release), with masked recovery email + phone hints and honest Unavailable/Rate-Limited separation. Loud checks are opt-in and counted live. |
| **Phone Intelligence (Beta)** | Offline `phonenumbers` metadata (E.164, region, carrier allocation, timezone, line type) plus every installed `phonsint` validator — social, auth, shopping, and CRM registration checks with masked recovery email, display name, avatar, and regional datacenter hints. |
| **TLS Profile Email Checks** | curl-cffi profiles (Chrome 150 desktop / Chrome 131 Android / Chrome 120) for UserScanner's impersonation-backed validators; the rest use plain HTTP. |
| **Profile Enrichment** | `socid-extractor` (272 schemes) — avatar, bio, followers, location, company, verified, personal links. Basic (fast) / Full (API mutations) modes. |
| **Intelligence Dossiers** | Gold PDF Dossier, XMind Mind Map (.xmind), Identity Network Analysis, JSON, CSV, and TXT exports — all generated on-device. |
| **AI Analysis Export** | Optional narrative investigation summary produced through the built-in LM Router and saved as Markdown — no API key and no cloud account. The report is sent to the model you select. |
| **6-Layer On-Device Cache** | Compiled database pickle (2.88× faster cold start), avatar images, report fingerprints, geo lookups, inverted tag indices, and TTL DNS cache. |
| **Fast Offline Scans** | Local-first database — scan instantly without an initial download. |
| **Selective Target Scope** | Scan depth (All live / Top 5,000 / Top 2,500 / Top 1,000 / Top 500), custom manifest support, and per-category network browsing. |
| **History + Typeahead** | Local search history with `Dismissible` swipe-to-delete and `SearchBar` typeahead suggestions. |

---

## Screenshots

<table>
  <tr>
    <td width="50%"><img src="screenshots/home_username_search.png" width="100%" alt="Home - Username Search" /></td>
    <td width="50%"><img src="screenshots/home_email_search.png" width="100%" alt="Home - Email Search" /></td>
  </tr>
  <tr>
    <td align="center"><em>Username search across 32,000+ social networks with quick scan options.</em></td>
    <td align="center"><em>Email lookup across every installed UserScanner validator with optional loud checks.</em></td>
  </tr>
</table>

<table>
  <tr>
    <td width="50%"><img src="screenshots/results_export.png" width="100%" alt="Scan Results and Export" /></td>
    <td width="50%"><img src="screenshots/profile_dossier.png" width="100%" alt="Social Profile Dossier" /></td>
  </tr>
  <tr>
    <td align="center"><em>Live results stream with PDF, XMind, CSV, JSON, and TXT export.</em></td>
    <td align="center"><em>Enriched profile dossier with bio, follower count, and links.</em></td>
  </tr>
</table>

<table>
  <tr>
    <td width="50%"><img src="screenshots/email_dossier.png" width="100%" alt="Email Intelligence Dossier" /></td>
    <td width="50%"><img src="screenshots/search_history.png" width="100%" alt="Search History" /></td>
  </tr>
  <tr>
    <td align="center"><em>Email dossier with account status and leaked recovery hints.</em></td>
    <td align="center"><em>Search history with past results and quick re-run.</em></td>
  </tr>
</table>

<table>
  <tr>
    <td width="50%"><img src="screenshots/settings_preferences.png" width="100%" alt="Settings and Preferences" /></td>
    <td width="50%"><img src="screenshots/activity_terminal.png" width="100%" alt="Live Activity Terminal" /></td>
  </tr>
  <tr>
    <td align="center"><em>Settings for theme, scan options, and request timeouts.</em></td>
    <td align="center"><em>Live activity terminal showing real-time network logs.</em></td>
  </tr>
</table>

---

## Features

- **Gold-Branded Design System** — Solarized Light (Pure White) and Monokai themes aligned to the bronze-gold detective logo. `ScrollbarTheme` / `ChipTheme` / `TabBarTheme` / `CardTheme` / `PageTransitionsTheme` unified in `AppTheme`.
- **Three-Mode OSINT (Phone Beta)** — Username (Maigret 0.6.8, live 32,000+ networks), Email (UserScanner), and Phone (phonenumbers + every installed phonsint validator) with a material `SegmentedButton` pill and type-ahead `SearchBar`. Phone and email scopes use the same tappable multi-select pickers; Android Back navigates within the app instead of closing it.
- **Profile Enrichment** — `socid-extractor` post-scan enrichment: avatar guard (`https` only), bio, followers, location, company, verified badge, personal link — Basic/Full modes via `mutate_url` API schemes.
- **Live Text-Search Filters** — Instantly filter thousands of results as the scanner runs. `ListView(build_controls_on_demand=True)` virtualization + `SelectionArea` long-press. Results sort A–Z by platform.
- **Tap-to-Open + Share + Haptic** — Tap result → browser; copy/share via `Clipboard` + `Share`; `HapticFeedback` on search/copy/share.
- **Network & Proxy** — Maigret proxy support via Settings → Network & Proxy (`socks5://` / `http://`), plus an optional proxy pool that rotates one proxy per email scan.
- **Email Options + Pivots** — Concurrency 4–30, Found-Only, TLS profile, retry of blocked checks, opt-in loud validators, category/module pickers, and PDF profile photos. Pivot review is on by default: finished results expose handles and addresses as one-tap username/email pivots.
- **Breach Intelligence** — Consent-gated Hudson Rock checks for username and email results; the target is only sent after you press Query.
- **Recursive Results Stay Whole** — Discovered IDs are collected after the primary scan and presented in a review sheet; choose any target to run as its own normal scan, with no hidden full-database rescans or automatic duplicate rows.
- **Concurrent Username + Email** — The two engines are independent, so a username scan and an email scan can run together; a second scan of the same type is blocked instead of silently cancelling the live one.
- **Native Android Back** — Flet 1.2.3 `View.can_pop`/`on_confirm_pop`: Back closes an open dialog first, then leaves Results/Sites, then returns Settings/History to the Home tab. It exits only at the Home root instead of closing from every screen.
- **Full-Database Background Scans (32,000+ live sites)** — A full sweep can take 15–30+ minutes depending on network and timeouts, so `flet-notifications` keeps it running in the background with a `dataSync` foreground service, live progress, and Cancel. Completion/failure alerts open the same Results; the screen wake lock releases when the app leaves the screen, while a partial CPU wake lock keeps the scan running. A recreated activity reattaches to the live job and the same Results surface.
- **Native Ads** — Banner ads are replaced with theme-matched Flet `NativeAd` Medium/Small cards with no glass frames. Scrollable sections alternate Medium/Small (Settings has 8 alternating slots, Home has Medium then Small); pinned bottom slots on Results, Sites, and History use Small. Interstitial ads run on Flet Ads 1.2's `AdPreloader`. The Live Activity Terminal stays ad-free.
- **AI Analysis Preview** — The export opens a live dialog: spinner while the router works, then a scrollable Markdown report with Save and Copy. AI runs as a process-global job, so the report reopens after an activity recreation.
- **Chunked Result Lists** — Results and the network picker render 150 rows first and load more on scroll, so a 10k Not Found list never freezes the screen.
- **History** — `Dismissible` swipe-to-delete rows, `Banner` offline strip, `SearchBar` history typeahead, type-ahead `Chip` filters.
- **Interstitial Ads** — Shown on every search through Flet Ads 1.2's `AdPreloader` (the SDK keeps ads buffered and retries on its own); UMP consent form appears automatically in regions that require it.
- **Custom Database Manifest** — Point the scanner at your own site-database JSON (via Settings) for specialized investigations.
- **Markdown Release Notes** — `UpdateDialog` renders rich `Markdown(GITHUB_WEB)` changelogs with tappable links.
- **Export BottomSheet** — Material 3 `BottomSheet` (drag handle, scrollable `ListTile` per format) replaces `AlertDialog`.
- **Debounced Storage Writes** — Prevents disk I/O bottlenecks and race conditions when modifying search parameters.
- **Ruff Compliance** — Clean, formatted, and strictly linted Python codebase.

---

## Architecture

| Layer | Technology | Purpose |
| :--- | :--- | :--- |
| **Frontend** | Flet 1.2.3 (Flutter 3.50.4) on Python 3.14 | Cross-platform UI — `SegmentedButton`, `Chip`, `Banner`, `BottomSheet`, `Dismissible`, `Markdown` + services (`HapticFeedback`, `Share`, `Connectivity`) |
| **Scan Core** | `maigret 0.6.8` (live 32,000+ sites) + `user-scanner 1.5.2.7` (every installed email validator) + `phonenumbers 9.0.44` / `phonsint 0.1.0` | Username, Email, and Phone OSINT on isolated worker threads with private event loops |
| **Email TLS** | `curl-cffi 0.16.3` (Chrome 150 / Android 131 / 120 profiles) | TLS profile for UserScanner's impersonation-backed checks |
| **Enrichment** | `socid-extractor 0.1.2` (272 schemes) | Post-scan avatar/bio/metrics via `batch_enrich` (Basic/Full `use_mutations`) |
| **Reports** | `reportlab` + `xmind` + `networkx` | Gold PDF dossiers, XMind mind maps, identity network analytics |
| **Ads** | `flet-ads 1.2.3` | `NativeAd` Medium/Small + `AdPreloader` interstitials (every search, SDK buffer) + UMP `ConsentManager` |
| **Background Jobs** | `flet-notifications 1.2.3` + `ft.Wakelock` | `dataSync` foreground service, LOW silent progress channel, Cancel action, completion/failure alerts, screen wake lock |
| **Cache** | 6-layer pickle/JSON/png tiers under `.flet/storage` | Compiled DB (2.88× cold start), avatars, report fingerprints, geo, tag indices, DNS |
| **Local Database** | `.flet/storage/data` (`storage.json`) | Debounced atomic `JSON` store — settings, theme, selection scope, site-name cache, history |

### Visual Flow

```mermaid
graph TB
    subgraph SHERLOCK_CLIENT ["📱 SHERLOCK CLIENT (Local-First Dual OSINT App)"]
        UI["🎨 Flet 1.2.3 Reactive UI (Home | History | Settings | Social Networks)"]
        Engine["⚙️ Maigret + UserScanner Engines (isolated worker threads)"]
        Enrich["✨ socid-extractor Enrichment (Basic/Full)"]
        Cache["⚡ 6-Layer On-Device Cache"]
        Storage["💾 .flet Storage (atomic JSON)"]
        UI --> Engine
        Engine --> Enrich
        Engine --> Cache
        UI --> Storage
    end

    subgraph GLOBAL_RESOURCES ["🌐 EDGE DATABASE & PROVIDERS"]
        Targets["🎯 32,000+ Social (live) + every installed email validator (HTTPS)"]
    end

    Engine ==>|HTTPS GET/POST| Targets
    Enrich -.->|Profile fetch| Targets
```

---

## Scan Performance Guide

To optimize execution speed, tune the sliders in Settings:

| Scan Profile | Targets | Estimated Time | Best Suited For |
| :--- | :---: | :---: | :--- |
| **Top 500** | 500 ranked networks | **~30 Seconds** | Quick broad sweep of the biggest platforms |
| **Top 1,000** | 1,000 ranked networks | **~1–2 Minutes** | Balanced coverage and speed |
| **Email (UserScanner)** | Every silent validator (169 of 220 installed at release; opt-in loud checks add the other 51) | **10–30 s** | Use concurrency Slider 4–30; higher = faster but more rate-limits |
| **Phone (phonsint)** | Every installed phone validator | **10–30 s** | Silent checks; tune timeout/concurrency and scope to categories or modules |
| **Full Sweep** | 32,000+ live networks | **15–30+ Minutes** | Deep exhaustive OSINT reports and full footprint audits; keep the background scan running |

---

## Privacy & Security

Sherlock is designed with a strict **Privacy-First** philosophy:

1. **Local Connections**: All network scans are sent directly from your own device IP address. No middleman, proxy, or server tracking — or via your configured `socks5://` / `http://` proxy if set.
2. **Zero Logging**: We do not log, track, or share your search history, checked usernames, or discovered profiles.
3. **Sandbox Directories**: `.flet/storage/data|cache|temp` via `FLET_APP_STORAGE_*` — the process CWD is `storage/data` during `flet run`, matching packaged app behavior (see `.flet/README.md`).
4. **Data Sovereignty**: Generated reports (PDF, .xmind, CSV, JSON, TXT, Markdown, HTML) are saved wherever you choose via the system file picker — nothing leaves your device.

---

## Development

```
uv sync                                  # install venv (dev group included)
uv run pytest -m "not live"              # test suite (live-network tests opt-in via -m live)
uv run ruff check . --statistics         # lint (12 rule families)
uv run flet run -v                       # run desktop app (-vv = debug logs)
FLET_LOG_LEVEL=debug uv run flet run     # same without flags
uv run flet clean                        # delete build/ (Flutter shell + staged python)
uv run flet doctor                       # flet/python/env versions
uv run flet build apk --python-version 3.14 --split-per-abi -v   # Android (matches CI)
```

Notes for contributors:
- Warnings policy: warnings raised by *our* modules are hard errors in pytest;
  third-party warnings print every run. **Nothing is ever ignored**
  (`filterwarnings` in pyproject.toml).
- CI gates every build: version-consistency, ruff, offline tests, AdMob ID guard,
  artifact size report, and APK prune verification (`.github/workflows/build-all.yml`).
- Android builds require **JDK 21** (Flet 1.2 / AGP 9.3); Windows packaging follows
  Flet's recommended Inno Setup flow and remains unsigned.
- `version.json` (in-app update notes) may be held back from the repo until the
  Play Store upload ships — CI prints a NOTICE for that state and only fails on
  drift that would break users.
- Dependency deep-study + utilization backlog: `docs/dependency-study.md`.

---

## Legal Disclaimer

Sherlock is an OSINT information-gathering tool designed to audit public footprints. It only checks publicly accessible page structures. Users are solely responsible for ensuring compliance with target platforms' Terms of Service and local privacy regulations (e.g. GDPR, CCPA). The authors take no responsibility for misuse of this tool.
