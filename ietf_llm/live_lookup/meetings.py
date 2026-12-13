"""Live meeting logistics: a group's sessions at a meeting, and its upcoming
meetings, read straight from the Datatracker agenda / meeting APIs.

Backs the `meeting_schedule` read tool. `fetch_meeting_sessions` renders a
group's sessions at one meeting (numbered or interim) venue-local;
`fetch_upcoming_meetings` is the discovery listing that surfaces the (not
otherwise guessable) interim ids. Both go through the write-free
`cache._cached_json`.
"""

from __future__ import annotations

import datetime
import re
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Sequence, Tuple
from urllib.parse import quote

from ..net.datatracker import API_BASE, SITE, _uri_id
from .cache import (
    LiveUnavailable,
    _cached_json,
    _now_utc,
    _parse_utc,
    listing,
    unreachable_note,
)

_MEETECHO = "https://meetings.conf.meetecho.com"
_INTERIM_RE = re.compile(r"interim-[A-Za-z0-9-]+", re.IGNORECASE)


def is_interim_number(meeting: str) -> bool:
    """True if `meeting` is an interim id (`interim-2026-aipref-05`) rather
    than a numbered IETF meeting (`126`). Datatracker keys both kinds the
    same way in `agenda.json`, but the Meetecho URL and label differ. The id
    goes into URLs, so it is only ever letters, digits and hyphens."""
    return _INTERIM_RE.fullmatch((meeting or "").strip()) is not None


def meeting_id_label(meeting: str) -> str:
    """Human label for a meeting id: `IETF 126` for a numbered meeting, the
    canonical (lowercase) interim id (`interim-2026-aipref-05`) otherwise."""
    meeting = (meeting or "").strip()
    return meeting.lower() if is_interim_number(meeting) else f"IETF {meeting}"


@dataclass
class MeetingSession:
    """One group session at a meeting, rendered for an agenda."""

    date: str  # venue-local weekday + date, e.g. "Friday 18 July 2026"
    start_local: str  # venue-local "HH:MM"
    end_local: str
    tz: str  # IANA zone, e.g. "Europe/Vienna"
    tz_abbrev: str  # local abbreviation/offset, e.g. "CEST" or "+07"
    start_utc: str  # "YYYY-MM-DDTHH:MMZ"
    room: Optional[str]
    session_id: str
    meetecho_full: str  # numbered meetings; "" for interims (no onsite/remote split)
    meetecho_onsite: str
    agenda_url: Optional[str]
    minutes_url: Optional[str]
    # Interims carry the connection details (a Meetecho URL, a Teams note,
    # "in-room", …) in the agenda's free-text `remote_instructions`; numbered
    # meetings use the constructed Meetecho URLs above instead.
    remote_instructions: Optional[str] = None


def _parse_duration(value: str) -> datetime.timedelta:
    """Parse a `H:MM:SS` (or `H:MM`) duration; unparseable → zero."""
    parts = (value or "").split(":")
    try:
        nums = [int(part) for part in parts]
    except ValueError:
        return datetime.timedelta()
    while len(nums) < 3:
        nums.append(0)
    return datetime.timedelta(hours=nums[0], minutes=nums[1], seconds=nums[2])


def _resolve_zone(tz_name: Optional[str]) -> Optional[datetime.tzinfo]:
    """Resolve an IANA zone name to a tzinfo, or None if unavailable.

    Returns None when the name is missing or the platform has no tz database
    entry for it (missing `tzdata`); callers then fall back to UTC and label
    it so a reader is never shown a wrong local time presented as right.
    """
    if not tz_name:
        return None
    # Imported here so a platform without zoneinfo never breaks import.
    from zoneinfo import (  # noqa: PLC0415
        ZoneInfo,
        ZoneInfoNotFoundError,
    )

    try:
        return ZoneInfo(tz_name)
    except (ZoneInfoNotFoundError, ValueError):
        return None


def _meeting_timezone(meeting: str) -> Optional[str]:
    """The venue IANA timezone for a meeting, or None.

    The `?number=` filter accepts an interim id as well as a numbered
    meeting, so this serves both (a virtual interim's zone is usually UTC).
    """
    objects, _, _ = listing(
        f"{API_BASE}/meeting/meeting/?number={meeting}&format=json", max_pages=1
    )
    if not objects:
        return None
    tz_name = objects[0].get("time_zone")
    return tz_name if isinstance(tz_name, str) and tz_name else None


def _build_session(
    meeting: str,
    raw: Dict[str, Any],
    tz_name: Optional[str],
    zone: Optional[datetime.tzinfo],
    is_interim: bool = False,
) -> MeetingSession:
    start_utc = _parse_utc(str(raw.get("start") or ""))
    end_utc = (
        start_utc + _parse_duration(str(raw.get("duration") or ""))
        if start_utc
        else None
    )
    start_local: Optional[datetime.datetime]
    end_local: Optional[datetime.datetime]
    if start_utc and zone is not None:
        start_local = start_utc.astimezone(zone)
        end_local = end_utc.astimezone(zone) if end_utc else None
        tz_abbrev = start_local.tzname() or (tz_name or "")
        tz_iana = tz_name or ""
    else:
        # No usable zone: present UTC and label it honestly.
        start_local = start_utc
        end_local = end_utc
        tz_abbrev = "UTC" if start_utc else ""
        tz_iana = tz_name or "UTC"
    session_id = str(raw.get("session_id") or "")
    # Numbered meetings get the constructed remote/onsite Meetecho pair; an
    # interim has no onsite room and may not be on Meetecho at all, so we
    # surface its agenda's `remote_instructions` (a Meetecho URL, a Teams
    # note, …) verbatim instead of guessing a URL.
    return MeetingSession(
        date=start_local.strftime("%A %d %B %Y") if start_local else "",
        start_local=start_local.strftime("%H:%M") if start_local else "",
        end_local=end_local.strftime("%H:%M") if end_local else "",
        tz=tz_iana,
        tz_abbrev=tz_abbrev,
        start_utc=start_utc.strftime("%Y-%m-%dT%H:%MZ") if start_utc else "",
        room=(raw.get("location") or None),
        session_id=session_id,
        meetecho_full=(
            f"{_MEETECHO}/ietf{meeting}/?session={session_id}"
            if session_id and not is_interim
            else ""
        ),
        meetecho_onsite=(
            f"{_MEETECHO}/onsite{meeting}/?session={session_id}"
            if session_id and not is_interim
            else ""
        ),
        agenda_url=(raw.get("agenda") or None),
        minutes_url=(raw.get("minutes") or None),
        remote_instructions=(
            (raw.get("remote_instructions") or None) if is_interim else None
        ),
    )


def _is_live_row(raw: Any) -> bool:
    """Whether an `agenda.json` row is a session that is actually happening.

    Datatracker keeps cancelled sessions and the vacated slot of a rescheduled
    one in the agenda, flagged only by `status` (`canceled` / `resched`); the
    agenda page shows them struck through. A row without the keys is taken as
    live, so an older or minimal shape still renders.
    """
    if not isinstance(raw, dict):
        return False
    status = raw.get("status")
    objtype = raw.get("objtype")
    return status in (None, "", "sched") and objtype in (None, "", "session")


def fetch_meeting_sessions(
    corpus: str, meeting: str
) -> Tuple[List[MeetingSession], datetime.datetime, Optional[str]]:
    """All of `corpus`'s sessions at `meeting`, venue-local.

    `meeting` is a numbered IETF meeting (`126`) or an interim id
    (`interim-2026-aipref-05`); Datatracker keys both the same way in
    `agenda.json`, so the only difference is the Meetecho/label handling in
    `_build_session`.

    Returns `(sessions, fetched_at, error)`. `error` is a human message when
    the agenda could not be read or has no published rows yet; `sessions` is
    then empty. An *empty* list with no error means the group simply has no
    session at that meeting. Cancelled and rescheduled-away rows are dropped
    (`_is_live_row`); if those are all the group has there, `error` says so
    rather than implying it never had a session. An unreachable Datatracker
    gets its own "could not reach" message, never the no-agenda one.
    """
    meeting = str(meeting).strip()
    is_interim = is_interim_number(meeting)
    # Datatracker keys interim agendas by the lowercase id; normalise so a
    # mixed-case id (which passes the case-insensitive validation) still
    # resolves rather than 404-ing as "no agenda".
    if is_interim:
        meeting = meeting.lower()
    label = meeting_id_label(meeting)
    agenda, fetched, answered = _cached_json(f"{SITE}/meeting/{meeting}/agenda.json")
    if not answered:
        return [], fetched, unreachable_note(f"the agenda for {label}", fetched)
    if agenda is None:
        return (
            [],
            fetched,
            f"Datatracker has no agenda for {label} "
            "(no published agenda yet, or the meeting id is wrong).",
        )
    rows = agenda.get(meeting)
    if not isinstance(rows, list):
        return [], fetched, f"{label} has no published agenda yet."
    tz_name = _meeting_timezone(meeting)
    zone = _resolve_zone(tz_name)
    ours = [
        raw
        for raw in rows
        if isinstance(raw, dict) and (raw.get("group") or {}).get("acronym") == corpus
    ]
    sessions = [
        _build_session(meeting, raw, tz_name, zone, is_interim)
        for raw in ours
        if _is_live_row(raw)
    ]
    if ours and not sessions:
        return (
            [],
            fetched,
            f"`{corpus}` has no active session at {label}: the {len(ours)} "
            "session(s) listed for it there are cancelled or were moved to "
            "another slot.",
        )
    return sessions, fetched, None


@dataclass
class UpcomingMeeting:
    """A meeting `corpus` is scheduled at, for the discovery listing."""

    number: str  # "127" or "interim-2026-aipref-05"
    kind: str  # "ietf" | "interim" | ""
    date: str  # "YYYY-MM-DD" (Datatracker meeting date)
    agenda_url: str  # the human agenda page, drillable via `meeting_schedule`


def _resolve_meetings(ids: List[str]) -> Dict[str, Tuple[str, str, int, str]]:
    """Batch-resolve meeting ids → `{number: (kind, date, days, time_zone)}`
    via `id__in`.

    Raises `LiveUnavailable` if a batch could not be fetched, so a failure
    never reads as "no upcoming meetings".

    The read-path twin of `gather.sources.meetings._batch_fetch_meetings`: same
    `id__in` batching, but on the write-free `_cached_json` (not gather's
    on-disk ETag store) and keyed by meeting *number* (the caller builds
    agenda URLs / drill-in calls from it) rather than by uri-id. Keep the
    two in step if Datatracker's meeting shape changes.
    """
    out: Dict[str, Tuple[str, str, int, str]] = {}
    ordered = sorted(set(ids))
    for start in range(0, len(ordered), 100):
        chunk = ordered[start : start + 100]
        rows, fetched, answered = listing(
            f"{API_BASE}/meeting/meeting/?id__in={','.join(chunk)}"
            "&limit=100&format=json",
            max_pages=1,
        )
        if not answered:
            raise LiveUnavailable(fetched)
        for meeting in rows:
            number = meeting.get("number")
            if number is None:
                continue
            kind = (meeting.get("type") or "").rstrip("/").split("/")[-1]
            days = meeting.get("days")
            out[str(number)] = (
                kind,
                str(meeting.get("date") or ""),
                days if isinstance(days, int) and days > 0 else 1,
                str(meeting.get("time_zone") or ""),
            )
    return out


def _still_upcoming(
    kind: str, date: str, days: int, tz_name: str, now: datetime.datetime
) -> bool:
    """Whether a meeting dated `date` (its first day) has not yet finished.

    `Meeting.date` is day one, so comparing it to today drops a meeting from
    its second day although a group's session may be days away. An interim is
    a single day however `days` reads. The date is the venue-local day, so
    "today" is taken in the meeting's own zone (UTC when it has none): an
    evening session west of UTC is still on the day it was scheduled for.
    """
    try:
        first = datetime.date.fromisoformat(date)
    except ValueError:
        return False
    zone = _resolve_zone(tz_name) or datetime.timezone.utc
    length = 1 if kind == "interim" else days
    return first + datetime.timedelta(days=length) > now.astimezone(zone).date()


def fetch_upcoming_meetings(
    corpus: str,
) -> Tuple[List[UpcomingMeeting], datetime.datetime, Optional[str]]:
    """`corpus`'s upcoming meetings (numbered + interim), soonest first.

    Discovery for `meeting_schedule`: an interim id (`interim-2026-aipref-05`)
    isn't guessable, so this lists the group's future-dated meetings — each
    drillable by passing its `number` back to `fetch_meeting_sessions`. Walks
    the most-recent page of the group's sessions (future meetings carry the
    newest session ids) and batch-resolves their meeting metadata; the read
    stays date-level (cheap), with full per-session times on the drill-in. A
    meeting stays listed until its last (venue-local) day has passed, and a
    meeting whose only session was cancelled still appears (the listing
    cannot see session status). An unreachable
    Datatracker is reported as such, never as an empty calendar.
    """
    now = _now_utc()
    sessions, fetched, answered = listing(
        f"{API_BASE}/meeting/session/?group__acronym={quote(corpus, safe='')}"
        "&limit=100&order_by=-id&format=json",
        max_pages=1,
    )
    if not answered:
        return (
            [],
            fetched,
            unreachable_note(f"{corpus}'s sessions", fetched),
        )
    ids: List[str] = []
    for sess in sessions:
        uri = sess.get("meeting")
        if uri:
            ids.append(_uri_id(str(uri)))
    try:
        meetings = _resolve_meetings(ids)
    except LiveUnavailable as err:
        return [], err.tried_at, unreachable_note(f"{corpus}'s meetings", err.tried_at)
    upcoming = [
        UpcomingMeeting(
            number=number,
            kind=kind,
            date=date,
            agenda_url=f"{SITE}/meeting/{number}/agenda",
        )
        for number, (kind, date, days, tz_name) in meetings.items()
        if _still_upcoming(kind, date, days, tz_name, now)
    ]
    upcoming.sort(key=lambda m: (m.date, m.number))
    return upcoming, fetched, None


@dataclass
class AgendaSession:
    """One active session on a meeting agenda, rendered venue-local."""

    group: str
    name: str
    local_date: str  # YYYY-MM-DD in venue timezone (or UTC fallback)
    weekday: str  # e.g. "Mon"
    start_local: str  # HH:MM
    end_local: str  # HH:MM
    tz_abbrev: str
    start_utc: str
    duration: Optional[str]
    room: Optional[str]
    bof: bool
    agenda_url: Optional[str]


@dataclass
class MeetingAgenda:
    """Filtered sessions for one IETF (or interim) meeting plus Datatracker links."""

    meeting: str
    label: str
    time_zone: str
    agenda_url: str
    upcoming_url: str
    sessions: List[AgendaSession] = field(default_factory=list)
    not_found: List[str] = field(default_factory=list)
    total_matched: int = 0
    truncated: bool = False


_AGENDA_MAX_SESSIONS = 100


def _resolve_current_ietf_meeting() -> (
    Tuple[Optional[str], Optional[str], datetime.datetime, Optional[str]]
):
    """Resolve the current or next numbered IETF meeting.

    Returns `(meeting_number, time_zone, fetched_at, error)`.
    """
    cutoff = (_now_utc() - datetime.timedelta(days=7)).date().isoformat()
    rows, fetched, answered = listing(
        f"{API_BASE}/meeting/meeting/?type=ietf&date__gte={cutoff}&limit=10&format=json",
        max_pages=1,
    )
    if not answered:
        return (
            None,
            None,
            fetched,
            unreachable_note("upcoming IETF meetings", fetched),
        )
    now = _now_utc()
    candidates = [
        m
        for m in rows
        if m.get("number") is not None and isinstance(m.get("date"), str)
    ]
    candidates.sort(key=lambda m: str(m.get("date") or ""))
    chosen: Optional[Dict[str, Any]] = None
    for mtg in candidates:
        days = mtg.get("days")
        length = days if isinstance(days, int) and days > 0 else 7
        tz = str(mtg.get("time_zone") or "")
        if _still_upcoming("ietf", str(mtg.get("date") or ""), length, tz, now):
            chosen = mtg
            break
    if chosen is None and candidates:
        chosen = candidates[0]
    if chosen is None:
        return (
            None,
            None,
            fetched,
            f"No current or upcoming IETF meeting found; see {SITE}/meeting/upcoming",
        )
    tz_raw = chosen.get("time_zone")
    tz_name = tz_raw if isinstance(tz_raw, str) and tz_raw else None
    return str(chosen["number"]), tz_name, fetched, None


def _agenda_rows(agenda: Any, meeting: str) -> Optional[List[Dict[str, Any]]]:
    """Extract the row list from Datatracker's `agenda.json` (list or dict)."""
    if isinstance(agenda, list):
        return [r for r in agenda if isinstance(r, dict)]
    if isinstance(agenda, dict):
        direct = agenda.get(meeting)
        if isinstance(direct, list):
            return [r for r in direct if isinstance(r, dict)]
        for value in agenda.values():
            if isinstance(value, list):
                return [r for r in value if isinstance(r, dict)]
    return None


def _row_acronym(raw: Dict[str, Any]) -> str:
    group = raw.get("group")
    if isinstance(group, str):
        return group.strip().lower()
    if isinstance(group, dict):
        return str(group.get("acronym") or "").strip().lower()
    return ""


def fetch_meeting_agenda(
    meeting: str = "",
    groups: Optional[Sequence[str]] = None,
    date: Optional[str] = None,
) -> Tuple[Optional[MeetingAgenda], datetime.datetime, Optional[str]]:
    """Fetch live sessions for one IETF meeting (or interim) from Datatracker.

    Omit `meeting` to auto-resolve the current or upcoming numbered IETF
    meeting. Optionally filter by `groups` (list of acronyms) and/or venue-local
    `date` (`YYYY-MM-DD`).
    """
    meeting = str(meeting or "").strip()
    auto_tz: Optional[str] = None
    if not meeting:
        resolved, auto_tz, fetched, error = _resolve_current_ietf_meeting()
        if error or not resolved:
            return None, fetched, error
        meeting = resolved
    elif is_interim_number(meeting):
        meeting = meeting.lower()
    label = meeting_id_label(meeting)

    agenda_endpoint = f"{SITE}/meeting/{meeting}/agenda.json"
    if auto_tz is not None:
        agenda, fetched, answered = _cached_json(agenda_endpoint)
        tz_name: Optional[str] = auto_tz
    else:
        with ThreadPoolExecutor(max_workers=2) as pool:
            f_agenda = pool.submit(_cached_json, agenda_endpoint)
            f_tz = pool.submit(_meeting_timezone, meeting)
            agenda, fetched, answered = f_agenda.result()
            tz_name = f_tz.result()

    if not answered:
        return None, fetched, unreachable_note(f"the agenda for {label}", fetched)
    if agenda is None:
        return (
            None,
            fetched,
            f"No published agenda for {label}; see "
            f"{SITE}/meeting/{meeting}/agenda/ or {SITE}/meeting/upcoming",
        )
    rows = _agenda_rows(agenda, meeting)
    if rows is None:
        return (
            None,
            fetched,
            f"No published agenda for {label}; see "
            f"{SITE}/meeting/{meeting}/agenda/ or {SITE}/meeting/upcoming",
        )

    zone = _resolve_zone(tz_name)
    effective_tz = tz_name if (tz_name and zone is not None) else "UTC"
    live_rows = [r for r in rows if _is_live_row(r)]

    wanted: List[str] = []
    if groups:
        seen_g: set[str] = set()
        for g in groups:
            norm = g.strip().lower()
            if norm and norm not in seen_g:
                seen_g.add(norm)
                wanted.append(norm)
    wanted_set = set(wanted) if wanted else None
    present = {ac for r in live_rows if (ac := _row_acronym(r))}
    not_found = [g for g in wanted if g not in present]

    matched: List[AgendaSession] = []
    for raw in live_rows:
        ac = _row_acronym(raw)
        if wanted_set is not None and ac not in wanted_set:
            continue
        start_utc_dt = _parse_utc(str(raw.get("start") or ""))
        duration_raw = raw.get("duration")
        duration_str = str(duration_raw) if isinstance(duration_raw, str) else None
        end_utc_dt = (
            start_utc_dt + _parse_duration(duration_str or "") if start_utc_dt else None
        )
        if start_utc_dt and zone is not None:
            start_local_dt = start_utc_dt.astimezone(zone)
            end_local_dt = end_utc_dt.astimezone(zone) if end_utc_dt else None
            tz_abbrev = start_local_dt.tzname() or effective_tz
        else:
            start_local_dt = start_utc_dt
            end_local_dt = end_utc_dt
            tz_abbrev = "UTC" if start_utc_dt else ""
        local_day = start_local_dt.strftime("%Y-%m-%d") if start_local_dt else ""
        if date and local_day != date:
            continue
        matched.append(
            AgendaSession(
                group=ac,
                name=str(raw.get("name") or ""),
                local_date=local_day,
                weekday=start_local_dt.strftime("%a") if start_local_dt else "",
                start_local=start_local_dt.strftime("%H:%M") if start_local_dt else "",
                end_local=end_local_dt.strftime("%H:%M") if end_local_dt else "",
                tz_abbrev=tz_abbrev,
                start_utc=(
                    start_utc_dt.strftime("%Y-%m-%dT%H:%MZ") if start_utc_dt else ""
                ),
                duration=duration_str,
                room=(
                    str(raw["location"])
                    if isinstance(raw.get("location"), str) and raw["location"]
                    else None
                ),
                bof=bool(raw.get("is_bof") or raw.get("bof")),
                agenda_url=(
                    str(raw["agenda"])
                    if isinstance(raw.get("agenda"), str) and raw["agenda"]
                    else None
                ),
            )
        )
    matched.sort(key=lambda s: (s.start_utc, s.group, s.name))
    total = len(matched)
    truncated = total > _AGENDA_MAX_SESSIONS
    agenda_url = (
        f"{SITE}/meeting/{meeting}/agenda/?show={quote(','.join(wanted), safe=',')}"
        if wanted
        else f"{SITE}/meeting/{meeting}/agenda/"
    )
    return (
        MeetingAgenda(
            meeting=meeting,
            label=label,
            time_zone=effective_tz,
            agenda_url=agenda_url,
            upcoming_url=f"{SITE}/meeting/upcoming",
            sessions=matched[:_AGENDA_MAX_SESSIONS],
            not_found=not_found,
            total_matched=total,
            truncated=truncated,
        ),
        fetched,
        None,
    )
