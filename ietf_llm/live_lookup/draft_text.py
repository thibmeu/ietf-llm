"""One Internet-Draft revision's text, live from the IETF archive.

For `diff_draft`, which needs a revision a corpus may not cache: a WG gather
keeps only each draft's current revision. Archived revisions never change, so
a fetched text is kept in process with no TTL, bounded by count. Nothing is
written to disk.
"""

from __future__ import annotations

import threading
import time
from collections import OrderedDict
from typing import Dict, Optional, Tuple

import requests

from ..net.transport import governed_get
from .cache import LiveUnavailable, _now_utc

ARCHIVE_BASE = "https://www.ietf.org/archive/id"
RFC_EDITOR_BASE = "https://www.rfc-editor.org/rfc"
IETFMINUTES_BASE = "https://ietfminutes.org/minutes"

#: TTL for unofficial auto-minutes from ietfminutes.org (15 minutes).
_AUTO_MINUTES_TTL_S = 900.0
_auto_minutes_cache: Dict[str, Tuple[float, Optional[str]]] = {}

#: A revision is ~50-200 KB of text, and a session diffing a handful of drafts
#: rarely needs more than a few pairs at once.
_MAX_TEXTS = 16

#: `(connect, read)` seconds. No retry: a caller is waiting.
_TIMEOUT: Tuple[float, float] = (5.0, 20.0)

_texts: "OrderedDict[str, str]" = OrderedDict()
_lock = threading.Lock()


def archive_url(name: str, rev: str) -> str:
    return f"{ARCHIVE_BASE}/{name}-{rev}.txt"


def _fetch_text(url: str) -> Optional[str]:
    """The body at `url`, None for a 404; raises on any other failure."""
    response = governed_get(url, retrying=False, timeout=_TIMEOUT)
    if response.status_code == 404:
        return None
    response.raise_for_status()
    # Decoded as gather decodes it (`_download_one`), so a revision fetched
    # here and one read from a corpus compare equal. Some archived drafts are
    # double-encoded UTF-8; that is their text, and is diffed as it stands.
    return response.text


def fetch_draft_text(name: str, rev: str) -> Optional[str]:
    """The text of revision `rev` (two digits) of draft `name`, or None when
    the archive has no such revision. Raises `LiveUnavailable` when the
    archive could not be asked."""
    url = archive_url(name, rev)
    with _lock:
        if url in _texts:
            _texts.move_to_end(url)
            return _texts[url]
    try:
        text = _fetch_text(url)
    except requests.RequestException as err:
        raise LiveUnavailable(_now_utc()) from err
    if text is None:
        return None
    if not text.strip():
        # A 200 with no body is a glitch, not an answer about the revision.
        raise LiveUnavailable(_now_utc())
    with _lock:
        _texts[url] = text
        _texts.move_to_end(url)
        while len(_texts) > _MAX_TEXTS:
            _texts.popitem(last=False)
    return text


def rfc_text_url(number: str) -> str:
    return f"{RFC_EDITOR_BASE}/rfc{number}.txt"


def fetch_rfc_text(number: str) -> Optional[str]:
    """Live plain-text RFC from rfc-editor.org, cached in process (immutable).
    Returns None on 404; raises `LiveUnavailable` on transport failure."""
    url = rfc_text_url(number)
    with _lock:
        if url in _texts:
            _texts.move_to_end(url)
            return _texts[url]
    try:
        text = _fetch_text(url)
    except requests.RequestException as err:
        raise LiveUnavailable(_now_utc()) from err
    if text is None:
        return None
    if not text.strip():
        raise LiveUnavailable(_now_utc())
    with _lock:
        _texts[url] = text
        _texts.move_to_end(url)
        while len(_texts) > _MAX_TEXTS:
            _texts.popitem(last=False)
    return text


def ietfminutes_urls(meeting_num: str, group: str) -> Tuple[str, str]:
    """`(markdown_url, html_url)` for ietfminutes.org unofficial auto-minutes."""
    base = f"{IETFMINUTES_BASE}/ietf{meeting_num}/{group}"
    return (f"{base}.txt", f"{base}.html")


def fetch_ietfminutes(meeting_num: str, group: str) -> Optional[str]:
    """Best-effort fetch of unofficial AI-generated minutes from
    `ietfminutes.org` (cached 15 min). Returns None on 404 or transport failure."""
    md_url, _ = ietfminutes_urls(meeting_num, group)
    now = time.monotonic()
    with _lock:
        cached = _auto_minutes_cache.get(md_url)
        if cached is not None and (now - cached[0]) < _AUTO_MINUTES_TTL_S:
            return cached[1]
    try:
        text = _fetch_text(md_url)
    except requests.RequestException:
        return None
    if text is not None and not text.strip():
        text = None
    with _lock:
        if len(_auto_minutes_cache) > 64:
            _auto_minutes_cache.clear()
        _auto_minutes_cache[md_url] = (time.monotonic(), text)
    return text


def _reset_texts() -> None:
    """Drop the in-process texts. For tests."""
    with _lock:
        _texts.clear()
        _auto_minutes_cache.clear()
