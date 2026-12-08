"""Console feedback capture and summaries (issue #319).

The console feedback screen can submit, list and summarize reviewer feedback
through the public API instead of local-only state. Records are bounded,
tenant/owner scoped (matching #223/#279), redacted on write and read, and
persisted through the typed repositories (#297) when available. No raw query or
document snapshots are stored: callers may attach an optional request id only.

Design rules:

* categories are config-driven and case-insensitive;
* comments and screens are bounded and redacted before storage;
* list reads never widen beyond the caller's tenant + owner scope;
* summaries aggregate only the caller's own records.
"""

from __future__ import annotations

import re
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Callable, Dict, Iterable, List, Optional, Tuple

DEFAULT_CATEGORIES: Tuple[str, ...] = (
    "general",
    "bug",
    "feature",
    "content",
    "safety",
    "other",
)

MAX_RATING = 5
DEFAULT_MAX_COMMENT_CHARS = 2_000
DEFAULT_MAX_SCREEN_CHARS = 120
DEFAULT_MAX_REQUEST_ID_CHARS = 200
DEFAULT_MAX_ITEMS = 1_000
DEFAULT_PAGE_SIZE = 25
DEFAULT_PAGE_SIZE_MAX = 100

_SECRET_VALUE_RE = re.compile(
    r"(sk-[A-Za-z0-9_-]{4,}|Bearer\s+[A-Za-z0-9._~+/=-]{8,}"
    r"|\$\{[A-Za-z_][A-Za-z0-9_]*\}|env:[A-Za-z_][A-Za-z0-9_]*)"
)
_CONTROL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f]")
_ID_RE = re.compile(r"[^A-Za-z0-9._:@/+=-]+")

PUBLIC_FIELDS: Tuple[str, ...] = (
    "id",
    "category",
    "rating",
    "screen",
    "comment",
    "request_id",
    "tenant",
    "owner",
    "created_at",
)


class FeedbackError(ValueError):
    """A rejected feedback request with a response-envelope tag."""

    def __init__(
        self,
        message: str,
        *,
        tag: str = "feedback_invalid",
        status: int = 400,
    ) -> None:
        super().__init__(message)
        self.tag = str(tag)
        self.status = int(status)


@dataclass
class FeedbackSettings:
    enabled: bool = True
    categories: Tuple[str, ...] = DEFAULT_CATEGORIES
    max_comment_chars: int = DEFAULT_MAX_COMMENT_CHARS
    max_screen_chars: int = DEFAULT_MAX_SCREEN_CHARS
    max_request_id_chars: int = DEFAULT_MAX_REQUEST_ID_CHARS
    max_items: int = DEFAULT_MAX_ITEMS
    default_page_size: int = DEFAULT_PAGE_SIZE
    page_size_max: int = DEFAULT_PAGE_SIZE_MAX

    @classmethod
    def from_config(cls, config: Optional[Dict[str, Any]]) -> "FeedbackSettings":
        block = config if isinstance(config, dict) else {}
        categories = block.get("categories")
        if isinstance(categories, str):
            categories = [part.strip() for part in categories.split(",")]
        if isinstance(categories, (list, tuple)):
            cleaned = tuple(
                str(item).strip().lower() for item in categories if str(item).strip()
            )
        else:
            cleaned = DEFAULT_CATEGORIES
        categories_tuple = cleaned or DEFAULT_CATEGORIES
        try:
            page_size_max = int(block.get("page_size_max", DEFAULT_PAGE_SIZE_MAX))
        except (TypeError, ValueError):
            page_size_max = DEFAULT_PAGE_SIZE_MAX
        try:
            default_page_size = int(
                block.get("default_page_size", DEFAULT_PAGE_SIZE)
            )
        except (TypeError, ValueError):
            default_page_size = DEFAULT_PAGE_SIZE
        page_size_max = max(1, page_size_max)
        default_page_size = max(1, min(default_page_size, page_size_max))
        return cls(
            enabled=bool(block.get("enabled", True)),
            categories=categories_tuple,
            max_comment_chars=max(
                1, int(block.get("max_comment_chars", DEFAULT_MAX_COMMENT_CHARS))
            ),
            max_screen_chars=max(
                1, int(block.get("max_screen_chars", DEFAULT_MAX_SCREEN_CHARS))
            ),
            max_request_id_chars=max(
                1,
                int(
                    block.get(
                        "max_request_id_chars", DEFAULT_MAX_REQUEST_ID_CHARS
                    )
                ),
            ),
            max_items=max(1, int(block.get("max_items", DEFAULT_MAX_ITEMS))),
            default_page_size=default_page_size,
            page_size_max=page_size_max,
        )


@dataclass
class FeedbackPage:
    items: List[Dict[str, Any]] = field(default_factory=list)
    total: int = 0
    page: int = 1
    page_size: int = DEFAULT_PAGE_SIZE
    has_more: bool = False


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def public_feedback(record: Dict[str, Any]) -> Dict[str, Any]:
    nested = record.get("data")
    data: Dict[str, Any] = nested if isinstance(nested, dict) else record
    payload = {key: data.get(key) for key in PUBLIC_FIELDS if key in data}
    payload.setdefault("id", str(record.get("id") or ""))
    payload.setdefault("tenant", record.get("tenant"))
    payload.setdefault("owner", record.get("owner"))
    payload.setdefault("created_at", record.get("created_at"))
    return payload


class FeedbackService:
    def __init__(
        self,
        repository: Any = None,
        *,
        settings: Optional[FeedbackSettings] = None,
        redactor: Any = None,
        clock: Optional[Callable[[], str]] = None,
    ) -> None:
        self.repository = repository
        self.settings = settings or FeedbackSettings()
        self.redactor = redactor
        self.clock = clock or _now_iso
        self._items: Dict[str, Dict[str, Any]] = {}

    # -- helpers ---------------------------------------------------------

    def _redact(self, value: str) -> str:
        if self.redactor is not None:
            try:
                return str(self.redactor.redact_text(value))
            except Exception:
                return "[REDACTED]"
        return _SECRET_VALUE_RE.sub("[REDACTED]", value)

    def _clean_text(self, value: Any, limit: int) -> str:
        text = _CONTROL_RE.sub("", str(value or ""))
        text = self._redact(text)
        return text.strip()[:limit]

    def _clean_request_id(self, value: Any) -> str:
        if value is None:
            return ""
        cleaned = _ID_RE.sub("", str(value).strip())
        return cleaned[: self.settings.max_request_id_chars]

    def _normalize_category(self, value: Any) -> str:
        category = str(value or "").strip().lower()
        if category not in self.settings.categories:
            allowed = ", ".join(self.settings.categories)
            raise FeedbackError(
                f"Unknown feedback category '{value}'. Allowed: {allowed}."
            )
        return category

    def _normalize_rating(self, value: Any) -> Optional[int]:
        if value is None:
            return None
        if isinstance(value, bool) or not isinstance(value, int):
            raise FeedbackError("Feedback rating must be an integer from 1 to 5.")
        if value < 1 or value > MAX_RATING:
            raise FeedbackError("Feedback rating must be between 1 and 5.")
        return value

    @staticmethod
    def _scope(tenant: Optional[str], owner: Optional[str]) -> Tuple[str, str]:
        return (str(tenant or "default"), str(owner or "anonymous"))

    # -- writes ----------------------------------------------------------

    def submit(
        self,
        *,
        category: Any,
        rating: Any = None,
        screen: Any = None,
        comment: Any = None,
        request_id: Any = None,
        tenant: Optional[str] = None,
        owner: Optional[str] = None,
    ) -> Dict[str, Any]:
        if not self.settings.enabled:
            raise FeedbackError(
                "Feedback capture is disabled.", tag="feedback_disabled", status=503
            )
        tenant_id, owner_id = self._scope(tenant, owner)
        data: Dict[str, Any] = {
            "id": uuid.uuid4().hex,
            "category": self._normalize_category(category),
            "rating": self._normalize_rating(rating),
            "screen": self._clean_text(screen, self.settings.max_screen_chars),
            "comment": self._clean_text(
                comment, self.settings.max_comment_chars
            ),
            "request_id": self._clean_request_id(request_id),
            "tenant": tenant_id,
            "owner": owner_id,
            "created_at": str(self.clock()),
        }
        if self.repository is not None:
            stored = self.repository.put(
                data["id"], data, tenant=tenant_id, owner=owner_id
            )
            return public_feedback(stored)
        self._items[data["id"]] = data
        while len(self._items) > self.settings.max_items:
            oldest = next(iter(self._items))
            self._items.pop(oldest, None)
        return dict(data)

    # -- reads -----------------------------------------------------------

    def _memory_records(
        self,
        tenant: str,
        owner: str,
        *,
        category: Optional[str] = None,
        screen: Optional[str] = None,
        request_id: Optional[str] = None,
    ) -> List[Dict[str, Any]]:
        records = []
        for item in self._items.values():
            if item.get("tenant") != tenant or item.get("owner") != owner:
                continue
            if category is not None and item.get("category") != category:
                continue
            if screen is not None and item.get("screen") != screen:
                continue
            if request_id is not None and item.get("request_id") != request_id:
                continue
            records.append(dict(item))
        records.sort(
            key=lambda row: (str(row.get("created_at") or ""), str(row.get("id") or "")),
            reverse=True,
        )
        return records

    def _repository_records(
        self,
        tenant: str,
        owner: str,
        *,
        category: Optional[str] = None,
        screen: Optional[str] = None,
        request_id: Optional[str] = None,
        page: int = 1,
        page_size: Optional[int] = None,
    ) -> FeedbackPage:
        filters: Dict[str, Any] = {}
        if category is not None:
            filters["category"] = category
        if screen is not None:
            filters["screen"] = screen
        if request_id is not None:
            filters["request_id"] = request_id
        if page_size is None:
            page_size = self.settings.page_size_max
        try:
            result = self.repository.list(
                tenant=tenant,
                owner=owner,
                filters=filters or None,
                sort_by="created_at",
                order="desc",
                page=page,
                page_size=page_size,
            )
        except Exception as exc:
            raise FeedbackError(f"Invalid feedback query: {exc}") from None
        items = [public_feedback(record) for record in result.items]
        return FeedbackPage(
            items=items,
            total=int(result.total),
            page=int(result.page),
            page_size=int(result.page_size),
            has_more=bool(result.has_more),
        )

    def _page_args(self, page: Any, page_size: Any) -> Tuple[int, int]:
        try:
            page_value = int(page or 1)
            size_value = int(page_size or self.settings.default_page_size)
        except (TypeError, ValueError):
            raise FeedbackError("page and page_size must be integers.") from None
        if page_value < 1:
            raise FeedbackError("page must be >= 1.")
        if size_value < 1:
            raise FeedbackError("page_size must be >= 1.")
        if size_value > self.settings.page_size_max:
            raise FeedbackError(
                f"page_size must be <= {self.settings.page_size_max}."
            )
        return page_value, size_value

    def list(
        self,
        *,
        tenant: Optional[str] = None,
        owner: Optional[str] = None,
        category: Any = None,
        screen: Any = None,
        request_id: Any = None,
        page: Any = 1,
        page_size: Any = None,
    ) -> FeedbackPage:
        tenant_id, owner_id = self._scope(tenant, owner)
        page_value, size_value = self._page_args(page, page_size)
        normalized_category = (
            self._normalize_category(category) if category else None
        )
        screen_filter = (
            self._clean_text(screen, self.settings.max_screen_chars)
            if screen
            else None
        )
        request_filter = self._clean_request_id(request_id) if request_id else None
        if self.repository is None:
            records = self._memory_records(
                tenant_id,
                owner_id,
                category=normalized_category,
                screen=screen_filter,
                request_id=request_filter,
            )
            start = (page_value - 1) * size_value
            return FeedbackPage(
                items=records[start : start + size_value],
                total=len(records),
                page=page_value,
                page_size=size_value,
                has_more=start + size_value < len(records),
            )
        return self._repository_records(
            tenant_id,
            owner_id,
            category=normalized_category,
            screen=screen_filter,
            request_id=request_filter,
            page=page_value,
            page_size=size_value,
        )

    def _all_records(self, tenant_id: str, owner_id: str) -> List[Dict[str, Any]]:
        if self.repository is None:
            return self._memory_records(tenant_id, owner_id)
        collected: List[Dict[str, Any]] = []
        page = 1
        page_size = 500
        while len(collected) < self.settings.max_items:
            result = self._repository_records(
                tenant_id, owner_id, page=page, page_size=page_size
            )
            collected.extend(result.items)
            if not result.has_more or not result.items:
                break
            page += 1
        return collected[: self.settings.max_items]

    def summary(
        self,
        *,
        tenant: Optional[str] = None,
        owner: Optional[str] = None,
    ) -> Dict[str, Any]:
        tenant_id, owner_id = self._scope(tenant, owner)
        records = self._all_records(tenant_id, owner_id)
        by_category: Dict[str, int] = {}
        by_screen: Dict[str, int] = {}
        ratings: List[int] = []
        latest = None
        for record in records:
            category = str(record.get("category") or "unknown")
            by_category[category] = by_category.get(category, 0) + 1
            screen = str(record.get("screen") or "")
            if screen:
                by_screen[screen] = by_screen.get(screen, 0) + 1
            rating = record.get("rating")
            if isinstance(rating, int) and not isinstance(rating, bool):
                ratings.append(rating)
            created = record.get("created_at")
            if created and (latest is None or str(created) > str(latest)):
                latest = created
        average = round(sum(ratings) / len(ratings), 2) if ratings else None
        return {
            "total": len(records),
            "ratings_count": len(ratings),
            "average_rating": average,
            "by_category": by_category,
            "by_screen": by_screen,
            "latest_at": latest,
            "tenant": tenant_id,
            "owner": owner_id,
        }


def normalize_categories(values: Iterable[Any]) -> Tuple[str, ...]:
    cleaned = [str(value).strip().lower() for value in values if str(value).strip()]
    return tuple(cleaned) or DEFAULT_CATEGORIES
