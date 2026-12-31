#!/usr/bin/env python3
"""Tests for the packaged issue drafter (report_issue.py).

No network: every gh call goes through a fake ``subprocess.run`` and a fake
``shutil.which``, so nothing here can list or file a real issue.
"""

from __future__ import annotations

import contextlib
import importlib.util
import io
import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

ROOT = Path(__file__).resolve().parent.parent
REPORT_ISSUE = ROOT / "skills/diagram-design/scripts/report_issue.py"
TEMPLATES = ROOT / ".github/ISSUE_TEMPLATE"
REPO = "cathrynlavery/diagram-design"

HOME = "/Users/alice"
EMAIL = "alice.smith@example.com"
GITHUB_TOKEN = "ghp_" + "A1b2C3d4E5f6G7h8I9j0K1l2M3n4O5p6Q7r8"
TOKENS = {
    "github": GITHUB_TOKEN,
    "github fine-grained": "github_pat_11ABCDEFG0123456789_abcdefghijklmnopqrstuv",
    "anthropic": "sk-ant-api03-Zx9Yw8Vu7Ts6Rq5Po4Nm3Lk2Ji1Hg0Fe",
    "openai": "sk-proj-Ab12Cd34Ef56Gh78Ij90Kl12Mn34",
    "slack": "xoxb-1234567890-0987654321-AbCdEfGhIjKl",
    "aws": "AKIAIOSFODNN7EXAMPLE",
    "long hex": "9f86d081884c7d659a2feaa0c55ad015a3bf4f1b",
    "base64 run": "dGhpcyBpcyBhIHNlY3JldCB2YWx1ZSBmb3IgdGVzdGluZzEyMw==",
    "assignment": "password=hunter2hunter2",
}
SENTINEL = "SECRET-DIAGRAM-BODY-7731"


def load_module():
    spec = importlib.util.spec_from_file_location("report_issue", REPORT_ISSUE)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def template_fields(name: str) -> dict:
    """Map each field id in an issue form to its label and dropdown options."""
    fields: dict = {}
    current = None
    in_options = False
    for line in (TEMPLATES / name).read_text(encoding="utf-8").splitlines():
        stripped = line.strip()
        match = re.match(r"id:\s*(\S+)", stripped)
        if match:
            current = match.group(1)
            fields[current] = {"label": None, "options": []}
            in_options = False
            continue
        if current is None:
            continue
        match = re.match(r"label:\s*(.+)", stripped)
        if match and fields[current]["label"] is None:
            fields[current]["label"] = match.group(1).strip().strip('"')
            continue
        if stripped == "options:":
            in_options = True
            continue
        if in_options and stripped.startswith("- ") and "label:" not in stripped:
            fields[current]["options"].append(stripped[2:].strip().strip('"'))
        elif in_options and not stripped.startswith("- "):
            in_options = False
    return fields


def template_meta(name: str) -> tuple:
    text = (TEMPLATES / name).read_text(encoding="utf-8")
    title = re.search(r'^title:\s*"(.*)"', text, re.MULTILINE).group(1)
    labels = re.findall(r'"([^"]+)"', re.search(r"^labels:\s*\[(.*)\]", text, re.MULTILINE).group(1))
    return title, labels


class FakeGh:
    """Stand-in for subprocess.run that records every gh argv."""

    def __init__(self, auth_ok: bool = True, issues: list | None = None, create_rc: int = 0):
        self.calls: list = []
        self.kwargs: list = []
        self.auth_ok = auth_ok
        self.issues = issues or []
        self.create_rc = create_rc

    def __call__(self, argv, **kwargs):
        self.calls.append(list(argv))
        self.kwargs.append(dict(kwargs))
        if argv[:3] == ["gh", "auth", "status"]:
            return subprocess.CompletedProcess(argv, 0 if self.auth_ok else 1, "", "not logged in")
        if argv[:3] == ["gh", "issue", "list"]:
            return subprocess.CompletedProcess(argv, 0, json.dumps(self.issues), "")
        if argv[:3] == ["gh", "issue", "create"]:
            out = f"https://github.com/{REPO}/issues/999\n" if self.create_rc == 0 else ""
            return subprocess.CompletedProcess(argv, self.create_rc, out, "boom")
        raise AssertionError(f"unexpected command {argv}")

    def created(self) -> list:
        return [call for call in self.calls if call[:3] == ["gh", "issue", "create"]]


def main() -> int:
    failures: list[str] = []

    def check(label: str, condition: bool, detail: str = "") -> None:
        if condition:
            print(f"OK: {label}")
        else:
            failures.append(f"{label}{': ' + detail if detail else ''}")

    module = load_module()

    @contextlib.contextmanager
    def fake_gh(gh: FakeGh | None):
        """Patch gh lookups; None means gh is not installed."""
        saved_run, saved_which = module.subprocess.run, module.shutil.which
        module.subprocess.run = gh if gh is not None else FakeGh()
        module.shutil.which = lambda name: "/usr/local/bin/gh" if gh is not None and name == "gh" else None
        try:
            yield
        finally:
            module.subprocess.run, module.shutil.which = saved_run, saved_which

    # --- Scrubbing, one kind at a time.
    text, counts = module.scrub(f"open {HOME}/clients/plan.html now", home=HOME)
    check("home path keeps only its file name", text == "open plan.html now" and counts["home path"] == 1, repr((text, counts)))
    text, counts = module.scrub(f"cd {HOME} first", home=HOME)
    check("bare home directory becomes ~", text == "cd ~ first" and counts["home path"] == 1, repr((text, counts)))
    text, counts = module.scrub("see ~/clients/acme/plan.html", home=HOME)
    check("typed ~ path keeps only its file name", text == "see plan.html" and counts["home path"] == 1, repr((text, counts)))

    text, counts = module.scrub('{"password": "correct horse battery staple"}', home=HOME)
    check("quoted password is redacted whole", "horse" not in text and "staple" not in text and counts["token"] == 1, repr((text, counts)))
    text, counts = module.scrub("token='ab cd'", home=HOME)
    check("short quoted secret is redacted", "ab cd" not in text and counts["token"] == 1, repr((text, counts)))
    text, counts = module.scrub("get https://example.com/download/Ab12Cd34Ef56Gh78Ij90Kl12Mn34Op56Qr78St90 now", home=HOME)
    check("secret in a URL path is redacted, host kept", "Ab12Cd34" not in text and "https://example.com/download/" in text, repr((text, counts)))
    text, counts = module.scrub("see https://example.com/x?sig=9f8e7d6c5b4a39281706aBcDeFgHiJkL&v=2", home=HOME)
    check("secret in a URL query is redacted", "9f8e7d6c" not in text and "v=2" in text, repr((text, counts)))
    text, counts = module.scrub("docs at https://github.com/cathrynlavery/diagram-design/blob/main/skills/diagram-design/SKILL.md", home=HOME)
    check("ordinary URL survives", text == "docs at https://github.com/cathrynlavery/diagram-design/blob/main/skills/diagram-design/SKILL.md", repr((text, counts)))
    text, counts = module.scrub(r"open \\server\ConfidentialClient\plan.html", home=HOME)
    check("Windows network path keeps only its file name", text == "open plan.html" and counts["path"] == 1, repr((text, counts)))
    text, counts = module.scrub('File "/opt/tools/lib/render.py", line 3', home=HOME)
    check("other absolute path becomes its file name", text == 'File "render.py", line 3' and counts["path"] == 1, repr((text, counts)))

    text, counts = module.scrub(r"saved D:\work\acme\plan.html", home=HOME)
    check("Windows absolute path becomes its file name", text == "saved plan.html" and counts["path"] == 1, repr((text, counts)))

    # Paths with spaces: intermediate folders must not survive, quoted or not.
    text, counts = module.scrub('File "/Volumes/My Disk/clients/Acme Corp/plan.html", line 12', home=HOME)
    check(
        "quoted POSIX path with spaces keeps only its file name",
        text == 'File "plan.html", line 12' and counts["path"] == 1,
        repr((text, counts)),
    )
    text, counts = module.scrub("open /Volumes/My Disk/clients/Acme Corp/plan.html now", home=HOME)
    check(
        "unquoted POSIX path with spaced folders keeps only its file name",
        text == "open plan.html now" and counts["path"] == 1,
        repr((text, counts)),
    )
    text, counts = module.scrub('wrote "/Users/alice/My Drive/Q3 Report final.pdf" ok', home=HOME)
    check(
        "quoted home path keeps its spaced file name, not its folders",
        text == 'wrote "Q3 Report final.pdf" ok' and counts["home path"] == 1,
        repr((text, counts)),
    )
    text, counts = module.scrub(r"saved C:\Users\alice\My Documents\Acme Corp\plan.html", home=HOME)
    check(
        "Windows path with spaced folders keeps only its file name",
        text == "saved plan.html" and counts["path"] == 1,
        repr((text, counts)),
    )
    text, counts = module.scrub("check C:/Users/alice/My Docs/plan.html", home=HOME)
    check(
        "forward-slash Windows path with spaces keeps only its file name",
        text == "check plan.html" and counts["path"] == 1,
        repr((text, counts)),
    )
    text, counts = module.scrub(r"open \\server\Shared Folder\Acme Corp\plan.html", home=HOME)
    check(
        "UNC path with spaced folders keeps only its file name",
        text == "open plan.html" and counts["path"] == 1,
        repr((text, counts)),
    )
    text, counts = module.scrub("see ~/My Projects/client work/plan.html", home=HOME)
    check(
        "typed ~ path with spaces keeps only its file name",
        text == "see plan.html" and counts["home path"] == 1,
        repr((text, counts)),
    )
    spaced_home = "/Users/John Smith"
    text, counts = module.scrub(
        f"open {spaced_home}/My Documents/Acme Corp/plan.html", home=spaced_home
    )
    check(
        "home directory with spaces scrubs nested folders",
        text == "open plan.html" and counts["home path"] == 1,
        repr((text, counts)),
    )
    text, counts = module.scrub(f"cd {spaced_home} first", home=spaced_home)
    check("bare home with spaces becomes ~", text == "cd ~ first" and counts["home path"] == 1, repr((text, counts)))
    windows_home = r"C:\Users\John Smith"
    text, counts = module.scrub(rf"cd {windows_home}", home=windows_home)
    check("bare Windows home with spaces becomes ~", text == "cd ~" and counts["home path"] == 1, repr((text, counts)))
    text, counts = module.scrub(
        rf"open {windows_home}\My Documents\Acme Corp\plan.html", home=windows_home
    )
    check(
        "Windows home with spaces scrubs nested folders",
        text == "open plan.html" and counts["home path"] == 1,
        repr((text, counts)),
    )
    text, counts = module.scrub("use TCP/IP or UDP/IP protocols", home=HOME)
    check("slash-separated prose is not mistaken for a path", text == "use TCP/IP or UDP/IP protocols" and not counts, repr((text, counts)))
    text, counts = module.scrub('quoted "and/or" stays', home=HOME)
    check("quoted prose with a slash survives", text == 'quoted "and/or" stays' and not counts, repr((text, counts)))

    url = f"https://github.com/{REPO}/issues/12"
    text, counts = module.scrub(f"see {url}", home=HOME)
    check("URLs are not treated as paths", text == f"see {url}" and not counts, repr((text, counts)))

    text, counts = module.scrub(f"mail {EMAIL} please", home=HOME)
    check("email is redacted", EMAIL not in text and "alice.smith" not in text and counts["email"] == 1, repr((text, counts)))

    for kind, token in TOKENS.items():
        text, counts = module.scrub(f"key: {token} end", home=HOME)
        secret = token.split("=", 1)[1] if kind == "assignment" else token
        check(f"{kind} token is redacted", secret not in text and counts["token"] >= 1, repr((text, counts)))

    text, counts = module.scrub("server 192.168.10.20 refused", home=HOME)
    check("IPv4 address is redacted", "192.168.10.20" not in text and counts["ip"] == 1, repr((text, counts)))

    text, counts = module.scrub("Python 3.12.1 on Darwin, skill 2.6.190, drawio_extract.py", home=HOME)
    check("version numbers and file names survive", text == "Python 3.12.1 on Darwin, skill 2.6.190, drawio_extract.py" and not counts, repr((text, counts)))

    # --- Bug and feature drafts carry the template's title prefix, labels and headings.
    bug_fields = template_fields("bug_report.yml")
    bug_prefix, bug_labels = template_meta("bug_report.yml")
    check("script area options match the bug template", list(module.BUG_AREAS) == bug_fields["area"]["options"], repr(module.BUG_AREAS))

    draft = module.build_draft(
        "bug",
        f"export_png.py crashes on {HOME}/x/dark.html",
        {"area": "Export (SVG / PNG)", "description": f"It crashed. Mail {EMAIL}.", "repro": "1. Run export_png.py"},
        host="Claude Code",
        log=f"Traceback\n  File \"{HOME}/skill/scripts/export_png.py\", line 9\nToken {GITHUB_TOKEN}\n",
        home=HOME,
        version="9.9.9",
    )
    check("bug title has the template prefix", draft["title"].startswith(bug_prefix) and draft["title"].count(bug_prefix) == 1, draft["title"])
    check("bug title is scrubbed", HOME not in draft["title"], draft["title"])
    check("bug labels match the template", draft["labels"] == bug_labels, repr(draft["labels"]))
    check("bug uses the bug template", draft["template"] == "bug_report.yml", draft["template"])
    for field_id in ("area", "description", "repro", "environment", "logs"):
        heading = f"### {bug_fields[field_id]['label']}"
        check(f"bug body has heading {heading!r}", heading in draft["body"], draft["body"])
    check("bug environment has version, Python and host", "9.9.9" in draft["fields"]["environment"] and f"Python {sys.version_info.major}.{sys.version_info.minor}" in draft["fields"]["environment"] and "Claude Code" in draft["fields"]["environment"], draft["fields"]["environment"])
    for secret in (HOME, EMAIL, GITHUB_TOKEN):
        check(f"bug body leaks nothing ({secret[:8]}...)", secret not in draft["body"])
    check("bug draft reports what was scrubbed", draft["scrubbed"]["home path"] >= 2 and draft["scrubbed"]["email"] == 1 and draft["scrubbed"]["token"] == 1, repr(draft["scrubbed"]))

    try:
        module.build_draft("bug", "x", {"area": "Not an area", "description": "d", "repro": "r"}, home=HOME, version="1")
        check("unknown bug area is rejected", False)
    except ValueError:
        check("unknown bug area is rejected", True)

    feature_fields = template_fields("feature_request.yml")
    feature_prefix, feature_labels = template_meta("feature_request.yml")
    check("script scope options match the feature template", list(module.FEATURE_SCOPES) == feature_fields["scope"]["options"], repr(module.FEATURE_SCOPES))
    feature = module.build_draft(
        "feature",
        "Show retry loops in sequence diagrams",
        {"problem": "A retry loop.", "proposal": "A loop fragment.", "scope": "New or changed primitive"},
        home=HOME,
        version="9.9.9",
    )
    check("feature title has the template prefix", feature["title"].startswith(feature_prefix), feature["title"])
    check("feature labels match the template", feature["labels"] == feature_labels, repr(feature["labels"]))
    check("feature uses the feature template", feature["template"] == "feature_request.yml", feature["template"])
    for field_id in ("problem", "proposal", "scope"):
        heading = f"### {feature_fields[field_id]['label']}"
        check(f"feature body has heading {heading!r}", heading in feature["body"], feature["body"])
    labels = {field["label"] for field in feature_fields.values()}
    extra = [h for h in re.findall(r"^### (.+)$", feature["body"], re.MULTILINE) if h not in labels]
    check("feature body has no heading the feature form lacks", not extra, repr(extra))

    # --- Error text keeps only the last 60 lines.
    long_log = "\n".join(f"line-{n:03d}" for n in range(100))
    tail = module.build_draft("bug", "t", {"area": "Other", "description": "d", "repro": "r"}, log=long_log, home=HOME, version="1")
    check("log keeps the last 60 lines", "line-040" in tail["body"] and "line-099" in tail["body"] and "line-039" not in tail["body"])

    # --- Version lookup walks up to the nearest diagram-design manifest.
    with tempfile.TemporaryDirectory() as scratch:
        root = Path(scratch)
        scripts = root / "plugin/skills/diagram-design/scripts"
        scripts.mkdir(parents=True)
        check("no manifest gives 'unknown'", module.skill_version(scripts) == "unknown", module.skill_version(scripts))
        (root / "plugin/.codex-plugin").mkdir()
        (root / "plugin/.codex-plugin/plugin.json").write_text(json.dumps({"name": "other-plugin", "version": "5.5.5"}), encoding="utf-8")
        check("another plugin's manifest is ignored", module.skill_version(scripts) == "unknown", module.skill_version(scripts))
        (root / "plugin/.claude-plugin").mkdir()
        (root / "plugin/.claude-plugin/plugin.json").write_text(json.dumps({"name": "diagram-design", "version": "7.8.9"}), encoding="utf-8")
        check("nearest manifest version is used", module.skill_version(scripts) == "7.8.9", module.skill_version(scripts))
    repo_version = json.loads((ROOT / ".claude-plugin/plugin.json").read_text(encoding="utf-8"))["version"]
    check("default lookup finds this checkout's version", module.skill_version() == repo_version, module.skill_version())

    # --- Duplicate search lists open issues by title key words.
    gh = FakeGh(issues=[
        {"number": 7, "title": "export_png crashes on dark skin", "url": f"https://github.com/{REPO}/issues/7"},
        {"number": 8, "title": "Unrelated gallery tweak", "url": f"https://github.com/{REPO}/issues/8"},
    ])
    with fake_gh(gh):
        matches = module.find_duplicates("[Bug]: export_png crashes on the dark skin")
    search = [call for call in gh.calls if call[:3] == ["gh", "issue", "list"]]
    check("duplicate search runs one gh issue list", len(search) == 1, repr(gh.calls))
    if search:
        argv = search[0]
        check("duplicate search targets the repo", argv[argv.index("--repo") + 1] == REPO if "--repo" in argv else False, repr(argv))
        check("duplicate search asks only for open issues", "--state" in argv and argv[argv.index("--state") + 1] == "open", repr(argv))
        check("duplicate search requests number,title,url", "--json" in argv and argv[argv.index("--json") + 1] == "number,title,url", repr(argv))
        query = argv[argv.index("--search") + 1] if "--search" in argv else ""
        check("duplicate search uses the title key words", "export_png" in query and "crashes" in query and "[bug]" not in query.lower() and " the " not in f" {query} ", query)
    check("duplicate search keeps only title matches", [m["number"] for m in matches] == [7], repr(matches))
    with fake_gh(None):
        check("duplicate search without gh returns None", module.find_duplicates("anything here") is None)

    # --- Submit: gh auth status first, then gh issue create with the draft.
    gh = FakeGh()
    with fake_gh(gh), contextlib.redirect_stdout(io.StringIO()) as out:
        code = module.submit(draft)
    created = gh.created()
    check("submit returns 0 when gh files it", code == 0, str(code))
    check("submit checks gh auth before creating", gh.calls and gh.calls[0][:3] == ["gh", "auth", "status"], repr(gh.calls))
    check("submit runs gh issue create once", len(created) == 1, repr(gh.calls))
    if created:
        argv = created[0]
        expected = ["gh", "issue", "create", "--repo", REPO, "--title", draft["title"], "--body", draft["body"], "--label", "bug"]
        check("gh issue create argv is exact", argv == expected, repr(argv))
    check("submit prints the new issue URL", f"https://github.com/{REPO}/issues/999" in out.getvalue(), out.getvalue())

    gh = FakeGh(auth_ok=False)
    with fake_gh(gh), contextlib.redirect_stdout(io.StringIO()) as out:
        code = module.submit(draft)
    check("not logged in: nothing is filed", not gh.created() and code != 0, repr(gh.calls))
    check("not logged in: prints the prefilled link", f"https://github.com/{REPO}/issues/new?" in out.getvalue(), out.getvalue())

    with fake_gh(None), contextlib.redirect_stdout(io.StringIO()) as out:
        code = module.submit(draft)
    check("gh missing: prints the prefilled link and fails", code != 0 and f"https://github.com/{REPO}/issues/new?" in out.getvalue(), out.getvalue())

    gh = FakeGh(create_rc=1)
    with fake_gh(gh), contextlib.redirect_stdout(io.StringIO()) as out:
        code = module.submit(draft)
    check("gh create failure is reported with the link", code != 0 and "issues/new?" in out.getvalue(), out.getvalue())

    # --- Fallback URL is well formed, uses the form field ids, and is capped.
    link = module.prefill_url(draft)
    parts = urlsplit(link)
    query = parse_qs(parts.query)
    check("fallback URL points at the new-issue form", (parts.scheme, parts.netloc, parts.path) == ("https", "github.com", f"/{REPO}/issues/new"), link)
    check("fallback URL names the template and label", query.get("template") == ["bug_report.yml"] and query.get("labels") == ["bug"], repr(query))
    check("fallback URL fills fields by id", query.get("title") == [draft["title"]] and query.get("area") == ["Export (SVG / PNG)"] and "environment" in query and "description" in query and "repro" in query, repr(query))
    huge = module.build_draft("bug", "t", {"area": "Other", "description": "d" * 20000, "repro": "r"}, log="x" * 50000, home=HOME, version="1")
    capped = module.prefill_url(huge)
    capped_query = parse_qs(urlsplit(capped).query)
    check("fallback URL is capped", len(capped) <= module.MAX_URL_LENGTH, str(len(capped)))
    check("capped URL still parses and says it was cut", capped_query.get("template") == ["bug_report.yml"] and any("truncated" in value for values in capped_query.values() for value in values), repr(list(capped_query)))
    feature_query = parse_qs(urlsplit(module.prefill_url(feature)).query)
    check("feature fallback URL uses the feature form", feature_query.get("template") == ["feature_request.yml"] and feature_query.get("labels") == ["enhancement"] and feature_query.get("scope") == ["New or changed primitive"], repr(feature_query))

    # --- End to end: a diagram file contributes its name only; stdin log is scrubbed.
    with tempfile.TemporaryDirectory() as scratch:
        diagram = Path(scratch) / "client-plan.html"
        diagram.write_text(f"<html><body>{SENTINEL} {EMAIL}</body></html>", encoding="utf-8")
        stdin_log = f"error in {diagram}\ncontact {EMAIL}\nauth {GITHUB_TOKEN}\n"
        saved_stdin = sys.stdin
        sys.stdin = io.StringIO(stdin_log)
        try:
            gh = FakeGh()
            with fake_gh(gh), contextlib.redirect_stdout(io.StringIO()) as out:
                code = module.main([
                    "bug", "--title", "self_check.py rejects a valid file", "--area", "Style guide / skin / linter",
                    "--what", "It flags a valid title.", "--steps", "1. Run self_check.py", "--log", "-",
                    "--file", str(diagram), "--host", "Codex",
                ])
        finally:
            sys.stdin = saved_stdin
        printed = out.getvalue()
        check("CLI draft exits 0", code == 0, str(code))
        check("CLI draft names the diagram file", "client-plan.html" in printed, printed)
        check("CLI draft never includes diagram contents", SENTINEL not in printed, printed)
        check("CLI draft scrubs stdin log", EMAIL not in printed and GITHUB_TOKEN not in printed and scratch not in printed, printed)
        check("CLI draft prints scrub counts", re.search(r"Scrubbed: .*email", printed) is not None, printed)
        check("CLI draft stays local even when gh is installed", not gh.calls, repr(gh.calls))
        check("offline draft explains opt-in search", "--check-duplicates" in printed)

        search_args = [
            "bug", "--title", f"Export crashes {EMAIL}", "--area", "Other",
            "--what", "Export failed", "--steps", "Run export", "--check-duplicates",
        ]
        with fake_gh(gh), contextlib.redirect_stdout(io.StringIO()):
            code = module.main(search_args)
        check("explicit search only lists issues", code == 0 and len(gh.calls) == 1
              and gh.calls[0][:3] == ["gh", "issue", "list"] and "--search" in gh.calls[0], repr(gh.calls))
        if gh.calls and "--search" in gh.calls[0]:
            query = gh.calls[0][gh.calls[0].index("--search") + 1].lower()
            check("search uses scrubbed title words", "export" in query and "crashes" in query
                  and "alice" not in query and "example" not in query, query)
        with fake_gh(None), contextlib.redirect_stdout(io.StringIO()) as out:
            code = module.main(search_args)
        check("failed search keeps draft and explains gh setup", code == 0
              and "installed" in out.getvalue() and "--check-duplicates" not in out.getvalue(), out.getvalue())

        with fake_gh(None), contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            try:
                code = module.main(["bug", "--title", "t", "--area", "Other", "--what", "w", "--steps", "s", "--log", str(diagram)])
            except SystemExit as exc:
                code = exc.code
        check("a diagram file is refused as --log", code not in (0, None), str(code))

    # --- Subprocess gh calls always decode stdout/stderr as UTF-8.
    gh_utf8 = FakeGh(issues=[{"number": 9, "title": "§0 style gate — Unicode", "url": f"https://github.com/{REPO}/issues/9"}])
    with fake_gh(gh_utf8), contextlib.redirect_stdout(io.StringIO()):
        module.find_duplicates("style gate")
        module.submit(draft)
    check(
        "every gh subprocess specifies UTF-8 decoding with replacement",
        len(gh_utf8.kwargs) == 3
        and all(kw.get("encoding") == "utf-8" and kw.get("errors") == "replace" for kw in gh_utf8.kwargs),
        repr(gh_utf8.kwargs),
    )

    # --- CLI stdio stays UTF-8 under legacy Windows codepages (empty PATH so gh never runs).
    # Keep PYTHONUTF8=1 so non-ASCII argv still decodes under LC_ALL=C while
    # PYTHONIOENCODING forces legacy pipe encodings for stdin/stdout/stderr.
    with tempfile.TemporaryDirectory() as empty_bin:
        legacy_env = os.environ.copy()
        legacy_env["PATH"] = empty_bin
        legacy_env["PYTHONUTF8"] = "1"

        cp437_env = legacy_env.copy()
        cp437_env["PYTHONIOENCODING"] = "cp437"
        cp437_proc = subprocess.run(
            [
                sys.executable,
                str(REPORT_ISSUE),
                "feature",
                "--title",
                "Support A → B arrows",
                "--show",
                "日本語 → résumé",
                "--scope",
                "Not sure yet — help me scope it",
            ],
            cwd=empty_bin,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            env=cp437_env,
        )
        cp437_out = cp437_proc.stdout.decode("utf-8", errors="strict")
        check(
            "CLI emits lossless UTF-8 draft under cp437 (including built-in em-dash scope)",
            cp437_proc.returncode == 0
            and "Not sure yet — help me scope it" in cp437_out
            and "Support A → B arrows" in cp437_out
            and "日本語 → résumé" in cp437_out
            and "\ufffd" not in cp437_out,
            repr((cp437_proc.returncode, cp437_out, cp437_proc.stderr.decode("utf-8", errors="replace"))),
        )

        cp1252_env = legacy_env.copy()
        cp1252_env["PYTHONIOENCODING"] = "cp1252"
        cp1252_proc = subprocess.run(
            [
                sys.executable,
                str(REPORT_ISSUE),
                "bug",
                "--title",
                "UTF-8 log stdin",
                "--area",
                "Export (SVG / PNG)",
                "--what",
                "Arrow → breaks",
                "--steps",
                "1. Run export",
                "--log",
                "-",
            ],
            cwd=empty_bin,
            input="render error: A → B (登录)\n".encode("utf-8"),
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            env=cp1252_env,
        )
        cp1252_out = cp1252_proc.stdout.decode("utf-8", errors="strict")
        check(
            "CLI reads UTF-8 stdin logs and prints lossless UTF-8 under cp1252",
            cp1252_proc.returncode == 0
            and "render error: A → B (登录)" in cp1252_out
            and "Arrow → breaks" in cp1252_out
            and "\ufffd" not in cp1252_out,
            repr((cp1252_proc.returncode, cp1252_out, cp1252_proc.stderr.decode("utf-8", errors="replace"))),
        )

        legacy_bytes_proc = subprocess.run(
            [
                sys.executable,
                str(REPORT_ISSUE),
                "bug",
                "--title",
                "Legacy cp1252 log stdin",
                "--area",
                "Export (SVG / PNG)",
                "--what",
                "Legacy log",
                "--steps",
                "1. Pipe log",
                "--log",
                "-",
            ],
            cwd=empty_bin,
            input="error in café\r\n".encode("cp1252"),
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            env=cp1252_env,
        )
        legacy_bytes_out = legacy_bytes_proc.stdout.decode("utf-8", errors="strict")
        check(
            "CLI preserves genuine cp1252-encoded stdin logs without mojibake",
            legacy_bytes_proc.returncode == 0
            and "error in café" in legacy_bytes_out
            and "\ufffd" not in legacy_bytes_out,
            repr((legacy_bytes_proc.returncode, legacy_bytes_out, legacy_bytes_proc.stderr.decode("utf-8", errors="replace"))),
        )

    class CallerOwnedStream(io.StringIO):
        def __init__(self, initial: str = "") -> None:
            super().__init__(initial)
            self.reconfigured = False

        def reconfigure(self, **_kwargs: object) -> None:
            self.reconfigured = True

    caller_in = CallerOwnedStream("stdin line\n")
    caller_out = CallerOwnedStream()
    caller_err = CallerOwnedStream()
    saved_stdin = sys.stdin
    sys.stdin = caller_in
    try:
        with fake_gh(None), contextlib.redirect_stdout(caller_out), contextlib.redirect_stderr(caller_err):
            imported_code = module.main([
                "bug", "--title", "Caller stream check", "--area", "Other",
                "--what", "Check", "--steps", "1. Run", "--log", "-",
            ])
    finally:
        sys.stdin = saved_stdin
    check(
        "imported main() does not reconfigure caller-owned stdio streams",
        imported_code == 0 and not caller_in.reconfigured and not caller_out.reconfigured and not caller_err.reconfigured,
        repr((imported_code, caller_in.reconfigured, caller_out.reconfigured, caller_err.reconfigured)),
    )

    wrapped_in = io.TextIOWrapper(io.BytesIO(b"prefix\nremaining\n"), encoding="utf-8")
    first_line = wrapped_in.readline()
    saved_stdin = sys.stdin
    sys.stdin = wrapped_in
    try:
        with fake_gh(None), contextlib.redirect_stdout(io.StringIO()) as out:
            partial_code = module.main([
                "bug", "--title", "Partial stdin check", "--area", "Other",
                "--what", "Check", "--steps", "1. Run", "--log", "-",
            ])
    finally:
        sys.stdin = saved_stdin
    check(
        "imported main() preserves buffered unread text on a partially read TextIOWrapper",
        first_line == "prefix\n" and partial_code == 0 and "remaining" in out.getvalue() and "prefix" not in out.getvalue(),
        repr((first_line, partial_code, out.getvalue())),
    )

    if failures:
        for failure in failures:
            print(f"FAIL: {failure}")
        return 1
    print("All report-issue tests passed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
