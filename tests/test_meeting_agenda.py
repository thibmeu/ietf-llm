"""Tests for `meeting_agenda` (live multi-group/meeting agenda lookup)."""

from __future__ import annotations

import datetime
from pathlib import Path
from typing import Any, Dict, Optional

import pytest

from ietf_llm.live_lookup import cache as live_cache
from ietf_llm.mcp import meetings as mcp_meetings


def _stub_fetch(
    monkeypatch: pytest.MonkeyPatch, responses: Dict[str, Optional[Dict[str, Any]]]
) -> None:
    live_cache._reset_cache()

    def _fake(url: str) -> Optional[Dict[str, Any]]:
        for needle, body in responses.items():
            if needle in url:
                return body
        raise AssertionError(f"unexpected URL: {url}")

    monkeypatch.setattr(live_cache, "_fetch_json", _fake)


def test_meeting_agenda_auto_resolves_and_filters_groups_and_date(
    isolated_home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    del isolated_home
    future_date = (datetime.date.today() + datetime.timedelta(days=10)).isoformat()
    _stub_fetch(
        monkeypatch,
        {
            "/meeting/meeting/?type=ietf": {
                "meta": {"next": None},
                "objects": [
                    {
                        "number": "127",
                        "date": future_date,
                        "days": 7,
                        "time_zone": "America/New_York",
                    }
                ],
            },
            "/meeting/127/agenda.json": {
                "127": [
                    {
                        "objtype": "session",
                        "status": "sched",
                        "group": {"acronym": "httpbis"},
                        "name": "HTTP",
                        "start": "2026-11-02T14:30:00Z",
                        "duration": "02:00:00",
                        "location": "Room A",
                        "agenda": "https://datatracker.ietf.org/meeting/127/materials/agenda-127-httpbis",
                    },
                    {
                        "objtype": "session",
                        "status": "canceled",
                        "group": {"acronym": "tls"},
                        "name": "TLS",
                        "start": "2026-11-02T14:30:00Z",
                        "duration": "01:00:00",
                        "location": "Room B",
                    },
                    {
                        "objtype": "session",
                        "status": "sched",
                        "group": {"acronym": "webbotauth"},
                        "name": "Web Bot Auth",
                        "is_bof": True,
                        "start": "2026-11-03T01:30:00Z",  # Still 2026-11-02 in America/New_York!
                        "duration": "01:00:00",
                        "location": "Room C",
                    },
                ]
            },
        },
    )

    out = mcp_meetings.tool_meeting_agenda(
        groups=["httpbis", "webbotauth", "tls"], date="2026-11-02"
    )
    assert "# IETF 127 agenda (America/New_York)" in out
    assert "https://datatracker.ietf.org/meeting/127/agenda/?show=httpbis,webbotauth,tls" in out
    assert "`httpbis`" in out
    assert "`webbotauth` [BoF]" in out
    # Canceled TLS session is reported as not found, not shown as active.
    assert "No active session at this meeting:** `tls`" in out
    assert "Room B" not in out


def test_meeting_agenda_404_and_validation(
    isolated_home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    del isolated_home
    _stub_fetch(
        monkeypatch,
        {
            "/meeting/999/agenda.json": None,
            "/meeting/meeting/?number=999": {"meta": {"next": None}, "objects": []},
        },
    )
    assert "No published agenda for IETF 999" in mcp_meetings.tool_meeting_agenda("999")
    assert "numbered IETF meeting" in mcp_meetings.tool_meeting_agenda("bad-id")
    assert "valid group acronym" in mcp_meetings.tool_meeting_agenda("127", groups=["../bad"])
    assert "YYYY-MM-DD" in mcp_meetings.tool_meeting_agenda("127", date="not-a-date")
