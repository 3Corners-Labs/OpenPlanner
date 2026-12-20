# 0144. Release notes for readers, per version and per release candidate

Status: accepted (2026-12-20), requested by the product owner in the conversation of
2026-12-20. Built: steps 0 and 1 in the pull request that adds this ADR (ADR 0119); see *Build
status*. Extends ADR 0059 (a candidate per merge), ADR 0087 and ADR 0110 (the website and its
live release list), ADR 0079 (the release pull request) and ADR 0116 (maintenance lines).
Leaves ADR 0113 as it is: the website is deployed at a minor or major release.

## Context

A release candidate is tagged at every merge (ADR 0059) and a release follows every few weeks.
What each of them changed was written down in three places, none of them made for the person
who runs or uses an installation:

- `CHANGELOG.md`: one long *Unreleased* section in English, written per pull request in the
  words of the build (ADR numbers, step numbers, file names). Every pull request edited the
  same lines, so parallel pull requests conflicted on it.
- The text of a candidate on GitHub: the generated list of commit subjects.
- The portal: *Help → Release notes* showed the changelog as it is, in English, and
  *Version management* showed the first lines of the release text of a version on offer.

The product owner asked for what other products publish: one readable page that says, per
version and per candidate, what is new, what is fixed and what an operator must do before
updating; on the public website, and linked from the portal, so that the person who is about
to update reads what they get.

Constraints: the text must be cheap to keep current (most pull requests are written by Claude
Code, several at the same time), Dutch and English (CLAUDE.md, *Language*), the website stores
nothing and reads only GitHub (ADR 0087, ADR 0110) and is deployed at minor releases only
(ADR 0113), and the image must not need the network to say what it contains.

## Decision

1. **One note per change, as a file.** A pull request that changes what an installation does
   adds a file `docs/release-notes/unreleased/<name>.toml` with one or more notes. A note has a
   `kind` and one or two sentences in `nl` and `en`, written for the operator or the staff
   member: what they see or must do, not how it was built. No ADR numbers, step numbers or file
   names. A file per pull request means two pull requests never touch the same lines.
   `docs/release-notes/README.md` is the writing guide.
2. **Six kinds, in the order a reader needs them:** `upgrade` (do this before or after
   updating), `new`, `improved`, `fixed`, `security`, `known` (a known problem and its way
   round). The list is closed (`app.domain.release_notes.Kind`); a seventh kind is a change to
   this ADR.
3. **The rule is checked.** CI refuses a pull request whose title is `feat`, `fix`, `security`
   or `perf` (any scope except `deps`) when it adds no note file, unless its description
   says `Release note: none (reason)`. Only a new file counts, because a file is filed under
   the candidate that first carried it (point 5). The step reads the title and the description as they
   are at that moment, so a run started again sees a reason that was added after a failure.
   The merge queue reads the files only: it has no title to judge. Every file is parsed strictly in the same job: an
   unknown key, a missing language, a text over 400 characters or a wrong file name fails.
   `docs`, `chore`, `test`, `refactor` and dependency updates need no note and may bring one.
4. **A release gathers the notes.** The release pull request (`scripts/release_pr.py prepare`)
   moves the unreleased notes into `docs/release-notes/X.Y.Z.toml` with the release date,
   removes the fragments, and writes the English text of the notes as the body of the
   release's section in `CHANGELOG.md`. The changelog stays, generated from the notes from
   0.7.0 on; nobody writes in it by hand any more. A release on `main` takes over the notes
   files of the maintenance lines' releases, as it takes over their changelog sections.
   A change that merges while the release pull request is open leaves its note behind in
   `unreleased/`: the tag step (`tag-check`) refuses a release commit that still has such
   files, and the release pull request is prepared again. A release that is prepared a second
   time keeps the notes its file has and gets the new ones after them, in its file and in its
   changelog section.
5. **The candidate that first carried a note comes from git, not from the author.** Which
   candidate a note belongs to is the first tag at or after the commit that added its file
   (`scripts/release_notes.py stamps`). Nobody numbers anything by hand, and a pull request
   that waits a day in the queue is still filed under the right candidate. A merge without a
   tag of its own belongs to the next candidate, also when that candidate's commit adds no
   file. The image carries
   the result as `docs/release-notes/stamps.json`, written in its build; the website computes
   it in its own build.
6. **The candidate says it on GitHub.** The pre-release of a candidate opens with its notes:
   a comment block `<!-- openplanner-release-notes/1 {…} -->` with both languages for
   programs, and the English lines for readers. A release's text opens the same way. The steps
   that write it never fail a release: without notes the text is what it was, a block over
   60,000 characters is left out and the reader's lines stop at 30,000 with a last line that
   counts the rest, because GitHub refuses a release text over 125,000.
7. **A public page.** `https://openplanner.nl/release-notes/` (Dutch) and
   `/en/release-notes/` list every release and every candidate of the release in the making,
   newest first, each with its date, its notes by kind, a heading that can be linked to
   (`#v0.7.0-rc.86`) and a link to the release on GitHub. The page is static HTML from
   `scripts/build_site.py`. Because the website is deployed at minor releases only, the page's
   script adds the candidates and releases that were published after the build, from the
   comment blocks of point 6, through the one request to the GitHub API that the site already
   makes (ADR 0110). It inserts text nodes only and builds every link itself. A candidate of
   a version that is released gets no heading: its notes are with the release, the candidates
   the build still listed of it are taken away when the release arrives, and a link to such a
   candidate (the portal's, from before the release) goes to the release. Without scripts
   the page shows what the build knew. One request returns the newest hundred releases: in a
   cycle with more candidates than that since the last deploy, the oldest of them appear with
   the next deploy.
8. **The portal shows the notes it carries.** *Help → Release notes* lists the notes per
   version and candidate in the reader's language, marks what runs here, and keeps the
   hand-written changelog of the releases before 0.7.0 below a disclosure. It reads the files
   in the image and makes no request.
9. **The portal links to the public page.** On *Version management* every version on offer
   links to its heading on the public page, next to the link to the release on GitHub. The
   address of the page is a setting; without it only the GitHub link is shown. The English
   reader lines of point 6 also arrive in the notes that the screen already shows.
10. **History is filled once.** The releases 0.1.0 to 0.6.0 get a notes file written from their
    changelog sections, and the candidates of 0.7.0 so far (rc.14 to rc.104) get notes with
    their candidate and date written in the file (`since`, `date`, `pr`), because git cannot
    place a file that was added afterwards. Their hand-written changelog text stays.

### Considered, not chosen

- **Notes generated from commit subjects.** Cheapest, and exactly what the product owner found
  unreadable: a subject says what the code does, not what the reader notices.
- **Writing the notes at release time.** One large task every few weeks, written from memory of
  eighty merges; a candidate would have no notes at all.
- **One file per release that every pull request appends to.** The conflicts of the changelog
  again.
- **Deploying the website at every candidate.** It would make the live part of point 7
  unnecessary, and it reverses ADR 0113, which keeps a merge from reaching the public site
  unseen. Not needed for this.
- **The notes of a version on offer, in the admin's language, inside *Version management*.**
  It needs a structured field in the stored listing and in the signed index of ADR 0116, and a
  migration. The link of point 9 and the English lines give the reader the same text one click
  away. To be decided when the offline bundle of ADR 0116 is built.

## Settings

| Key | Class | Default | Bounds | Permission | Note |
|---|---|---|---|---|---|
| `release_notes_url` | C platform | `https://openplanner.nl/release-notes/` | an `https` address, or empty | `settings.platform.manage` | Topic *Updates*. Empty hides the link; an installation without internet, or one whose supplier publishes its own page, sets its own. |

**Fixed on purpose:**

- The six kinds, the limit of 400 characters a note and of 400 notes a file, and the 60,000
  characters of the block in a release's text: the shape of the page and a limit of GitHub,
  not something an installation tunes.
- The titles that need a note (`feat`, `fix`, `security`, `perf`): a rule of the repository,
  changed by pull request like the other gates.
- The repository whose releases the public page reads: the website belongs to this repository
  (ADR 0110).

## Build status

| Step | What | PR | State |
|---|---|---|---|
| 0 | ADR accepted | #PRNUM | merged |
| 1 | `app/domain/release_notes.py`, `app/adapters/release_notes.py`, `scripts/release_notes.py` (`check`, `stamps`, `announce`), the CI rule, the release pull request gathering the notes, the candidate's and the release's text, the public page with its live part, *Help → Release notes*, the links on *Version management*, the setting `release_notes_url`, the notes of 0.1.0 to 0.6.0 and of rc.14 to rc.104, the manual topics | #PRNUM | merged |

The public page appears with the first deploy of the website after this merge: the release of
0.7.0 (ADR 0113), or a deploy by hand before it.

## Consequences

- A pull request that is retitled from `docs` to `feat` after its last push is not checked
  again until its next push or label: the rule is a help for the author, not a control.
- A pull request costs two sentences in two languages more. In return the release pull request
  no longer needs a hand-written summary, and the changelog no longer conflicts.
- `CHANGELOG.md` is written by the release from 0.7.0 on. Its *Unreleased* section may still
  hold hand-written text from before this ADR; the release keeps it above the notes.
- The public page is as current as GitHub's release list, without a deploy. A reader without
  scripts, or behind a network that blocks GitHub, sees the page as of the last deploy; the
  portal's own page is always complete for the version that runs.
- The comment block of point 6 is a format that the website reads from releases that stay
  published: `openplanner-release-notes/1`. A change to its shape gets a new number, and the
  script keeps reading the old one.
- The image grows by the notes files, a few tens of kilobytes.
- A note is public text. The neutral-repository rule (ADR 0115) and the terminology test cover
  the folder; a note never names a client, a person or an address of an installation.
- A wrong note is corrected in its file, also after its release; the page follows at the next
  build, the text on GitHub of a published candidate does not.
