"""Dynamic presentation model for arbitrary upstream OSINT data.

The engines return whatever their schemes extract: maigret result objects,
socid-extractor dicts (272 schemes and growing), UserScanner ``extra``/``media``
payloads. None of that has a fixed schema, so this module must never use a
field allowlist. Every key is classified, humanised and formatted from generic
token/value rules; unknown keys land in "Other" and are still rendered.

Pure Python on purpose: no flet import, so reports and tests can use it.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import UTC, date, datetime

__all__ = [
    "Field",
    "Preview",
    "Section",
    "build_sections",
    "humanize",
    "identity_preview",
    "iter_strings",
    "preview",
    "sections_as_rows",
]

# ── Categories ────────────────────────────────────────────────────────────
# Logical icon names are mapped to flet icons by the renderer (components/
# field_section.py). Order here is the display order.
CATEGORY_ORDER = (
    "identity",
    "about",
    "contact",
    "metrics",
    "timeline",
    "links",
    "location",
    "media",
    "other",
)

CATEGORY_TITLES = {
    "identity": "Identity",
    "about": "About",
    "contact": "Contact",
    "metrics": "Metrics",
    "timeline": "Timeline",
    "links": "Links",
    "location": "Location",
    "media": "Media",
    "other": "More Intelligence",
}

CATEGORY_ICONS = {
    "identity": "person",
    "about": "notes",
    "contact": "mail",
    "metrics": "insights",
    "timeline": "calendar",
    "links": "link",
    "location": "pin",
    "media": "image",
    "other": "data",
}

_ICON_FOR_KIND = {
    "url": "link",
    "email": "mail",
    "phone": "phone",
    "date": "calendar",
    "number": "insights",
    "bool": "check",
    "list": "list",
    "mapping": "data",
    "media": "image",
    "text": "notes",
}

# Token rules. These are vocabulary families, not field names: a new scheme
# that invents `subscriber_total` or `last_seen_at` matches without a code
# change.
_CATEGORY_TOKENS: tuple[tuple[str, frozenset[str]], ...] = (
    (
        "contact",
        frozenset(
            {
                "email", "mail", "e", "phone", "telephone", "mobile", "tel",
                "contact", "whatsapp", "signal", "recovery",
            }
        ),
    ),
    (
        "media",
        frozenset(
            {
                "image", "img", "avatar", "photo", "picture", "pic", "thumb",
                "thumbnail", "banner", "cover", "logo", "icon", "media", "gif",
                "video", "audio", "stream",
            }
        ),
    ),
    (
        "timeline",
        frozenset(
            {
                "date", "time", "datetime", "timestamp", "created", "creation",
                "createdat", "joined", "registration", "registered", "since",
                "updated", "modified", "last", "latest", "seen", "activity",
                "active", "birthday", "birth", "dob", "anniversary", "expires",
                "expiry", "valid", "until",
            }
        ),
    ),
    (
        "metrics",
        frozenset(
            {
                "count", "counts", "total", "number", "num", "followers",
                "following", "friends", "posts", "post", "visits", "points",
                "rank", "ranking", "score", "subscribers", "subscriber", "likes",
                "like", "views", "view", "comments", "topics", "replies",
                "reputation", "karma", "level", "plays", "play", "photos",
                "videos", "tracks", "stars", "star", "watchers", "forks",
                "rating", "reviews", "members", "size", "quota", "balance",
                "credits", "coins", "badges", "wins", "losses", "games",
                "questions", "answers", "articles", "stories", "reels",
            }
        ),
    ),
    (
        "location",
        frozenset(
            {
                "location", "country", "city", "region", "state", "province",
                "address", "place", "geo", "coordinates", "coords", "lat",
                "latitude", "lon", "lng", "longitude", "timezone", "locale",
                "zip", "postal", "area", "district",
            }
        ),
    ),
    (
        "links",
        frozenset(
            {
                "url", "uri", "link", "links", "website", "site", "homepage",
                "blog", "domain", "href", "web", "profile", "source", "mirror",
                "social", "rss", "feed", "endpoint", "api",
            }
        ),
    ),
    (
        "identity",
        frozenset(
            {
                "name", "fullname", "username", "user", "login", "handle",
                "nickname", "nick", "display", "displayname", "uid", "id",
                "account", "accountid", "identifier", "identity", "role",
                "title", "company", "occupation", "job", "employer", "school",
                "education", "organization", "org", "team", "author", "owner",
                "verified", "official", "active", "status", "type", "kind",
            }
        ),
    ),
    (
        "about",
        frozenset(
            {
                "bio", "description", "about", "summary", "interests", "hobby",
                "hobbies", "skills", "languages", "language", "notes", "note",
                "headline", "slogan", "motto", "tagline", "message", "error",
                "reason", "detail", "details", "info",
            }
        ),
    ),
)

# Never display secrets that upstream may embed in a site/result snapshot.
# Matched as whole tokens so `token_count` stays visible.
_SENSITIVE_TOKENS = frozenset(
    {
        "cookie", "cookies", "header", "headers", "authorization", "auth",
        "token", "password", "passwd", "secret", "session", "sessionid",
        "csrf", "apikey", "bearer", "credential", "credentials",
    }
)

_ACRONYMS = frozenset(
    {
        "id", "uid", "uuid", "url", "uri", "api", "ip", "iban", "sha", "sha1",
        "sha256", "md5", "gps", "lat", "lon", "lng", "dob", "ssn", "kyc",
        "sms", "otp", "html", "json", "xml", "csv", "pdf", "rss", "seo",
        "hq", "cd", "tv", "uk", "us", "gb", "ng",
    }
)

_CAMEL_RE = re.compile(r"(?<=[a-z0-9])(?=[A-Z])")
_TOKEN_RE = re.compile(r"[a-z0-9]+")
_URL_RE = re.compile(r"^https?://[^\s]+$", re.IGNORECASE)
_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
_PHONE_RE = re.compile(r"^\+?[\d\s()./-]{7,24}$")
_IMAGE_EXT_RE = re.compile(r"\.(png|jpe?g|gif|webp|bmp|svg|avif)(\?|$)", re.I)


@dataclass(frozen=True)
class Field:
    """One leaf of the presentation model (never dropped, only classified)."""

    key: str
    label: str
    category: str
    kind: str
    value: object
    display: str
    icon: str
    children: tuple[Field, ...] = ()
    copyable: bool = False


@dataclass(frozen=True)
class Section:
    key: str
    title: str
    icon: str
    fields: tuple[Field, ...]


def _tokens(key: str) -> list[str]:
    spaced = _CAMEL_RE.sub(" ", str(key))
    return _TOKEN_RE.findall(spaced.lower())


def humanize(key: str) -> str:
    """`follower_count` → "Follower Count"; `createdAt` → "Created At"."""
    spaced = _CAMEL_RE.sub(" ", str(key))
    words = [w for w in re.split(r"[^A-Za-z0-9]+", spaced) if w]
    if not words:
        return str(key)
    out: list[str] = []
    for i, word in enumerate(words):
        low = word.lower()
        if low in _ACRONYMS:
            out.append(low.upper())
        elif word.isupper() and len(word) > 1:
            out.append(word)
        elif i == 0:
            out.append(word[:1].upper() + word[1:].lower())
        else:
            out.append(word[:1].upper() + word[1:].lower())
    label = " ".join(out)
    # Units read better as "Followers" than "Follower Count".
    for suffix in (" Count", " Number", " Total"):
        if label.endswith(suffix):
            base = label[: -len(suffix)]
            if base and not base.endswith("S"):
                base += "s"
            return base
    return label


def _category_for(key: str, value: object) -> str:
    toks = set(_tokens(key))
    for category, vocabulary in _CATEGORY_TOKENS:
        if toks & vocabulary:
            return category
    # Value-driven fallbacks for keys no vocabulary knows.
    if isinstance(value, str):
        text = value.strip()
        if _URL_RE.match(text):
            return "links"
        if _EMAIL_RE.match(text):
            return "contact"
    return "other"


def _is_sensitive(key: str) -> bool:
    return bool(set(_tokens(key)) & _SENSITIVE_TOKENS)


def _parse_datetime(value: object) -> datetime | None:
    if isinstance(value, datetime):
        return value
    if isinstance(value, date):
        return datetime(value.year, value.month, value.day, tzinfo=UTC)
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        number = float(value)
        # Epoch seconds / milliseconds only in a plausible range.
        if 1_000_000_000 <= number <= 4_102_444_800:
            return datetime.fromtimestamp(number, tz=UTC)
        if 1_000_000_000_000 <= number <= 4_102_444_800_000:
            return datetime.fromtimestamp(number / 1000, tz=UTC)
        return None
    if isinstance(value, str):
        text = value.strip()
        if not text:
            return None
        candidate = text.replace("Z", "+00:00") if text.endswith("Z") else text
        try:
            return datetime.fromisoformat(candidate)
        except ValueError:
            pass
        for fmt in ("%Y/%m/%d", "%Y-%m-%d", "%d %b %Y", "%b %d, %Y"):
            try:
                return datetime.strptime(text, fmt).replace(tzinfo=UTC)
            except ValueError:
                continue
    return None


def _format_datetime(moment: datetime) -> str:
    has_time = moment.hour or moment.minute or moment.second
    return moment.strftime("%d %b %Y · %H:%M") if has_time else moment.strftime("%d %b %Y")


def _format_number(value: int | float) -> str:
    if isinstance(value, bool):
        return "Yes" if value else "No"
    if isinstance(value, int):
        return f"{value:,}"
    if value.is_integer():
        return f"{int(value):,}"
    return f"{value:,.2f}".rstrip("0").rstrip(".")


def _stringify(value: object) -> str:
    if isinstance(value, bool):
        return "Yes" if value else "No"
    if isinstance(value, (int, float)):
        return _format_number(value)
    if isinstance(value, (list, tuple, set)):
        return " · ".join(_stringify(item) for item in value if item is not None)
    if isinstance(value, Mapping):
        return " · ".join(
            f"{humanize(k)}: {_stringify(v)}" for k, v in value.items()
        )
    return str(value)


def _kind_for(key: str, value: object, category: str) -> str:
    if isinstance(value, bool):
        return "bool"
    if isinstance(value, Mapping):
        return "mapping"
    if isinstance(value, (list, tuple, set)):
        return "list"
    if isinstance(value, str):
        text = value.strip()
        if _URL_RE.match(text):
            return "link"
        if _EMAIL_RE.match(text):
            return "email"
        if category == "timeline" or _parse_datetime(text) is not None:
            if _parse_datetime(text) is not None and (
                category == "timeline" or re.search(r"\d{4}-\d{2}-\d{2}", text)
            ):
                return "date"
        if _PHONE_RE.match(text) and sum(c.isdigit() for c in text) >= 7:
            return "phone"
        return "text"
    if isinstance(value, (int, float)):
        if category == "timeline":
            moment = _parse_datetime(value)
            if moment is not None:
                return "date"
        return "number"
    return "text"


def _display_for(kind: str, value: object) -> str:
    if kind == "date":
        moment = _parse_datetime(value)
        if moment is not None:
            return _format_datetime(moment)
    if kind == "bool":
        return "Yes" if value else "No"
    if kind in ("number", "phone"):
        return _stringify(value)
    if kind == "list":
        return _stringify(value)
    if kind == "mapping":
        return _stringify(value)
    return _stringify(value)


def _make_field(key: str, value: object) -> Field | None:
    """One leaf. Nested maps are flattened before this runs."""
    if _is_sensitive(key):
        return None
    if value is None:
        return None
    if isinstance(value, str) and not value.strip():
        return None
    category = _category_for(key, value)
    kind = _kind_for(key, value, category)
    display = _display_for(kind, value)
    icon = _ICON_FOR_KIND.get(kind, CATEGORY_ICONS.get(category, "data"))
    return Field(
        key=str(key),
        label=humanize(key),
        category=category,
        kind=kind,
        value=value,
        display=display,
        icon=icon,
        copyable=kind in ("text", "number", "email", "phone", "link")
        and len(display) <= 200,
    )


def _flatten(
    key: str, value: object, out: list[tuple[str, object]], depth: int = 0
) -> None:
    """Flatten nested maps/lists-of-maps into dotted leaf keys.

    A leaf keeps the full path in its key, so its label carries context
    ("Extra · Recovery Email") while classification still sees the leaf
    tokens (email → Contact).
    """
    if depth > 8 or _is_sensitive(key):
        return
    if isinstance(value, Mapping):
        for child_key, child_value in value.items():
            child_path = f"{key} · {child_key}" if key else str(child_key)
            _flatten(child_path, child_value, out, depth + 1)
        return
    if isinstance(value, (list, tuple, set)) and any(
        isinstance(item, Mapping) for item in value
    ):
        for index, item in enumerate(value, start=1):
            child_path = f"{key} #{index}"
            if isinstance(item, Mapping):
                for child_key, child_value in item.items():
                    _flatten(
                        f"{child_path} · {child_key}", child_value, out, depth + 1
                    )
            else:
                _flatten(child_path, item, out, depth + 1)
        return
    out.append((key, value))


def build_sections(data: Mapping | None) -> tuple[Section, ...]:
    """Group every key of `data` into ordered, display-ready sections."""
    if not data:
        return ()
    leaves: list[tuple[str, object]] = []
    for key, value in data.items():
        _flatten(str(key), value, leaves)
    buckets: dict[str, list[Field]] = {category: [] for category in CATEGORY_ORDER}
    for key, value in leaves:
        field = _make_field(key, value)
        if field is not None:
            buckets[field.category].append(field)
    sections = []
    for category in CATEGORY_ORDER:
        fields = buckets[category]
        if fields:
            sections.append(
                Section(
                    key=category,
                    title=CATEGORY_TITLES[category],
                    icon=CATEGORY_ICONS[category],
                    fields=tuple(fields),
                )
            )
    return tuple(sections)


def iter_strings(value: object) -> Iterable[str]:
    """Every string leaf, recursively — link/handle discovery for the graph."""
    if isinstance(value, str):
        yield value
    elif isinstance(value, Mapping):
        for item in value.values():
            yield from iter_strings(item)
    elif isinstance(value, (list, tuple, set)):
        for item in value:
            yield from iter_strings(item)


def identity_preview(data: Mapping | None) -> dict[str, object]:
    """Best avatar / display name / verified flag from any schema.

    Uses token scoring, not exact keys, so new schemes work unchanged.
    """
    if not data:
        return {"avatar": None, "name": None, "verified": False}
    leaves: list[tuple[str, object]] = []
    for key, value in data.items():
        _flatten(str(key), value, leaves)
    avatar = None
    name = None
    name_score = 0
    verified = False
    for key, value in leaves:
        toks = set(_tokens(key))
        if isinstance(value, str):
            text = value.strip()
            if not text:
                continue
            if avatar is None and _URL_RE.match(text) and (
                toks & {"image", "avatar", "photo", "picture", "pic", "thumb", "media"}
                or _IMAGE_EXT_RE.search(text)
            ):
                avatar = text
            if toks & {"verified", "official"} and text.lower() in ("true", "yes", "1"):
                verified = True
        elif isinstance(value, bool) and toks & {"verified", "official"}:
            verified = verified or value
        if isinstance(value, str) and toks & {
            "name", "fullname", "displayname", "username", "handle", "nickname"
        }:
            score = 1
            if toks & {"fullname", "displayname"}:
                score = 3
            elif "name" in toks:
                score = 2
            if score > name_score:
                name, name_score = value.strip(), score
    return {"avatar": avatar, "name": name, "verified": verified}


@dataclass(frozen=True)
class Preview:
    """Condensed, model-driven card preview. The dossier still holds all."""

    avatar: str | None
    name: str | None
    verified: bool
    bio: Field | None
    metrics: tuple[Field, ...]
    contact: tuple[Field, ...]
    location: tuple[Field, ...]
    links: tuple[Field, ...]
    total: int


def preview(data: Mapping | None) -> Preview:
    sections = build_sections(data)
    by_category = {section.key: section.fields for section in sections}
    identity = identity_preview(data)
    about = by_category.get("about", ())
    bio = next((field for field in about if field.kind == "text"), None)
    return Preview(
        avatar=identity["avatar"],
        name=identity["name"],
        verified=bool(identity["verified"]),
        bio=bio,
        metrics=tuple(by_category.get("metrics", ())),
        contact=tuple(by_category.get("contact", ())),
        location=tuple(by_category.get("location", ())),
        links=tuple(by_category.get("links", ())),
        total=sum(len(fields) for fields in by_category.values()),
    )


def sections_as_rows(sections: tuple[Section, ...]) -> list[tuple[str, str, str]]:
    """(section title, label, display) flat rows for reports."""
    rows: list[tuple[str, str, str]] = []
    for section in sections:
        for item in section.fields:
            rows.append((section.title, item.label, item.display))
            rows.extend(
                (section.title, f"{item.label} · {child.label}", child.display)
                for child in item.children
            )
    return rows
