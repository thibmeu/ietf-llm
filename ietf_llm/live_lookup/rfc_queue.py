"""Live RFC Editor publication queue (`queue.rfc-editor.org/api/v1/queue/index.json`).

Backs `rfc_editor_queue` and enriches `draft_status` with live AUTH48, MISSREF,
cluster, blocking-reason, and approval counts. Routes through
`live_lookup.cache._cached_json` so tests stubbing `_fetch_json` stay offline
and cross-process caching works automatically.
"""

from __future__ import annotations

import datetime
import threading
import time
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple

from ..formats.citations import normalize_draft_name
from .cache import LiveUnavailable, _cached_json

RFC_QUEUE_URL = "https://queue.rfc-editor.org/api/v1/queue/index.json"
_QUEUE_TTL_S = 900.0


@dataclass(frozen=True)
class QueueReference:
    target: str
    rfc_number: Optional[int]
    disposition: Optional[str]
    received: bool
    blocked: bool


@dataclass(frozen=True)
class QueueItem:
    name: str
    rev: str
    rfc_number: Optional[int]
    title: str
    stream: str
    group: str
    std_level: str
    disposition: str
    assignments: List[str] = field(default_factory=list)
    blocking_reasons: List[str] = field(default_factory=list)
    clusters: List[int] = field(default_factory=list)
    enqueued_at: Optional[str] = None
    final_review_started_at: Optional[str] = None
    final_approvals: Optional[Tuple[int, int]] = None  # (approved, total)
    pending_activities: List[str] = field(default_factory=list)
    references: List[QueueReference] = field(default_factory=list)


@dataclass
class QueueSnapshot:
    fetched_at: datetime.datetime
    monotonic: float
    timestamp_iso: Optional[str]
    items: List[QueueItem]
    by_draft: Dict[str, QueueItem]


_lock = threading.Lock()
_cached: Optional[QueueSnapshot] = None


def _parse_queue(data: Dict[str, Any], fetched_at: datetime.datetime) -> QueueSnapshot:
    raw_items = data.get("items")
    items: List[QueueItem] = []
    if isinstance(raw_items, list):
        for r in raw_items:
            if not isinstance(r, dict):
                continue
            name = str(r.get("name") or "").strip()
            if not name:
                continue
            roles_raw = r.get("assignmentsByRoles")
            assignments: List[str] = []
            blocking: List[str] = []
            if isinstance(roles_raw, list):
                for a in roles_raw:
                    if not isinstance(a, dict):
                        continue
                    role = str(a.get("role") or a.get("roleName") or "").strip()
                    if role:
                        assignments.append(role)
                    reasons = a.get("blockingReasons")
                    if isinstance(reasons, list):
                        for b in reasons:
                            reason = b.get("reason") if isinstance(b, dict) else None
                            rname = (
                                str(reason.get("name") or "").strip()
                                if isinstance(reason, dict)
                                else ""
                            )
                            if rname:
                                blocking.append(rname)
            approvals_raw = r.get("finalApprovalCounts")
            approvals: Optional[Tuple[int, int]] = None
            if isinstance(approvals_raw, dict) and isinstance(
                approvals_raw.get("total"), int
            ):
                approved = approvals_raw.get("approved")
                approvals = (
                    approved if isinstance(approved, int) else 0,
                    approvals_raw["total"],
                )
            pending_raw = r.get("pendingActivities")
            pending: List[str] = []
            if isinstance(pending_raw, list):
                for p in pending_raw:
                    if isinstance(p, dict):
                        slug = str(p.get("slug") or p.get("name") or "").strip()
                        if slug:
                            pending.append(slug)
            refs_raw = r.get("references")
            refs: List[QueueReference] = []
            if isinstance(refs_raw, list):
                for ref in refs_raw:
                    if not isinstance(ref, dict):
                        continue
                    rfc_num = ref.get("targetRfcNumber")
                    refs.append(
                        QueueReference(
                            target=str(ref.get("targetDraftName") or ""),
                            rfc_number=rfc_num if isinstance(rfc_num, int) else None,
                            disposition=(
                                str(ref["targetDisposition"])
                                if isinstance(ref.get("targetDisposition"), str)
                                else None
                            ),
                            received=bool(ref.get("targetIsReceived")),
                            blocked=bool(ref.get("targetIsBlocked")),
                        )
                    )
            clusters_raw = r.get("clusters")
            clusters = (
                [c for c in clusters_raw if isinstance(c, int)]
                if isinstance(clusters_raw, list)
                else []
            )
            rfc_num = r.get("rfcNumber")
            items.append(
                QueueItem(
                    name=name,
                    rev=str(r.get("rev") or ""),
                    rfc_number=rfc_num if isinstance(rfc_num, int) else None,
                    title=str(r.get("title") or ""),
                    stream=str(r.get("stream") or ""),
                    group=str(r.get("group") or ""),
                    std_level=str(r.get("stdLevel") or ""),
                    disposition=str(r.get("disposition") or ""),
                    assignments=assignments,
                    blocking_reasons=blocking,
                    clusters=clusters,
                    enqueued_at=(
                        str(r["enqueuedAtIso"])
                        if isinstance(r.get("enqueuedAtIso"), str)
                        else None
                    ),
                    final_review_started_at=(
                        str(r["finalReviewStartedAtIso"])
                        if isinstance(r.get("finalReviewStartedAtIso"), str)
                        else None
                    ),
                    final_approvals=approvals,
                    pending_activities=pending,
                    references=refs,
                )
            )
    ts = data.get("timestampIso")
    return QueueSnapshot(
        fetched_at=fetched_at,
        monotonic=time.monotonic(),
        timestamp_iso=str(ts) if isinstance(ts, str) else None,
        items=items,
        by_draft={item.name: item for item in items},
    )


def fetch_rfc_queue() -> QueueSnapshot:
    """Return the parsed RFC Editor publication queue (15-min TTL), or raise
    `LiveUnavailable` if unreachable."""
    global _cached  # noqa: PLW0603
    now_mono = time.monotonic()
    with _lock:
        if _cached is not None and (now_mono - _cached.monotonic) < _QUEUE_TTL_S:
            return _cached
        stale = _cached
    body, fetched_at, answered = _cached_json(RFC_QUEUE_URL)
    if not answered or body is None or "items" not in body:
        if stale is not None:
            return stale
        raise LiveUnavailable(fetched_at)
    snap = _parse_queue(body, fetched_at)
    with _lock:
        _cached = snap
    return snap


def fetch_queue_entry(draft: str) -> Optional[QueueItem]:
    """Best-effort lookup of one draft in the RFC Editor queue, or None if not
    enqueued or if the queue API is unreachable."""
    canonical = normalize_draft_name(draft)
    try:
        snap = fetch_rfc_queue()
    except LiveUnavailable:
        return None
    return snap.by_draft.get(canonical)


def _reset_queue_cache() -> None:
    global _cached  # noqa: PLW0603
    with _lock:
        _cached = None
