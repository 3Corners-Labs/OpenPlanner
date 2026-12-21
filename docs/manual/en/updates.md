# Updates

On this screen the superuser installs a new version of OpenPlanner or goes back to the
previous one. Open it with **Updates** in the menu. Only the superuser sees it. The work itself
is done by the updater on the server: it checks the signature of the new version, makes a
backup first and puts the previous version back itself if something goes wrong. This screen
only files the request and shows what the updater reports.

When this installation does not look for new versions (the host setting `UPDATE_REPOSITORY` is
empty), the screen says so.

## Version

The first card shows:

- **Running now**: the version that runs. A development build is not a release and is offered
  no updates.
- **Commit**: the commit the version was built from, with a link when it is known.
- **Channel**: *Releases*, or *Release candidates (every merge to main) and releases*. A chip
  says when the installation **updates itself**.
- **Latest version**: the newest version found, with a link to its notes.
- **Last checked**: when the server last looked for a new version. When that failed, a chip
  gives the code.
- **Line**: the minor version this installation follows, such as `1.4`: it is then only offered
  the fixes of that version, not the next minor. *Every version on the channel* when no line is
  set.
- **Update window**: when the installation may update itself, for example *Sun 03:00–05:00*,
  with the next opening; *Any time* when no window is set.
- **Support of this line**: whether the running version still receives fixes: *Supported* (the
  newest minor), *Security fixes only* (from 1.0.0 the minor before it), *Extended line* (with
  its end date) or *No longer supported*: update to a supported line then.

The card **Update channel** (below this one) lets the superuser choose the **channel**
(*Releases* or *Release candidates*) and switch **Update itself** on or off, then **Save
channel**. It changes the same settings as Advanced settings (`UPDATE_CHANNEL`,
`UPDATE_AUTO_APPLY`) with the same rules and the same audit entry, and works without
JavaScript. Release candidates are refused in a production installation, and automatic updating
there only works with a window set. When the server operator fixes a value in `.env`, the card
shows *Locked by the server operator* with the variable's name and no control for that value.
Everyone else sees the values as text.

The interval between two checks, the line and the window are set by the superuser in
**Advanced settings**, topic Updates (`UPDATE_CHECK_MINUTES`, `UPDATE_LINE`, `UPDATE_WINDOW`; the
card links there; see
[Advanced settings](advanced-settings.md)). The window is up to seven ranges such as
`mon 02:00-04:00, sat 01:00-05:00` in the portal's time zone, each at least 30 minutes. Inside
a range the server files an automatic update itself and the updater carries it out; outside, it
waits for the next range. A request you file yourself is never held up by the window. In a
production installation automatic updating only works with a window set.

<!-- field: check_now -->
### Check now

The server checks for a new version by itself at the interval shown under the button (every 60
minutes by default). **Check now** asks the worker to check ahead of time; the page then shows
*Check requested* until the worker has done so. The button is not available while a check is
already requested.

## Updating

When a newer version is available, a card says so with its release notes. Under each version
**What is new (release notes)** opens the public page at that version: what is new, improved
and fixed, and under *Before you update* what you must do first. Read that part before you
update. **This version on GitHub** opens the release itself. What the version that runs here
brought is under *Help → Release notes*, without leaving the portal. The address of the public
page is the setting *Address of the public release notes* (Advanced settings, topic Updates);
when it is empty only the link to GitHub is shown. Two things to know:

- The booking pages are unavailable for a few seconds during the update. Choose a quiet moment.
- An update or restore switches maintenance mode on before the backup is made and off again
  when it has succeeded or has been rolled back. When it fails completely, maintenance mode
  stays on (see [Maintenance mode](maintenance.md)).

<!-- field: apply_after -->
### Apply after

Under each version, **Apply after** takes a date and time (in the portal's time zone) from
which the updater carries the request out, for example tonight at 23:00. Leave it empty to
start as soon as the updater sees the request (within a minute). The open request then says from
when the updater starts it; until then you can withdraw it.

<!-- field: target -->
### Choosing a version

Several newer versions can be on offer, the newest first. Each shows its notes, whether it is a
release candidate and when it was published. **Update to {version} now** installs the newest;
**Install this version** installs the one you choose. Only newer versions are offered: going
back is only possible with *Restore the previous version*. You can only file one request at a
time; while a request is open, a second is refused.

The notes have one line per change, with the title of the change. A title starts with a type:
`feat` is a new feature, `fix` a repair, `docs` design or documentation. A line of type `docs`,
such as `docs(adr): ...`, carries the label *design or documentation, nothing built*: it
describes a decision, a design or a manual, not a screen or feature that already works. When a
version consists of such lines only, a notice above the notes says that nothing changes in how
OpenPlanner works. Updating to such a version is possible but brings no new feature. The screen
never says this of a version without notes or with shortened notes. It goes by the titles of the
changes and compares with the version before it: when an update skips versions, also read the
notes of the versions in between.

## The open request

After you request an update the card **Open request** shows the updater's steps: waiting for
the updater, downloading the version, checking the signature, backing up the database and
starting and checking the new version. For a restore the steps are backing up, taking the
database back and starting. Each step is *not yet*, *in progress* or *done*. Should something
go wrong, the updater adds a step for rolling back to the previous version and the backup.

The list updates itself: the updater looks for requests every minute and reports every step,
and the page picks that up without you reloading. The page announces the current step for
screen readers. Without scripts, **Refresh status** reloads the page.

**Pause updates** stops the page from asking until you press **Resume updates**, and the page says so in words while it is paused. When the page could not be updated three times in a row, it says in words that what you see may be out of date, and reads that out once.

- **Withdraw request** is offered as long as the updater has not picked the request up.
- When no updater has picked the request up after 10 minutes, a warning says to check that the
  updater is installed on the server (see the runbook).
- When a request that the updater picked up reports no step for 120 minutes (the setting
  *Minutes before a silent update is ended*, for example after a full disk), the application
  ends it as *Failed* (*the updater stopped reporting*), so the next update can start.

When the request has ended, the card shows the outcome: *Succeeded*, *Rolled back*, *Failed* or
*Withdrawn*, and for a rollback or failure the reason: the signature is not valid, the image was
not found, the backup failed, the database could not be taken back, the new version did not
become healthy, or the requested version is not running afterwards. When the restore fails too,
follow the runbook.

## Data migrations

Some updates change data in many rows, for example when a column is replaced by another. The
update itself only prepares the change; the worker then finishes it in the background, in
small batches, so the portal stays usable. While any such step is unfinished the card **Data
migrations** is shown, with each step's name, its state (*Running*, or *Failed, tried again
automatically*) and how many rows are done. A step that fails is tried again by itself after
the setting *Minutes before a failed data migration is retried*; the setting *Rows per data
migration batch* sets how much one batch handles. The card disappears when every step is done.

A later update that depends on a step refuses to start while it is unfinished (the updater
reports the update as failed and rolls back); wait until the card has gone, then request the
update again. An installation that skips the version which introduced a step has no card for it
yet: update through that version first.

## Restore the previous version

After a successful update a card offers to go back to the version it replaced. Data entered
since the update is kept. This is possible until 24 hours after the update. After that, or
without a recent update, the card is not shown.

## The banner on every page

On every admin page a banner reports that a newer version is available, that a request is
running (with the current step), or the latest outcome. Choose **Go to updates** to come here.
**Remind me in 60 minutes** hides the banner for 60 minutes in your current session only.

## History

The table lists every request and outcome with the time, what happened (update or restore
requested, succeeded, failed or rolled back, request withdrawn), from which version to which,
and by whom: a person, the system (automatic updates), the updater on the server, or the server
itself outside the portal. When the version was changed outside the portal (by the installer or
by hand on the server), a notice says so. The same events are in the audit log; a link goes
to the update events there.

## Offline installations

An installation without a route to GitHub takes releases from release bundles (the runbook,
*Offline updates*): the host updater announces the newest bundle in its source directory, and
this page then offers that release like any other. The request, the backup, the health check and
the rollback are the same. A bundle that is altered or not signed by the release workflow is refused
(`signature_invalid`); nothing of it is loaded.
