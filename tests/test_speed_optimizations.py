"""Tests for literal-scan prefilters, subject-prefix stat caching, read-result
TTL caching, and HTTP Server-Timing headers."""

from __future__ import annotations

import os
from pathlib import Path

import pytest
from mcp.server.mcpserver import MCPServer
from starlette.testclient import TestClient

from conftest import write_cache_file
from ietf_llm.digest.overview import _subject_prefix_frequencies
from ietf_llm.mcp import http_app, read_cache
from ietf_llm.mcp.server import _register_tools
from ietf_llm.paths import get_cache_dir, get_wg_file_cache_dir


def test_read_cache_hits_and_invalidates_on_regather(
    isolated_home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    read_cache.clear_read_cache()
    write_cache_file(isolated_home, "wg", "threads/t1.md", "# T\n")
    sentinel = Path(get_cache_dir()) / "wg" / "last-gathered"
    sentinel.write_text("2026-11-01T00:00:00Z\n", encoding="utf-8")

    calls = 0

    def compute() -> str:
        nonlocal calls
        calls += 1
        return f"answer-{calls}"

    # First call computes, second hits cache.
    assert read_cache.cached_call("overview", {"corpus": "wg", "live": False}, compute) == "answer-1"
    assert read_cache.cached_call("overview", {"corpus": "wg", "live": False}, compute) == "answer-1"
    assert calls == 1

    # live=True bypasses the offline cache.
    assert read_cache.cached_call("overview", {"corpus": "wg", "live": True}, compute) == "answer-2"
    assert calls == 2

    # Updating last-gathered invalidates the entry immediately.
    st = sentinel.stat()
    sentinel.write_text("2026-11-02T00:00:00Z\n", encoding="utf-8")
    os.utime(sentinel, ns=(st.st_atime_ns, st.st_mtime_ns + 1_000_000))
    assert read_cache.cached_call("overview", {"corpus": "wg", "live": False}, compute) == "answer-3"
    assert calls == 3

    # Transient/error replies are never cached.
    err_calls = 0

    def fail() -> str:
        nonlocal err_calls
        err_calls += 1
        return "INCOMPLETE SCAN — timed out"

    read_cache.cached_call("grep_corpus", {"corpus": "wg", "pattern": "x"}, fail)
    read_cache.cached_call("grep_corpus", {"corpus": "wg", "pattern": "x"}, fail)
    assert err_calls == 2

    # Setting TTL to 0 disables caching.
    monkeypatch.setenv("IETF_LLM_READ_CACHE_TTL", "0")
    assert read_cache.cached_call("overview", {"corpus": "wg", "live": False}, compute) == "answer-4"
    assert calls == 4


def test_subject_prefix_frequencies_invalidates_on_file_edit(isolated_home: Path) -> None:
    write_cache_file(
        isolated_home,
        "wg",
        "threads/2026-04-10-a.md",
        "# A\n\n_Subject:_ [mlkem] proposal\n",
    )
    cache_dir = get_wg_file_cache_dir("wg")
    assert _subject_prefix_frequencies(cache_dir) == [("[mlkem]", 1)]
    write_cache_file(
        isolated_home,
        "wg",
        "threads/2026-04-11-b.md",
        "# B\n\n_Subject:_ [mlkem] follow-up\n",
    )
    assert _subject_prefix_frequencies(cache_dir) == [("[mlkem]", 2)]


def test_http_mcp_emits_server_timing_header(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("IETF_LLM_ENABLE_GATHER", "0")
    server = MCPServer("t")
    _register_tools(server)
    headers = {
        "Accept": "application/json, text/event-stream",
        "Content-Type": "application/json",
    }
    with TestClient(http_app._http_app(server)) as client:
        resp = client.post(
            "/mcp",
            headers=headers,
            json={
                "jsonrpc": "2.0",
                "id": 1,
                "method": "initialize",
                "params": {
                    "protocolVersion": "2025-06-18",
                    "capabilities": {},
                    "clientInfo": {"name": "t", "version": "1"},
                },
            },
        )
    assert resp.status_code == 200
    assert resp.headers.get("server-timing", "").startswith("mcp;dur=")
