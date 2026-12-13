"""Format and validate draft review comments in `mnot/ietf-comments` Markdown.

Produces `## Discuss` / `## Comments` / `## Nits` Markdown conforming to
https://github.com/mnot/ietf-comments/blob/main/format.md, with optional
verbatim blockquote verification against the draft text (cached or live).
"""

from __future__ import annotations

import os
import re
from typing import TYPE_CHECKING, Any, Dict, List, Optional, Tuple

from ..config.service import gather_enabled
from ..formats.citations import normalize_draft_name
from .annotations import gated_read
from .wire import register_tool

if TYPE_CHECKING:
    from mcp.server.mcpserver import MCPServer  # pragma: no cover

_DRAFT_NAME_RE = re.compile(r"^draft-[a-z0-9-]+$", re.ASCII)
_REV_SUFFIX_RE = re.compile(r"^(draft-[a-z0-9-]+)-(\d{2})$", re.ASCII)
_CC_RE = re.compile(r"^@?[A-Za-z0-9](?:[A-Za-z0-9-]{0,38})$", re.ASCII)
_WS_RE = re.compile(r"\s+")

_FORMAT_URL = "https://github.com/mnot/ietf-comments/blob/main/format.md"
_VALIDATOR_URL = "https://mnot.github.io/ietf-comments/"


def _normalize_ws(text: str) -> str:
    return _WS_RE.sub(" ", text).strip()


def _extract_blockquotes(body: str) -> List[str]:
    quotes: List[str] = []
    current: List[str] = []
    for line in body.splitlines():
        match = re.match(r"^>\s?(.*)$", line)
        if match:
            stripped = match.group(1).strip()
            if stripped:
                current.append(stripped)
        elif current:
            quotes.append(" ".join(current))
            current = []
    if current:
        quotes.append(" ".join(current))
    return quotes


def _load_draft_full_text(draft: str) -> Optional[str]:
    """Read the full text of `draft` from local corpora, else live archive when
    gather is enabled. Returns None when unavailable."""
    from . import drafts as mcp_drafts  # noqa: PLC0415

    rev_match = _REV_SUFFIX_RE.fullmatch(draft)
    base = rev_match.group(1) if rev_match else normalize_draft_name(draft)
    rev = rev_match.group(2) if rev_match else None

    loaded: List[str] = []

    def _capture(path: str) -> str:
        try:
            with open(path, encoding="utf-8", errors="replace") as handle:
                loaded.append(handle.read())
        except OSError:
            return ""
        return "ok"

    mcp_drafts._read_newest_draft(base, _capture, "", rev=rev)
    if loaded:
        return loaded[0]
    if not gather_enabled():
        return None
    from .. import live_lookup  # noqa: PLC0415
    from ..live_lookup import draft_text  # noqa: PLC0415

    target_rev = rev
    if target_rev is None:
        try:
            status, _ = live_lookup.fetch_draft_status(base)
        except live_lookup.LiveUnavailable:
            return None
        if status is None or not status.rev:
            return None
        target_rev = status.rev
    try:
        return draft_text.fetch_draft_text(base, target_rev)
    except live_lookup.LiveUnavailable:
        return None


def _parse_entries(
    label: str, raw: Optional[List[Dict[str, str]]]
) -> Tuple[List[Tuple[str, str]], Optional[str]]:
    if not raw:
        return [], None
    if len(raw) > 100:
        return [], f"`{label}` accepts at most 100 entries."
    out: List[Tuple[str, str]] = []
    for idx, entry in enumerate(raw, 1):
        if not isinstance(entry, dict):
            return [], f"`{label}[{idx}]` must be an object with `title` and `body`."
        title = str(entry.get("title") or "").strip()
        body = str(entry.get("body") or "").strip()
        if not title or not body:
            return [], f"`{label}[{idx}]` requires non-empty `title` and `body`."
        out.append((title[:200], body[:12_000]))
    return out, None


def tool_format_ietf_comments(  # noqa: PLR0913, PLR0917
    draft: str,
    discuss: Optional[List[Dict[str, str]]] = None,
    comments: Optional[List[Dict[str, str]]] = None,
    nits: Optional[List[Dict[str, str]]] = None,
    title: Optional[str] = None,
    reviewer: Optional[str] = None,
    cc: Optional[str] = None,
    intro: Optional[str] = None,
    verify_quotes: bool = False,
) -> str:
    """Format and validate draft review comments (`discuss`, `comments`, `nits`)
    in `mnot/ietf-comments` Markdown format, optionally verifying `>` blockquotes
    verbatim against the draft text."""
    draft_clean = os.path.basename((draft or "").strip()).removesuffix(".txt")
    if not _DRAFT_NAME_RE.fullmatch(draft_clean):
        return (
            f"'{draft}' is not a valid draft name (expected `draft-...`, "
            "optionally with `-NN` revision)."
        )
    if cc and not _CC_RE.fullmatch(cc.strip()):
        return f"'{cc}' is not a valid GitHub handle for `cc`."

    parsed_groups: List[Tuple[str, List[Tuple[str, str]]]] = []
    for key, label, raw in (
        ("discuss", "Discuss", discuss),
        ("comments", "Comments", comments),
        ("nits", "Nits", nits),
    ):
        entries, err = _parse_entries(key, raw)
        if err:
            return err
        parsed_groups.append((label, entries))

    warnings: List[str] = []
    if not _REV_SUFFIX_RE.fullmatch(draft_clean):
        warnings.append(
            "Draft name omits a `-NN` revision suffix; `ietf-comments` expects "
            "the reviewed revision (e.g. `draft-example-03`)."
        )
    heading = (title or "").strip() or (
        f"{reviewer.strip()} comments for {draft_clean}"
        if reviewer and reviewer.strip()
        else f"Review of {draft_clean}"
    )
    md_lines: List[str] = [f"# {heading}"]
    if cc and cc.strip():
        md_lines.append(f"CC @{cc.strip().lstrip('@')}")
    if intro and intro.strip():
        md_lines += ["", intro.strip()[:4000]]

    total = 0
    for label, entries in parsed_groups:
        if not entries:
            continue
        total += len(entries)
        md_lines += ["", f"## {label}"]
        for entry_title, entry_body in entries:
            md_lines += ["", f"### {entry_title}", "", entry_body]
    if total == 0:
        warnings.append("Review has no discuss, comments, or nits entries yet.")

    quote_lines: List[str] = []
    if verify_quotes and total > 0:
        draft_text = _load_draft_full_text(draft_clean)
        if draft_text is None:
            warnings.append(
                f"Could not load `{draft_clean}` text to verify blockquotes "
                "(gather the owning corpus or enable live lookups)."
            )
        else:
            haystack = _normalize_ws(draft_text)
            checked = 0
            unmatched: List[Tuple[str, str, str]] = []
            for label, entries in parsed_groups:
                for entry_title, entry_body in entries:
                    for quote in _extract_blockquotes(entry_body):
                        checked += 1
                        if _normalize_ws(quote) not in haystack:
                            unmatched.append((label, entry_title, quote[:200]))
            if unmatched:
                warnings.append(
                    f"{len(unmatched)} of {checked} blockquote(s) did not match "
                    f"`{draft_clean}` verbatim."
                )
                quote_lines.append("## Unmatched blockquotes")
                for label, entry_title, quote in unmatched:
                    quote_lines.append(f'- [{label}] **{entry_title}**: "{quote}"')
            else:
                quote_lines.append(
                    f"_Verified {checked} blockquote(s) verbatim against `{draft_clean}`._"
                )

    markdown = "\n".join(md_lines) + "\n"
    counts: Dict[str, Any] = {
        label.lower(): len(entries) for label, entries in parsed_groups
    }
    out = [
        f"Formatted {total} comment(s) for `{draft_clean}` "
        f"(Discuss: {counts['discuss']}, Comments: {counts['comments']}, "
        f"Nits: {counts['nits']}).",
        "",
    ]
    if warnings:
        out.append("## Warnings")
        out += [f"- {w}" for w in warnings]
        out.append("")
    if quote_lines:
        out += quote_lines + [""]
    out += [
        "```markdown",
        markdown.rstrip("\n"),
        "```",
        "",
        f"- **Format:** {_FORMAT_URL}",
        f"- **Validator:** {_VALIDATOR_URL}",
        f"- **CLI:** `ietf-comments -g <owner/repo> {draft_clean}-review.md -a`",
    ]
    return "\n".join(out)


def register(server: "MCPServer") -> None:
    register_tool(
        server,
        "format_ietf_comments",
        tool_format_ietf_comments,
        gated_read("Format IETF comments"),
    )
