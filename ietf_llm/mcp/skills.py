"""Bundled IETF skills: `read_skill` tool, MCP resources, and MCP prompts.

Serves every file under `ietf_llm/data/skills/` (the vendored `ietf-reviewing`,
`ietf-http`, `ietf-interpreting`, `ietf-contributing`, `ietf-new-work` skills
and their reference RFCs/guides) over three MCP surfaces:
- `read_skill(path?, start_line?, max_lines?)` tool (paginated, bounded at 24k chars)
- MCP resources (`ietf-skill:///<path>`)
- MCP prompts (one prompt per `*/SKILL.md`, plus `ietf-comments`)
"""

from __future__ import annotations

from collections.abc import Callable
from importlib import resources
from typing import TYPE_CHECKING, Dict, List, Optional

from .annotations import offline_read
from .drafts import MAX_WINDOW_CHARS
from .wire import register_tool

if TYPE_CHECKING:
    from mcp.server.mcpserver import MCPServer  # pragma: no cover

_DEFAULT_MAX_LINES = 250
_MAX_LINES_CAP = 500


def _iter_skill_files() -> Dict[str, str]:
    """Return `{relpath: text}` for every bundled file under `data/skills/`."""
    out: Dict[str, str] = {}
    root = resources.files("ietf_llm").joinpath("data/skills")

    def _walk(node: object, prefix: str) -> None:
        iterdir = getattr(node, "iterdir", None)
        if iterdir is None:
            return
        for child in sorted(iterdir(), key=lambda p: getattr(p, "name", "")):
            name = str(getattr(child, "name", ""))
            if not name or name.startswith(".") or name == "VENDORED.md":
                continue
            rel = f"{prefix}/{name}" if prefix else name
            if getattr(child, "is_dir", lambda: False)():
                _walk(child, rel)
            elif getattr(child, "is_file", lambda: False)():
                try:
                    out[rel] = child.read_text(encoding="utf-8")
                except OSError:
                    continue

    try:
        _walk(root, "")
    except (FileNotFoundError, OSError):
        return {}
    return out


_SKILL_CACHE: Optional[Dict[str, str]] = None


def skill_files() -> Dict[str, str]:
    """Cached map of `{relpath: content}` for all vendored skills/references."""
    global _SKILL_CACHE  # noqa: PLW0603
    if _SKILL_CACHE is None:
        _SKILL_CACHE = _iter_skill_files()
    return _SKILL_CACHE


def _window_skill(path: str, text: str, start_line: int, max_lines: int) -> str:
    lines = text.splitlines()
    total = len(lines)
    start = max(1, start_line)
    count = max(1, min(_MAX_LINES_CAP, max_lines))
    end = min(total, start - 1 + count)
    chosen: List[str] = []
    chars = 0
    actual_end = start - 1
    for idx in range(start - 1, end):
        ln = lines[idx]
        if chosen and chars + len(ln) + 1 > MAX_WINDOW_CHARS - 400:
            break
        chosen.append(ln)
        chars += len(ln) + 1
        actual_end = idx + 1
    body = "\n".join(chosen)
    if start > 1 or actual_end < total:
        banner = (
            f"**PARTIAL READ — `{path}` lines {start}–{actual_end} of {total}.** "
            f'Continue with `read_skill(path="{path}", start_line={actual_end + 1})`.'
        )
        return f"{banner}\n\n{body}\n\n{banner}"
    return body


def tool_read_skill(
    path: str = "",
    start_line: Optional[int] = None,
    max_lines: Optional[int] = None,
) -> str:
    """Read a bundled IETF skill or reference file by relative path (supports
    `start_line`/`max_lines` pagination for large files). Omit `path` to list
    all bundled skill and reference paths."""
    files = skill_files()
    rel = (path or "").strip().lstrip("/")
    if not rel:
        if not files:
            return "(no bundled skills found in this installation)"
        return "\n".join(
            [
                "# Bundled IETF skills and references",
                "",
                *(f"- `{p}`" for p in sorted(files)),
                "",
                '_Read one with `read_skill(path="ietf-reviewing/SKILL.md")`._',
            ]
        )
    text = files.get(rel)
    if text is None:
        return (
            f"Unknown skill path '{rel}'. Call `read_skill()` with no path to "
            "list available bundled skills and references."
        )
    if start_line is not None or max_lines is not None or len(text) > MAX_WINDOW_CHARS:
        return _window_skill(
            rel,
            text,
            start_line if start_line is not None else 1,
            max_lines if max_lines is not None else _DEFAULT_MAX_LINES,
        )
    return text


_IETF_COMMENTS_PROMPT = "\n\n".join(
    [
        "Before writing a review, read `read_skill(path='ietf-reviewing/SKILL.md')` "
        "and `read_ietf_participation_norms()`.",
        "Keep every point concise, direct, and actionable (state what the document "
        "says, why it matters, and what change or decision is needed; reference "
        "relevant RFCs/sections).",
        "Format the final review with `format_ietf_comments` (with "
        "`verify_quotes=True` when quoting the draft) so it conforms to "
        "https://github.com/mnot/ietf-comments/blob/main/format.md (`## Discuss`, "
        "`## Comments`, `## Nits`).",
    ]
)


def register(server: "MCPServer") -> None:
    register_tool(
        server, "read_skill", tool_read_skill, offline_read("Read bundled skill")
    )


def register_resources_and_prompts(server: "MCPServer") -> None:
    """Register bundled skills as MCP resources (`ietf-skill:///...`) and
    prompts (`ietf-reviewing`, `ietf-http`, …, plus `ietf-comments`)."""
    files = skill_files()
    for rel, text in sorted(files.items()):
        mime = "text/markdown" if rel.endswith(".md") else "text/plain"

        def _make_resource(content: str) -> Callable[[], str]:
            def _read() -> str:
                return content

            return _read

        server.resource(
            f"ietf-skill:///{rel}",
            name=rel,
            description=f"Bundled IETF skill/reference: {rel}",
            mime_type=mime,
        )(_make_resource(text))

        if rel.endswith("/SKILL.md"):
            skill_name = rel.split("/", 1)[0]

            def _make_prompt(content: str) -> Callable[[], str]:
                def _prompt() -> str:
                    return content

                return _prompt

            server.prompt(
                name=skill_name,
                description=f"Use the {skill_name} skill",
            )(_make_prompt(text))

    @server.prompt(
        name="ietf-comments",
        description=(
            "Review an Internet-Draft and emit Discuss/Comments/Nits in "
            "mnot/ietf-comments Markdown format"
        ),
    )
    def _ietf_comments_prompt() -> str:
        return _IETF_COMMENTS_PROMPT
