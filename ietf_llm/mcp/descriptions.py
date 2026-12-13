"""Concise MCP wire descriptions for registered tools.

Python docstrings on `tool_*` functions carry detailed developer and behavioural
notes, which previously pushed `tools/list` past ~95 KB (~24k tokens) before the
first user message. Wire descriptions stay terse (1-3 sentences, ~150-300 chars)
while preserving the load-bearing routing, safety, and parameter cues.
"""

from __future__ import annotations

from typing import Dict

DESCRIPTIONS: Dict[str, str] = {
    "list_corpora": (
        "List gathered corpora (WGs, lists, custom/x- bundles) with kind, state, "
        "subject, source inventory, and seed-store fast-start candidates."
    ),
    "overview": (
        "Compact orientation for one corpus: leadership, active drafts, recent "
        "threads/issues, topics, and coverage window. Pass `live=True` to "
        "reconcile active drafts against Datatracker."
    ),
    "find_efforts": (
        "Find IETF/IRTF working groups, research groups, and BoFs by topic over "
        "names, descriptions, and chartered texts. Filter by `area`, `state` "
        "(use `state='closed'` for concluded work), or `kind` (`wg`/`rg`)."
    ),
    "which_corpus": (
        "Route a topic query to the most relevant gathered corpora using corpus "
        "centroids. Use `find_efforts` to discover ungathered groups."
    ),
    "list_files": (
        "List files in a corpus cache (optional glob `file_pattern`, e.g. "
        "`threads/*` or `meetings/ietf125/*`; `%` SQL LIKE is refused)."
    ),
    "search_corpus": (
        "Semantic search over one corpus's mail, issues, drafts, and minutes "
        "(not pull requests). Filter by `file_pattern` (glob), `since`/`until`, "
        "`label`, `state`, `author`, `role`; `sort='date'` or `group_by='file'`. "
        "A miss is not evidence of absence (use `grep_corpus`)."
    ),
    "search_corpora": (
        "Semantic search across multiple gathered corpora (or all), returning "
        "score-merged hits tagged by corpus. Same filters as `search_corpus`."
    ),
    "find_related": (
        "Find chunks semantically related to an existing chunk (`file` + "
        "`chunk_idx`) within a corpus."
    ),
    "grep_corpus": (
        "Literal or regex search over corpus files (or `corpus='rfcs'` across "
        "line breaks) with exact scanned denominator for evidence of absence. "
        "Supports glob `file_pattern`, `regex`, `case_sensitive`, `context`, "
        "`files_only`, `max_per_file`."
    ),
    "read_digest": (
        "Query a corpus catalogue digest: `kind` in `index`, `labels`, `issues`, "
        "`pulls`, `threads`, `people`, `timeline`. Filter by `state`, `label`, "
        "`author`, `role`, `since`/`until`, `subject`, `org`, `email_domain`, "
        "`event_kind`, `min_messages`, `include_bodies`, `limit`."
    ),
    "read_topic": (
        "Chronological debate timeline for a topic across threads and issues, "
        "fetching full messages and optional reply descendants."
    ),
    "tally_positions": (
        "Survey participant messages on a topic or thread, surfacing chair "
        "statements and rough keyword tallies. Tallies are signal, not consensus "
        "(call `read_ietf_interpretation_norms`)."
    ),
    "get_chunk_text": (
        "Read full text of a message/issue chunk by `file` and `chunk_idx` (or "
        "range `end_chunk_idx`, `include_replies=True`, or `requests` batch)."
    ),
    "get_by_url": (
        "Resolve an IETF mail archive, GitHub issue/PR, or draft URL to its "
        "gathered corpus content without web browsing."
    ),
    "read_file_section": (
        "Read verbatim lines (`start_line`, `max_lines`) from a gathered file "
        "(mail thread, issue, minutes, agenda, transcript, draft). Bounded by "
        "24k chars; check `PARTIAL READ` banners."
    ),
    "find_citations": (
        "Find threads, issues, and messages citing a draft, RFC, issue (`#N`), "
        "or URL within a corpus."
    ),
    "list_drafts": (
        "Offline coarse lifecycle state (active/expired/RFC/replaced/withdrawn) "
        "for a corpus's drafts. Use `draft_status` for live WG/IESG state."
    ),
    "get_draft": (
        "Read an Internet-Draft outline (omit `section`), a specific `section` "
        "(string like `'4.2'` or `'authors'`), or line range (`start_line`). "
        "Reads local cache first, falling back to live IETF archive when enabled."
    ),
    "get_issue": (
        "Read a gathered GitHub issue or pull request by number (optional `repo` "
        "if multiple repos share the number) with `start_line`/`max_lines`."
    ),
    "draft_status": (
        "Live Datatracker status for a draft: revision, WG/IESG/RFC states, "
        "agenda eligibility, state history, and RFC Editor publication queue "
        "status when enqueued."
    ),
    "review_record": (
        "Live Datatracker directorate reviews and IESG ballot positions per "
        "reviewed revision vs current revision. Call before reviewing a draft "
        "at WGLC/IETF LC/telechat."
    ),
    "posted_drafts": (
        "Live Internet-Draft revisions posted in a date range (max 7 days, US "
        "Pacific) across all groups and individual submissions. Filter by "
        "`group`, `query`, `abstracts`, `limit`, `offset`."
    ),
    "diff_draft": (
        "Live unified diff between two revisions of a draft from the IETF "
        "archive (optional `section` filter, default previous vs latest)."
    ),
    "meetings": (
        "List a corpus's gathered meetings (omit `meeting`), or read a meeting's "
        "minutes, polls, attendance pointer, and artifact paths (falls back to "
        "unofficial ietfminutes.org auto-minutes only when official minutes are "
        "absent)."
    ),
    "meeting_schedule": (
        "Live Datatracker sessions for one group at a numbered or interim "
        "meeting (venue-local times, rooms, Meetecho/agenda links). Omit "
        "`meeting` to list upcoming meetings."
    ),
    "meeting_agenda": (
        "Live sessions for an IETF or interim meeting plus clickable Datatracker "
        "agenda URL. Omit `meeting` for current/next IETF; filter by `groups` "
        "and/or venue-local `date` (`YYYY-MM-DD`)."
    ),
    "person_attendance": (
        "Plenary IETF meeting attendance record for a person (local record or "
        "live Datatracker fallback). Presence is not a technical position."
    ),
    "get_group_info": (
        "Chartered IETF/IRTF group metadata, charter, milestones, mailing list "
        "subscribe/archive links, and optional `timeline` (`'all'` or year). "
        "Also resolves standalone public IETF mailing lists when live lookups "
        "are on."
    ),
    "list_milestones": (
        "Charter milestones across groups, soonest due first. Filter by `group`, "
        "`area`, `status` (`open`/`overdue`/`done`/`all`), `due_before`/`due_after`."
    ),
    "search_rfc_index": (
        "Search published RFC catalogue metadata by title/keyword or bare RFC "
        "number. Filter by `status`, `stream`, `level`, `group`, `limit`."
    ),
    "get_rfc_info": (
        "RFC catalogue metadata (status, obsoletes/updates, normative/informative "
        "reference graph, citing count) — never document text (use "
        "`get_rfc_section`)."
    ),
    "search_rfc_text": (
        "Semantic search over the full text of published RFCs (optional `rfc` "
        "filter). Marks obsoleted RFCs; use `grep_corpus(corpus='rfcs')` for "
        "exact strings."
    ),
    "get_rfc_section": (
        "Read verbatim RFC outline (omit `section`) or section (`'7.2'`, `'A.1'`) "
        "from the RFC text corpus, with live rfc-editor.org fallback when enabled."
    ),
    "read_ietf_interpretation_norms": (
        "MANDATORY before asserting consensus or a collective WG outcome "
        "(settled, agreed, rejected, 'the WG wants'). One call per session."
    ),
    "read_ietf_participation_norms": (
        "MANDATORY before drafting ANY contribution under a participant's name "
        "(list mail, reply, GitHub issue/comment, review). One call per session."
    ),
    "start_gather": (
        "Gather or refresh a corpus (WG, mailing list, drafts, repos, or x- "
        "topic) in the background; covered groups fast-start from seeds. Poll "
        "`gather_status` until done."
    ),
    "gather_status": (
        "Check progress, stage, warnings, and errors for an active or recent "
        "gather job (pass `corpus` or omit for all)."
    ),
    "stop_gather": (
        "Cancel an in-flight gather using the stop token returned by " "`start_gather`."
    ),
    "get_session_log": (
        "Return recent per-request timing telemetry lines from this stdio "
        "session's debug log."
    ),
    "format_ietf_comments": (
        "Format and validate draft review comments (`discuss`, `comments`, "
        "`nits`) in mnot/ietf-comments Markdown format; optionally set "
        "`verify_quotes=True` to check `>` blockquotes verbatim against the draft."
    ),
    "rfc_editor_queue": (
        "Live RFC Editor publication queue (`queue.rfc-editor.org`), filterable "
        "by `draft`, `group`, `stream`, `disposition` (`EDIT`, `AUTH48`, "
        "`MISSREF`), or `cluster`."
    ),
    "read_skill": (
        "Read a bundled IETF skill or reference file by relative path (with "
        "`start_line`/`max_lines` pagination). Omit `path` to list all paths."
    ),
}


def wire_description(name: str, fallback: str) -> str:
    """Concise MCP wire description for `name`, falling back to `fallback`."""
    return DESCRIPTIONS.get(name, fallback)
