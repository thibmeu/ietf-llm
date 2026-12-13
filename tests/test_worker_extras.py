"""Tests for features imported from ietf-mcp-worker:
- format_ietf_comments (formatting + quote verification)
- rfc_editor_queue + draft_status queue enrichment
- read_skill + MCP skill resources and prompts
- ietfminutes.org unofficial auto-minutes fallback in meetings
- live fallback in get_draft and get_rfc_section
- standalone mailing lists and subscribe/archive links in get_group_info
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any, Dict, Optional

import pytest
from mcp.server.mcpserver import MCPServer

from conftest import write_cache_file
from ietf_llm.live_lookup import cache as live_cache
from ietf_llm.live_lookup import draft_text, rfc_queue
from ietf_llm.mcp import (
    comments,
    drafts,
    groups,
    meetings,
    rfc_text,
    server as mcp_server,
    skills,
)
from ietf_llm.paths import get_cache_dir


def test_format_ietf_comments_and_verify_quotes(isolated_home: Path) -> None:
    write_cache_file(
        isolated_home,
        "httpbis",
        "drafts/draft-ietf-httpbis-demo-03.txt",
        "1.  Introduction\n\nCaches MUST NOT store responses with no-store.\n",
    )
    out = comments.tool_format_ietf_comments(
        draft="draft-ietf-httpbis-demo-03",
        reviewer="Alice",
        cc="@bob",
        discuss=[
            {
                "title": "Section 1 requirement",
                "body": "> Caches MUST NOT store responses with no-store.\n\nClarify shared caches.",
            }
        ],
        nits=[{"title": "Broken quote", "body": "> This quote is not in the draft."}],
        verify_quotes=True,
    )
    assert "# Alice comments for draft-ietf-httpbis-demo-03" in out
    assert "CC @bob" in out
    assert "## Discuss" in out and "## Nits" in out
    assert "1 of 2 blockquote(s) did not match" in out
    assert "This quote is not in the draft." in out


def test_rfc_editor_queue_and_draft_status_enrichment(
    isolated_home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    del isolated_home
    live_cache._reset_cache()
    rfc_queue._reset_queue_cache()
    queue_payload = {
        "timestampIso": "2026-12-10T00:00:00Z",
        "items": [
            {
                "name": "draft-ietf-httpbis-queued",
                "rev": "07",
                "rfcNumber": 9999,
                "title": "Queued HTTP Spec",
                "stream": "IETF",
                "group": "httpbis",
                "stdLevel": "Proposed Standard",
                "disposition": "AUTH48",
                "clusters": [512],
                "enqueuedAtIso": "2026-11-15T10:00:00Z",
                "finalApprovalCounts": {"approved": 2, "total": 3},
                "assignmentsByRoles": [
                    {
                        "role": "copy-editor",
                        "blockingReasons": [{"reason": {"name": "MISSREF"}}],
                    }
                ],
                "references": [
                    {
                        "targetDraftName": "draft-ietf-httpbis-dep",
                        "targetIsReceived": False,
                        "targetIsBlocked": True,
                    }
                ],
            }
        ],
    }

    def _fake_json(url: str) -> Optional[Dict[str, Any]]:
        if "queue.rfc-editor.org" in url:
            return queue_payload
        if "/doc/document/draft-ietf-httpbis-queued/" in url:
            return {
                "name": "draft-ietf-httpbis-queued",
                "rev": "07",
                "states": ["/api/v1/doc/state/1/"],
                "stream": "/api/v1/name/streamname/ietf/",
                "intended_std_level": None,
                "expires": "2027-01-01T00:00:00Z",
            }
        if "/doc/state/1/" in url:
            return {"name": "Active", "slug": "active", "type": "/api/v1/doc/statetype/1/"}
        if "/doc/statetype/1/" in url:
            return {"slug": "draft"}
        if "/doc/docevent/" in url or "/doc/statechange" in url or "docevent" in url:
            return {"meta": {"next": None}, "objects": []}
        return {"meta": {"next": None}, "objects": []}

    monkeypatch.setattr(live_cache, "_fetch_json", _fake_json)

    q_out = drafts.tool_rfc_editor_queue(group="httpbis", disposition="AUTH48", cluster=512)
    assert "draft-ietf-httpbis-queued-07" in q_out
    assert "RFC 9999" in q_out
    assert "C512" in q_out
    assert "approvals 2/3" in q_out
    assert "MISSREF" in q_out

    st_out = drafts.tool_draft_status("draft-ietf-httpbis-queued")
    assert "RFC Editor queue (live):" in st_out
    assert "AUTH48" in st_out
    assert "C512" in st_out
    assert "draft-ietf-httpbis-dep" in st_out


def test_read_skill_and_mcp_resources_and_prompts(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    listing = skills.tool_read_skill()
    assert "ietf-reviewing/SKILL.md" in listing
    assert "ietf-http/SKILL.md" in listing

    body = skills.tool_read_skill("ietf-interpreting/SKILL.md")
    assert len(body) > 100
    paged = skills.tool_read_skill("ietf-http/reference/rfc9110.txt", start_line=1, max_lines=20)
    assert "PARTIAL READ" in paged
    assert "Unknown skill path" in skills.tool_read_skill("../etc/passwd")

    monkeypatch.setenv("IETF_LLM_ENABLE_GATHER", "0")
    server = MCPServer("t")
    mcp_server._register_tools(server)
    res_uris = {str(r.uri) for r in asyncio.run(server.list_resources())}
    assert "ietf-skill:///ietf-reviewing/SKILL.md" in res_uris
    prompt_names = {p.name for p in asyncio.run(server.list_prompts())}
    assert {"ietf-reviewing", "ietf-http", "ietf-interpreting", "ietf-contributing", "ietf-comments"} <= prompt_names


def test_meetings_ietfminutes_fallback_respects_official_minutes(
    isolated_home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    write_cache_file(isolated_home, "httpbis", "meetings/ietf125/agenda.md", "# Agenda\n")
    draft_text._reset_texts()
    monkeypatch.setattr(
        draft_text,
        "_fetch_text",
        lambda url: "# AI minutes\nSome discussion\n" if "ietf125/httpbis.txt" in url else None,
    )

    # Gather off: no network fallback.
    monkeypatch.setenv("IETF_LLM_ENABLE_GATHER", "0")
    off = meetings.tool_meetings("httpbis", "ietf125")
    assert "No minutes gathered" in off

    # Gather on + no official minutes: falls back to ietfminutes.org with warning.
    monkeypatch.setenv("IETF_LLM_ENABLE_GATHER", "1")
    auto = meetings.tool_meetings("httpbis", "ietf125")
    assert "Unofficial AI-generated minutes from ietfminutes.org" in auto
    assert "https://ietfminutes.org/minutes/ietf125/httpbis.html" in auto

    # Official registered minutes always take precedence.
    write_cache_file(
        isolated_home, "httpbis", "meetings/ietf125/minutes.md", "# Official Minutes\n"
    )
    official = meetings.tool_meetings("httpbis", "ietf125")
    assert "# Official Minutes" in official
    assert "ietfminutes.org" not in official


def test_live_fallback_for_get_draft_and_get_rfc_section(
    isolated_home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    del isolated_home
    draft_text._reset_texts()
    sample_doc = (
        "\n\n1.  Introduction\n\n"
        "Hello live IETF world.\n\n"
        "2.  Details\n\n"
        "Detailed live wording.\n"
    )
    monkeypatch.setattr(draft_text, "_fetch_text", lambda _url: sample_doc)

    # Offline: both refuse without touching network.
    monkeypatch.setenv("IETF_LLM_ENABLE_GATHER", "0")
    assert "No cached draft" in drafts.tool_get_draft("draft-ietf-httpbis-live-02")
    assert "Live from" not in rfc_text.tool_get_rfc_section("9111", "2")

    # Online (gather enabled): both fall back cleanly.
    monkeypatch.setenv("IETF_LLM_ENABLE_GATHER", "1")
    d_out = drafts.tool_get_draft("draft-ietf-httpbis-live-02", section="2")
    assert "Detailed live wording." in d_out
    assert "Live from https://www.ietf.org/archive/id/draft-ietf-httpbis-live-02.txt" in d_out

    r_out = rfc_text.tool_get_rfc_section("9111", section="2")
    assert "Detailed live wording." in r_out
    assert "Live from https://www.rfc-editor.org/rfc/rfc9111.txt" in r_out


def test_get_group_info_links_and_standalone_mailing_list(
    isolated_home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    del isolated_home
    live_cache._reset_cache()
    gdir = Path(get_cache_dir()) / "_groups" / "files"
    gdir.mkdir(parents=True, exist_ok=True)
    (gdir / "groups.json").write_text(
        json.dumps(
            [
                {
                    "acronym": "httpbis",
                    "name": "HTTP",
                    "type": "wg",
                    "state": "active",
                    "area": "wit",
                    "area_name": "Web and Internet Transport",
                    "list_email": "ietf-http-wg@w3.org",
                    "list_subscribe": "https://lists.w3.org/Archives/Public/ietf-http-wg/",
                    "list_archive": "https://lists.w3.org/Archives/Public/ietf-http-wg/",
                },
                {
                    "acronym": "tls",
                    "name": "Transport Layer Security",
                    "type": "wg",
                    "state": "active",
                    "area": "sec",
                    "list_email": "tls@ietf.org",
                },
            ]
        ),
        encoding="utf-8",
    )
    tls_info = groups.tool_get_group_info("tls", include_charter=False)
    assert "**Subscribe:** https://www.ietf.org/mailman/listinfo/tls" in tls_info
    assert "**Archive:** https://mailarchive.ietf.org/arch/browse/tls/" in tls_info

    # Standalone mailing list resolution behind gather gate.
    monkeypatch.setattr(
        live_cache,
        "_fetch_json",
        lambda url: {"msg_counts": {"ai-in-standards": 1234}}
        if "mailarchive.ietf.org" in url
        else None,
    )
    monkeypatch.setenv("IETF_LLM_ENABLE_GATHER", "0")
    assert "No chartered group" in groups.tool_get_group_info("ai-in-standards")

    monkeypatch.setenv("IETF_LLM_ENABLE_GATHER", "1")
    ml_info = groups.tool_get_group_info("ai-in-standards")
    assert "standalone IETF mailing list" in ml_info
    assert "https://www.ietf.org/mailman/listinfo/ai-in-standards" in ml_info
    assert "1,234" in ml_info
