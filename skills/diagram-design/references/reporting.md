## 13. Reporting a Problem With the Skill

When the skill itself fails or falls short, draft a GitHub issue. That covers a shipped script that crashes or gives a wrong verdict, an import or export that breaks, docs that contradict the code, and a request the skill can't serve yet. A user's own mistake or a difference in taste is not a bug, so don't report it.

1. From this skill's directory, draft a bug with `python3 scripts/report_issue.py bug --title "<summary>" --area "<area>" --what "<what happened>" --steps "<steps>" --host "<your agent>"`. Add `--log <file>` (or `--log -` for stdin) for the error output and `--file <diagram>` to name the file involved. Draft a missing capability with `python3 scripts/report_issue.py feature --title "<summary>" --show "<what they want to show>" --scope "<scope>"`. `--help` lists the areas and scopes.
2. Check the local draft for client names, paths and other private details the scrubber missed. Only with permission, use `--check-duplicates` to send scrubbed title keywords to GitHub.
3. Show the full draft and scrub counts. Run `--submit` only after explicit approval for this public issue. Without a reply, leave it as a draft.
4. File one issue per distinct problem. If `gh` is missing or not logged in, `--submit` prints a prefilled link instead; give it to the user.

Never file a suspected security problem as an issue. Point the user to the private advisory form: https://github.com/cathrynlavery/diagram-design/security/advisories/new.
