#!/usr/bin/env python3
"""Draft, and on request file, a diagram-design bug report or feature request.

Ships inside the skill so an installed agent can report a problem with the
skill itself, after the user has seen the draft:

    python3 <skill-dir>/scripts/report_issue.py bug --title "..." \\
        --area "Export (SVG / PNG)" --what "..." --steps "..." [--log FILE|-]
    python3 <skill-dir>/scripts/report_issue.py feature --title "..." \\
        --show "..." --proposal "..." --scope "Tooling / scripts / CI"

Add --submit to file it with the GitHub CLI (gh). Without gh, or when gh is
not logged in, the script prints a prefilled new-issue link instead.

Every field is scrubbed before it is printed or sent: home paths and other
absolute paths, including folder names that contain spaces, become their file
name, and emails, likely secrets and IPv4 addresses are redacted. A diagram
file contributes only its name, never its contents. Security problems do not
belong here: report them privately through the repository's security advisory
form.
"""

from __future__ import annotations

import argparse
import json
import os
import platform
import re
import shutil
import subprocess
import sys
from collections import Counter
from pathlib import Path
from urllib.parse import urlencode

REPO = "cathrynlavery/diagram-design"
MANIFESTS = (".claude-plugin", ".codex-plugin", ".factory-plugin", ".qoder-plugin")
LOG_LINES = 60
# GitHub serves long query strings, but browsers and proxies start failing near 8 KB.
MAX_URL_LENGTH = 8000
DIAGRAM_SUFFIXES = {
    ".html", ".htm", ".svg", ".drawio", ".mmd", ".mermaid", ".excalidraw", ".puml", ".plantuml", ".pu",
}

# Options copied from .github/ISSUE_TEMPLATE; scripts/test-report-issue.py keeps them equal.
BUG_AREAS = (
    "A diagram example",
    "Style guide / skin / linter",
    "draw.io import",
    "Mermaid import",
    "Excalidraw import",
    "PlantUML import",
    "Export (SVG / PNG)",
    "Documentation",
    "CI / tooling",
    "Other",
)
FEATURE_SCOPES = (
    "New diagram type (reference + 3 examples + gallery)",
    "New or changed primitive",
    "Import grammar support",
    "Tooling / scripts / CI",
    "Documentation only",
    "Not sure yet — help me scope it",
)
# Per kind: template file, title prefix, labels, and (field id, heading) in form order.
KINDS = {
    "bug": {
        "template": "bug_report.yml",
        "prefix": "[Bug]: ",
        "labels": ["bug"],
        "fields": (
            ("area", "Area"),
            ("description", "What happened?"),
            ("repro", "Steps to reproduce"),
            ("environment", "Environment"),
            ("logs", "Relevant output"),
        ),
    },
    "feature": {
        "template": "feature_request.yml",
        "prefix": "[Feature]: ",
        "labels": ["enhancement"],
        "fields": (
            ("problem", "What are you trying to show?"),
            ("proposal", "Proposed solution"),
            ("scope", "Scope"),
        ),
    },
}

TOKEN_RE = re.compile(
    r"gh[pousr]_[A-Za-z0-9]{30,}"
    r"|github_pat_[A-Za-z0-9_]{20,}"
    r"|sk-ant-[A-Za-z0-9_-]{16,}"
    r"|sk-(?:proj-)?[A-Za-z0-9_-]{20,}"
    r"|xox[abposr]-[A-Za-z0-9-]{10,}"
    r"|(?:AKIA|ASIA)[A-Z0-9]{16}"
)
SECRET_KEY = r"(?:api[_-]?key|access[_-]?key|secret|token|password|passwd|authorization)"
# A quoted value is redacted whole, spaces and all, before the unquoted rule below sees it.
QUOTED_ASSIGNMENT_RE = re.compile(rf"(?i)({SECRET_KEY}[\"']?\s*[:=]\s*)([\"'])(?!\[redacted)([^\n]*?)\2")
ASSIGNMENT_RE = re.compile(
    rf"(?i)({SECRET_KEY}[\"']?\s*[:=]\s*[\"']?"
    r"(?:bearer\s+)?|bearer\s+)(?!\[redacted)([^\s\"',;]{6,})"
)
URL_RE = re.compile(r"(https?://[^\s/?#\"'<>()\[\]]+)([^\s\"'<>()\[\]]*)")
# One path or query part of a URL; long ones with letters and digits are access keys or signatures.
URL_PART_RE = re.compile(r"(?<=[/?&=#;])[^/?&=#;]{24,}(?=[/?&=#;]|$)")
EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}")
# A path segment stops at whitespace and shell punctuation. Directory names may
# contain spaces ("/Volumes/My Disk/Acme Corp/plan.html"); a final segment that
# contains spaces is only trusted when it ends in a file extension, so trailing
# prose is not swallowed along with the path. Quoted paths are delimited by
# their quote and keep their whole final name, spaces included.
SEGMENT = r"[^\s/\\'\"`:;,()<>\[\]{}|]+"
SPACED_SEGMENT = rf"{SEGMENT}(?:[ \t]+{SEGMENT})*"
SPACED_FILE = rf"(?:{SEGMENT}[ \t]+)*(?:{SEGMENT})*\.[A-Za-z0-9]{{1,8}}(?![A-Za-z0-9])"
QUOTED_PATH_RE = re.compile(
    r"""(?P<quote>["'`])(?P<path>(?:/|~/|~\\|[A-Za-z]:[\\/]|\\\\)[^"'`\r\n]*?)(?P=quote)"""
)
# Bare-root POSIX paths with spaces: either a plain directory comes before the
# first spaced one, or the path ends in a spaced file name with an extension.
# That keeps prose such as "TCP/IP or UDP/IP" out of the scrubber.
POSIX_SPACED_AFTER_PLAIN_RE = re.compile(
    rf"(?<![\w.~/:\\-])/(?:{SEGMENT}/)+{SPACED_SEGMENT}/(?:{SPACED_SEGMENT}/)*(?:{SPACED_FILE}|{SEGMENT})?"
)
POSIX_SPACED_FIRST_FILE_RE = re.compile(
    rf"(?<![\w.~/:\\-])/(?:{SPACED_SEGMENT}/)+{SPACED_FILE}"
)
POSIX_PATH_RE = re.compile(rf"(?<![\w.~/:\\-])/(?:{SEGMENT}/)+({SEGMENT})?")
TILDE_PATH_RE = re.compile(
    rf"(?<![\w~])~(?=[/\\])(?:[/\\]{SPACED_SEGMENT}(?=[/\\]))*(?:[/\\](?:{SPACED_FILE}|{SEGMENT}))?"
)
UNC_PATH_RE = re.compile(
    rf"\\\\(?={SEGMENT})(?:{SPACED_SEGMENT}\\)*(?:{SPACED_FILE}|{SEGMENT})?"
)
WINDOWS_PATH_RE = re.compile(
    rf"(?<![\w])[A-Za-z]:[\\/](?={SEGMENT})(?:{SPACED_SEGMENT}[\\/])*(?:{SPACED_FILE}|{SEGMENT})?"
)
IPV4_RE = re.compile(r"(?<![\w.])(?:\d{1,3}\.){3}\d{1,3}(?![\w.])")
HEX_RE = re.compile(r"\b[0-9a-fA-F]{32,}\b")
BASE64_RE = re.compile(r"(?<![\w+/])(?=[A-Za-z0-9+/_-]*\d)(?=[A-Za-z0-9+/_-]*[A-Za-z])[A-Za-z0-9+/_-]{40,}={0,2}")
STOPWORDS = {
    "the", "and", "for", "with", "when", "from", "that", "this", "into", "onto", "not", "does",
    "doesn", "can", "cannot", "should", "would", "will", "are", "was", "has", "have", "but",
    "bug", "feature", "add", "support", "diagram", "diagrams", "its", "out", "fails", "error",
}


def scrub(text: str, home: str | None = None, counts: Counter | None = None) -> tuple:
    """Return *text* with private details removed, and a Counter of what went."""
    counts = Counter() if counts is None else counts

    def sub(pattern: re.Pattern, kind: str, replacement, value: str) -> str:
        def replace(match: re.Match) -> str:
            new = replacement(match) if callable(replacement) else replacement
            if new != match.group(0):
                counts[kind] += 1
            return new

        return pattern.sub(replace, value)

    text = sub(TOKEN_RE, "token", "[redacted-token]", text)
    text = sub(QUOTED_ASSIGNMENT_RE, "token", lambda m: f"{m.group(1)}{m.group(2)}[redacted-token]{m.group(2)}", text)
    text = sub(URL_RE, "token", lambda m: m.group(1) + URL_PART_RE.sub(url_part, m.group(2)), text)
    text = sub(ASSIGNMENT_RE, "token", lambda m: m.group(1) + "[redacted-token]", text)
    text = sub(EMAIL_RE, "email", "[redacted-email]", text)
    home = os.path.expanduser("~") if home is None else home
    home_prefix = home.rstrip("/\\")

    def home_like(value: str) -> bool:
        if home_prefix and home_prefix not in ("/", "~") and value.startswith(home_prefix):
            return True
        return value.startswith(("~/", "~\\"))

    def path_name(value: str) -> str:
        parts = [part for part in re.split(r"[/\\]", value.rstrip("/\\")) if part]
        return parts[-1] if parts else ""

    def quoted_path(match: re.Match) -> str:
        path = match.group("path")
        if home_prefix and home_prefix not in ("/", "~") and path.rstrip("/\\") == home_prefix:
            counts["home path"] += 1
            return f"{match.group('quote')}~{match.group('quote')}"
        name = path_name(path)
        if not name or name == path:
            return match.group(0)
        counts["home path" if home_like(path) else "path"] += 1
        return f"{match.group('quote')}{name}{match.group('quote')}"

    def replace_paths(pattern: re.Pattern, value: str) -> str:
        def replace(match: re.Match) -> str:
            path = match.group(0)
            if home_prefix and home_prefix not in ("/", "~") and path.rstrip("/\\") == home_prefix:
                counts["home path"] += 1
                return "~"
            name = path_name(path) or "[path]"
            if name == path:
                return path
            counts["home path" if home_like(path) else "path"] += 1
            return name

        return pattern.sub(replace, value)

    # Quoted paths are delimited, so a final name with spaces is unambiguous.
    text = QUOTED_PATH_RE.sub(quoted_path, text)
    # Folder names under home can name clients or projects, so a home path keeps only its file name.
    if home_prefix and home_prefix not in ("/", "~"):
        home_re = re.compile(
            r"(?<![A-Za-z]:)(?<![\\/])"
            + re.escape(home_prefix)
            + rf"(?=[/\\]|\b|$)(?:[/\\]{SPACED_SEGMENT}(?=[/\\]))*(?:[/\\](?:{SPACED_FILE}|{SEGMENT}))?"
        )

        def home_path(match: re.Match) -> str:
            path = match.group(0)
            if not path[len(home_prefix):].strip("/\\"):
                return "~"
            return path_name(path) or "~"

        text = sub(home_re, "home path", home_path, text)
    text = replace_paths(TILDE_PATH_RE, text)
    text = replace_paths(WINDOWS_PATH_RE, text)
    text = replace_paths(UNC_PATH_RE, text)
    text = replace_paths(POSIX_SPACED_AFTER_PLAIN_RE, text)
    text = replace_paths(POSIX_SPACED_FIRST_FILE_RE, text)
    text = replace_paths(POSIX_PATH_RE, text)
    text = sub(
        IPV4_RE,
        "ip",
        lambda m: "[redacted-ip]" if all(int(part) <= 255 for part in m.group(0).split(".")) else m.group(0),
        text,
    )
    text = sub(HEX_RE, "token", "[redacted-token]", text)
    text = sub(BASE64_RE, "token", lambda m: m.group(0) if in_url(m) else "[redacted-token]", text)
    return text, counts


def url_part(match: re.Match) -> str:
    part = match.group(0)
    has_letter = any(c.isalpha() for c in part)
    has_digit = any(c.isdigit() for c in part)
    return "[redacted-token]" if has_letter and has_digit else part


def in_url(match: re.Match) -> bool:
    """True when the match sits in a URL path, which the base64 rule would otherwise eat."""
    word_start = max(match.string.rfind(c, 0, match.start()) for c in " \t\r\n\"'(<[") + 1
    return "://" in match.string[word_start:match.start()]


def skill_version(start: Path | None = None) -> str:
    """Version from the nearest diagram-design plugin manifest above *start*."""
    start = Path(__file__).resolve().parent if start is None else Path(start).resolve()
    for directory in (start, *start.parents):
        for manifest_dir in MANIFESTS:
            manifest = directory / manifest_dir / "plugin.json"
            try:
                data = json.loads(manifest.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            if isinstance(data, dict) and data.get("name") == "diagram-design" and data.get("version"):
                return str(data["version"])
    return "unknown"


def environment(host: str | None, version: str | None) -> str:
    system = platform.system()
    if system == "Darwin" and platform.mac_ver()[0]:
        os_name = f"macOS {platform.mac_ver()[0]}"
    else:
        os_name = f"{system} {platform.release()}".strip()
    parts = [
        f"diagram-design {version or skill_version()}",
        os_name,
        f"Python {platform.python_version()}",
    ]
    if host:
        parts.append(host)
    return ", ".join(parts)


def build_draft(
    kind: str,
    title: str,
    fields: dict,
    host: str | None = None,
    log: str | None = None,
    diagram_file: str | None = None,
    home: str | None = None,
    version: str | None = None,
) -> dict:
    """Build a scrubbed draft: title, labels, template, field values and body."""
    spec = KINDS[kind]
    if kind == "bug" and fields.get("area") not in BUG_AREAS:
        raise ValueError(f"area must be one of: {', '.join(BUG_AREAS)}")
    if kind == "feature" and fields.get("scope") not in FEATURE_SCOPES:
        raise ValueError(f"scope must be one of: {', '.join(FEATURE_SCOPES)}")
    counts: Counter = Counter()
    values = {key: scrub(str(value).strip(), home, counts)[0] for key, value in fields.items() if value}
    if diagram_file:
        name = scrub(Path(diagram_file).name, home, counts)[0]
        note = f"Diagram file: `{name}` (contents not included)"
        key = "repro" if kind == "bug" else "problem"
        values[key] = f"{values.get(key, '')}\n\n{note}".strip()
    if kind == "bug":
        values["environment"] = scrub(environment(host, version), home, counts)[0]
    if kind == "bug" and log and log.strip():
        tail = "\n".join(log.rstrip().splitlines()[-LOG_LINES:])
        values["logs"] = scrub(tail, home, counts)[0]
    summary = scrub(title.strip(), home, counts)[0]
    if summary.startswith(spec["prefix"]):
        summary = summary[len(spec["prefix"]):]
    sections = []
    for field_id, heading in spec["fields"]:
        value = values.get(field_id)
        if not value:
            continue
        if field_id == "logs":
            fence = "```"
            while fence in value:
                fence += "`"
            value = f"{fence}text\n{value}\n{fence}"
        sections.append(f"### {heading}\n\n{value}")
    return {
        "kind": kind,
        "title": spec["prefix"] + summary,
        "labels": list(spec["labels"]),
        "template": spec["template"],
        "fields": values,
        "body": "\n\n".join(sections) + "\n",
        "scrubbed": counts,
    }


def keywords(title: str) -> list:
    title = re.sub(r"^\[(?:bug|feature)\]:\s*", "", title, flags=re.IGNORECASE)
    words = []
    for word in re.findall(r"[A-Za-z0-9][A-Za-z0-9_.-]*[A-Za-z0-9]", title.lower()):
        if len(word) >= 3 and word not in STOPWORDS and word not in words:
            words.append(word)
    return words[:6]


class _CliStdin:
    """Decode CLI stdin as strict UTF-8, falling back to the original codepage."""

    def __init__(self, stream) -> None:
        self._stream = stream

    def read(self) -> str:
        raw = self._stream.buffer.read()
        try:
            text = raw.decode("utf-8", errors="strict")
        except UnicodeDecodeError:
            text = raw.decode(getattr(self._stream, "encoding", None) or "utf-8", errors="replace")
        return text.replace("\r\n", "\n").replace("\r", "\n")

    def __getattr__(self, name: str):
        return getattr(self._stream, name)


def _configure_stdio_utf8() -> None:
    """Use UTF-8 for CLI stdio even when Windows selects a legacy codepage."""
    for stream, errors in (
        (sys.stdout, "strict"),
        (sys.stderr, "replace"),
    ):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is not None:
            reconfigure(encoding="utf-8", errors=errors)
    if getattr(sys.stdin, "buffer", None) is not None:
        sys.stdin = _CliStdin(sys.stdin)


def gh_ready() -> str | None:
    """None when gh is installed and logged in, else the reason it can't be used."""
    if not shutil.which("gh"):
        return "gh is not installed"
    result = subprocess.run(
        ["gh", "auth", "status"],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    if result.returncode != 0:
        return "gh is not logged in"
    return None


def find_duplicates(title: str) -> list | None:
    """Open issues sharing a title key word with *title*; None when gh is unavailable."""
    words = keywords(title)
    if not words or not shutil.which("gh"):
        return None
    result = subprocess.run(
        [
            "gh", "issue", "list", "--repo", REPO, "--state", "open",
            "--search", " OR ".join(words) + " in:title",
            "--json", "number,title,url", "--limit", "30",
        ],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    if result.returncode != 0:
        return None
    try:
        issues = json.loads(result.stdout or "[]")
    except ValueError:
        return None
    ranked = []
    for issue in issues:
        title_words = set(keywords(str(issue.get("title", ""))))
        overlap = len(title_words.intersection(words))
        if overlap:
            ranked.append((overlap, issue))
    ranked.sort(key=lambda pair: (-pair[0], pair[1].get("number", 0)))
    return [issue for _, issue in ranked[:5]]


def prefill_url(draft: dict) -> str:
    """A new-issue link that fills the form by field id, kept under MAX_URL_LENGTH."""
    base = f"https://github.com/{REPO}/issues/new?"
    params = {"template": draft["template"], "title": draft["title"], "labels": ",".join(draft["labels"])}
    params.update(draft["fields"])
    marker = "\n...(truncated)"
    trimmable = [key for key in params if key not in ("template", "labels")]
    while len(base + urlencode(params)) > MAX_URL_LENGTH:
        key = max(trimmable, key=lambda name: len(params[name]))
        value = params[key][: -len(marker)] if params[key].endswith(marker) else params[key]
        overshoot = len(base + urlencode(params)) - MAX_URL_LENGTH
        keep = max(0, len(value) - overshoot - len(marker))
        if keep == 0 and not value:
            break
        params[key] = value[:keep] + marker
    return base + urlencode(params)


def submit(draft: dict) -> int:
    reason = gh_ready()
    if reason:
        print(f"Not filed: {reason}. Open this prefilled link to file it:")
        print(prefill_url(draft))
        return 2
    argv = ["gh", "issue", "create", "--repo", REPO, "--title", draft["title"], "--body", draft["body"]]
    for label in draft["labels"]:
        argv += ["--label", label]
    result = subprocess.run(
        argv,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    if result.returncode != 0:
        print(f"Not filed: gh issue create failed: {scrub(result.stderr.strip())[0]}")
        print("Open this prefilled link to file it:")
        print(prefill_url(draft))
        return 1
    print(f"Filed: {result.stdout.strip()}")
    return 0


def print_draft(draft: dict, *, check_duplicates: bool) -> None:
    print(f"Title: {draft['title']}")
    print(f"Labels: {', '.join(draft['labels'])}")
    print("Body:")
    print(draft["body"])
    scrubbed = ", ".join(f"{count} {kind}" for kind, count in sorted(draft["scrubbed"].items()))
    print(f"Scrubbed: {scrubbed or 'nothing'}")
    if not check_duplicates:
        print("Duplicate check skipped. Use --check-duplicates with gh to search GitHub.")
        return
    if not keywords(draft["title"]):
        print("Duplicate check skipped. Add a descriptive word to the title.")
        return
    duplicates = find_duplicates(draft["title"])
    if duplicates is None:
        print("Duplicate search failed. Check that gh is installed and signed in with gh auth status.")
    elif duplicates:
        print("Possible duplicates (comment on one of these instead if it is the same problem):")
        for issue in duplicates:
            print(f"  #{issue.get('number')} {issue.get('title')} {issue.get('url')}")
    else:
        print("Possible duplicates: none found among open issues.")


def read_log(source: str | None) -> str | None:
    if not source:
        return None
    if source == "-":
        return sys.stdin.read()
    path = Path(source)
    if path.suffix.lower() in DIAGRAM_SUFFIXES:
        raise ValueError(f"{path.name} looks like a diagram file; pass it with --file so only its name is sent")
    return path.read_text(encoding="utf-8", errors="replace")


def main(argv: list | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    kinds = parser.add_subparsers(dest="kind", required=True)
    for kind, help_text in (("bug", "the skill misbehaved"), ("feature", "the skill can't do something yet")):
        sub = kinds.add_parser(kind, help=help_text)
        sub.add_argument("--title", required=True, help="one-line summary, without the [Bug]/[Feature] prefix")
        if kind == "bug":
            sub.add_argument("--area", required=True, choices=BUG_AREAS)
            sub.add_argument("--what", required=True, help="what happened, and what you expected")
            sub.add_argument("--steps", required=True, help="steps to reproduce")
            sub.add_argument("--log", help="error output file, or - for stdin (last 60 lines kept)")
            sub.add_argument("--host", help="agent host, for example Claude Code or Codex")
        else:
            sub.add_argument("--show", required=True, help="what are you trying to show?")
            sub.add_argument("--proposal", default="", help="proposed solution")
            sub.add_argument("--scope", required=True, choices=FEATURE_SCOPES)
        sub.add_argument("--file", help="diagram file involved; only its name is included")
        sub.add_argument("--check-duplicates", action="store_true", help="search GitHub using words from the scrubbed title")
        sub.add_argument("--submit", action="store_true", help="file it with gh instead of only printing the draft")
    args = parser.parse_args(argv)

    if args.kind == "bug":
        fields = {"area": args.area, "description": args.what, "repro": args.steps}
    else:
        fields = {"problem": args.show, "proposal": args.proposal, "scope": args.scope}
    try:
        log = read_log(getattr(args, "log", None))
        draft = build_draft(args.kind, args.title, fields, host=getattr(args, "host", None), log=log, diagram_file=args.file)
    except (OSError, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    print_draft(draft, check_duplicates=args.check_duplicates)
    if args.submit:
        print()
        return submit(draft)
    return 0


if __name__ == "__main__":
    _configure_stdio_utf8()
    sys.exit(main())
