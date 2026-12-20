# Release notes

What a reader gets to see of a release: on <https://openplanner.nl/release-notes/>, in the
portal under *Help → Release notes*, in the text of the release on GitHub and in
`CHANGELOG.md` (ADR 0144). This folder is their one source.

| Path | What |
| --- | --- |
| `unreleased/<name>.toml` | the notes of one pull request that is merged but not released yet |
| `X.Y.Z.toml` | the notes of release `X.Y.Z`, gathered from `unreleased/` by the release PR |
| `stamps.json` | made by the build, not in git: which release candidate first carried each unreleased file |

## Writing a note

A pull request that changes what an installation does (`feat`, `fix`, `security`, `perf`) adds
one file to `unreleased/`, named after the change in lower case with hyphens
(`audit-event-labels.toml`). CI fails without it. A change nobody outside the repository
notices (a fix to CI or a test, a feature whose last step is not there yet) says so in the
pull request description instead: `Release note: none (reason)`.

```toml
[[note]]
kind = "fixed"
nl = "De auditpagina toont bij elke gebeurtenis een leesbare naam in plaats van de technische code."
en = "The audit page shows a readable name for every event instead of its technical code."
```

A file may hold several `[[note]]` tables when one pull request brings several things.

| `kind` | Heading | Use it for |
| --- | --- | --- |
| `upgrade` | Before you update | something to do or to know before or after updating: a setting that must be set, a step on the host, behaviour that changes for existing data |
| `new` | New | something that was not there before |
| `improved` | Improved | something that works better, faster or more clearly |
| `fixed` | Fixed | a fault that is gone; say what went wrong for whom |
| `security` | Security | a fix or a hardening that matters for the security of an installation; no exploit details |
| `known` | Known issues | a known problem of this version, with what to do meanwhile |

How to write the text:

- For the person who runs or uses an installation: an administrator, a planner, a staff
  member, the host's operator. Say what they see or can do now, and where (the screen, the
  setting, the command), not how it was built.
- One or two sentences, at most 400 characters, plain text on one line. No Markdown, no ADR
  numbers, no pull request numbers (the build adds the number), no file or function names.
- Dutch (`nl`) and English (`en`) say the same. Dutch keeps the English terms the interface
  and the trade use (contact center, webhook, proxy, release candidate), and addresses the
  reader as *u*, as the portal does.
- Something that ships switched off says so and names the switch.
- The repository's neutral wording applies (ADR 0115): participant (*deelnemer*), no client
  and no sector words.

The optional keys `pr`, `since` (`X.Y.Z-rc.N`) and `date` state where a note first shipped.
Leave them out: the build reads them from git. They exist for notes written afterwards.

## What the build does with them

- `python -m scripts.release_notes check` reads every file; CI runs it with the pull
  request's title to hold the rule above.
- Every merge to `main` becomes a release candidate. Its build stamps each unreleased file
  with the first candidate that carried it (`stamps.json` in the image) and opens the
  candidate's text on GitHub with its notes.
- The release PR gathers `unreleased/` into `X.Y.Z.toml`, removes the gathered files and
  writes the English notes into the release's section of `CHANGELOG.md`.
- The website's build (`scripts/build_site.py`) renders `/release-notes/` in Dutch and
  English from this folder; its script adds the candidates and releases published after the
  site was deployed, from GitHub.
