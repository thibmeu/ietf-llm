"""Short-TTL, version-fingerprinted in-process read cache for offline MCP tools.

Mirrors `ietf-mcp-worker`'s edge tool cache for local and single-host HTTP
deployments: repeated identical read queries against an unchanged corpus or
singleton snapshot answer in <1 ms instead of re-scanning embeddings, files,
or digests.

Safety guarantees:
- **Never serves across a publish or re-gather:** every key carries the corpus's
  immutable cloud version id or local `(last-gathered, embeddings.db)` stat
  fingerprint (or the singleton file stat for `rfcs` / `_groups` / `_rfc`).
- **Never caches a corpus without a `last-gathered` sentinel** on the local
  backend, so ad-hoc caches or tests mutating files in place never see stale
  entries.
- **Never caches during an in-flight local refresh**, never caches `live=True`
  calls, and never caches errors, timeouts, or incomplete scans.
- Configured via `IETF_LLM_READ_CACHE_TTL` (seconds, default 300; `0` disables).
"""

from __future__ import annotations

import json
import os
import threading
import time
from collections import OrderedDict
from typing import Any, Callable, Dict, Optional, Tuple

from ..config.registry import env_get
from ..paths import get_cache_dir, get_index_dir, readable_corpus_name
from ..store.corpus import get_corpus_store, store_capabilities

_DEFAULT_TTL = 300.0
_MAX_ENTRIES = 256

#: Offline corpus-scoped tools whose first argument is `corpus`.
_CORPUS_TOOLS = frozenset(
    {
        "overview",
        "read_digest",
        "search_corpus",
        "grep_corpus",
        "find_related",
        "tally_positions",
        "read_topic",
        "list_files",
        "list_drafts",
        "meetings",
        "find_citations",
    }
)

#: Offline singleton-scoped tools (RFC series / chartered groups mirror).
_SINGLETON_TOOLS = frozenset(
    {
        "search_rfc_index",
        "search_rfc_text",
        "get_rfc_section",
        "get_group_info",
        "list_milestones",
        "find_efforts",
    }
)

#: Substrings that indicate a transient/error/incomplete reply that must never
#: be cached.
_UNCACHEABLE_MARKERS = (
    "INCOMPLETE SCAN",
    "timed out",
    "no search was run",
    "no results yet",
    "is being rebuilt",
    "cannot be read",
    "first gather",
    "Could not reach",
    "A refresh is running now",
)

_lock = threading.Lock()
_entries: "OrderedDict[str, Tuple[float, str]]" = OrderedDict()


def _ttl_seconds() -> float:
    raw = env_get("IETF_LLM_READ_CACHE_TTL", "").strip()
    if not raw:
        return _DEFAULT_TTL
    try:
        value = float(raw)
    except ValueError:
        return _DEFAULT_TTL
    return value if value >= 0 else _DEFAULT_TTL


def _stat_sig(path: str) -> Optional[Tuple[int, int]]:
    try:
        st = os.stat(path)
    except OSError:
        return None
    return (st.st_mtime_ns, st.st_size)


def _corpus_fingerprint(wg: str) -> Optional[Tuple[Any, ...]]:
    if not wg or not readable_corpus_name(wg):
        return None
    if wg == "rfcs":
        return _rfc_singleton_fingerprint()
    from ..gather import runner as gather_runner  # noqa: PLC0415

    if gather_runner.local_inflight(wg):
        return None
    if store_capabilities().stages_versions:
        version = get_corpus_store().resolve_current(wg)
        return ("cloud", wg, version) if version else None
    cache_root = get_cache_dir()
    sentinel = _stat_sig(os.path.join(cache_root, wg, "last-gathered"))
    if sentinel is None:
        return None
    db_sig = _stat_sig(os.path.join(get_index_dir(), wg, "embeddings.db"))
    return ("local", cache_root, wg, sentinel, db_sig)


def _rfc_singleton_fingerprint() -> Optional[Tuple[Any, ...]]:
    if store_capabilities().stages_versions:
        return None
    cache_root = get_cache_dir()
    index_root = get_index_dir()
    rfc_json = _stat_sig(os.path.join(cache_root, "_rfc", "rfcs.json"))
    rfc_db = _stat_sig(os.path.join(index_root, "rfcs", "embeddings.db"))
    if rfc_json is None and rfc_db is None:
        return None
    return ("rfcs", cache_root, index_root, rfc_json, rfc_db)


def _groups_singleton_fingerprint() -> Optional[Tuple[Any, ...]]:
    if store_capabilities().stages_versions:
        return None
    cache_root = get_cache_dir()
    index_root = get_index_dir()
    sentinel = _stat_sig(os.path.join(cache_root, "_groups", "last-gathered"))
    db_sig = _stat_sig(os.path.join(index_root, "_groups", "embeddings.db"))
    if sentinel is None and db_sig is None:
        return None
    return ("groups", cache_root, index_root, sentinel, db_sig)


def _cache_key(tool_name: str, args: Dict[str, Any]) -> Optional[str]:
    if tool_name in _CORPUS_TOOLS:
        if tool_name == "overview" and args.get("live"):
            return None
        corpus = args.get("corpus")
        if not isinstance(corpus, str):
            return None
        fp = _corpus_fingerprint(corpus)
    elif tool_name in _SINGLETON_TOOLS:
        if tool_name in {"search_rfc_index", "search_rfc_text", "get_rfc_section"}:
            fp = _rfc_singleton_fingerprint()
        else:
            fp = _groups_singleton_fingerprint()
    else:
        return None
    if fp is None:
        return None
    try:
        return json.dumps(
            [tool_name, fp, args],
            sort_keys=True,
            separators=(",", ":"),
            default=str,
        )
    except TypeError:
        return None


def _is_cacheable(result: str) -> bool:
    if not result:
        return False
    return not any(marker in result for marker in _UNCACHEABLE_MARKERS)


def lookup_cached(
    tool_name: str, args: Dict[str, Any]
) -> Tuple[Optional[str], Optional[str]]:
    """Return `(cache_key, cached_value)` for `(tool_name, args)`.

    `cache_key` is None when caching is disabled or the tool/snapshot is not
    cacheable. `cached_value` is non-None on a live hit.
    """
    ttl = _ttl_seconds()
    if ttl <= 0:
        return None, None
    key = _cache_key(tool_name, args)
    if key is None:
        return None, None
    now = time.monotonic()
    with _lock:
        hit = _entries.get(key)
        if hit is not None and (now - hit[0]) < ttl:
            _entries.move_to_end(key)
            return key, hit[1]
    return key, None


def store_cached(key: Optional[str], result: str) -> None:
    """Store `result` under `key` if cacheable."""
    if key is None or not _is_cacheable(result):
        return
    with _lock:
        _entries[key] = (time.monotonic(), result)
        _entries.move_to_end(key)
        while len(_entries) > _MAX_ENTRIES:
            _entries.popitem(last=False)


def cached_call(
    tool_name: str, args: Dict[str, Any], compute: Callable[[], str]
) -> str:
    """Return a cached response for `(tool_name, args)` when valid, else run
    `compute()` and store its result if cacheable."""
    key, hit = lookup_cached(tool_name, args)
    if hit is not None:
        return hit
    result = compute()
    store_cached(key, result)
    return result


def clear_read_cache() -> None:
    """Drop all cached read entries (for tests or manual invalidation)."""
    with _lock:
        _entries.clear()
