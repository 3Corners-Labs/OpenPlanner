# Group settings

A group is one team that holds video calls with participants, with its own booking page at
`/g/<web address>`. On this screen you set what those appointments look like and where they
end up. Open it through **Overview → group → Settings**. Only an organisation admin or a
superuser can change settings; before saving, the portal may ask you to log in again.

Changes apply to new appointments. Existing appointments stay as they were booked.

At the top, *On this page* lists every topic of this screen (general, integrations, identity provider, booking form, check and archiving) so you can jump straight to it. You only see archiving if you may archive a group.

## Web address

When you create a group you may leave the web address empty: the portal then makes it from
the name. What you type yourself is converted to the rules: lower-case letters, digits and
hyphens, no accents, at most 64 characters (`Finance Video group` becomes `finance-video-group`).
If that address is taken, you see the proposed address again and choose another.

The web address (the *slug*) is fixed once the group exists. The organisation's websites link
to it, so a new address would break those links. If you really need another address, create a
new group.

## Planning

<!-- field: name -->
### Name

The group's name as participants and staff see it: on the booking page, in confirmations and
reminders, and in the contact-centre task. Choose a name a participant recognises, for example
"Customer service" rather than an internal team code.

<!-- field: timezone -->
### Time zone

All of this group's times (blocks, slots, emails) apply in this zone. Summer and winter time
are handled automatically. For the Netherlands that is `Europe/Amsterdam`.

<!-- field: slot_minutes -->
### Length of a call

How long one appointment lasts, in minutes: a multiple of 5, from 5 to 480. The group's blocks
are divided into pieces of this length; each piece is a slot a participant can choose.

While appointments lie ahead, you cannot change the length, because those appointments would
no longer fit a slot. Wait until they are over, or move them first.

<!-- field: min_notice_minutes -->
### Minimum notice

How long before the start a slot closes for new bookings. With 60, a participant cannot book
10:30 at 10:00, but can still book 11:00.

This value must be at least **Send to the queue**. An appointment has to be booked before it
goes to the contact centre.

<!-- field: horizon_days -->
### Book ahead

How many days ahead participants can choose, from 1 to 366. Keep this in line with how far ahead
the team's roster is fixed: a slot that can be booked must also be staffed.

<!-- field: max_bookings_per_email -->
### Appointments per email address

How many future appointments one email address may have with this team at the same time, from
1 to 10. Default 3. People often book for someone else, such as a parent for a child or a carer
for a relative, so do not set the number too low. A cancelled or past appointment does not
count. The same email address twice at the same time is never possible: that is almost always
a double click. The page shows a refused participant the same "check your email" page as
anyone else; only the email to that address explains why the appointment could not be made.
A refused attempt does not appear in the agenda.

<!-- field: reschedule_auto_send -->
### Send proposals automatically

Off by default. When there are too few agents for the bookings of a slot, the assistant can
propose new times to the most recently made appointments by itself, without a planner reviewing
them first. Switch it on only for a team that agrees to that. The participant always confirms,
chooses another time or cancels: nothing moves without them. Every automatic proposal is in the
audit log with the system as actor.

<!-- field: reschedule_auto_delay_minutes -->
### Wait before automatic proposals

How long a shortfall must stay exactly the same before the proposals go out, from 5 to 120
minutes. Default 15. This gives you time to correct a typing error in the staffing: when the
shortfall changes or disappears, the waiting starts again.

<!-- field: reschedule_auto_max_bookings -->
### Most appointments for automatic sending

From 1 to 100, default 10. When more appointments are affected, the assistant sends nothing and
asks a planner to review the proposals on the agenda; the planners are told once. This keeps a
mistake in the staffing from moving a whole day.

<!-- field: dispatch_kind -->
### How appointments reach staff

- **Contact center**: shortly before the start (see **Send to the queue**) the appointment
  becomes a task in the team's contact-center queue. The first free agent picks it up. This is
  the default.
- **OpenPlanner's own queue**: for teams without a contact center. Staff sign in to OpenPlanner
  and pick up a waiting appointment. The participant always gets the first free agent. No task goes
  to the contact center, even when the fields below are filled in.

A change applies to appointments not yet dispatched. An appointment already in the contact
center as a task stays there. When the contact center fails (Webex Connect or Webex Contact
Center outage), you can switch the group to the own queue for the time being.

You can only switch back to **Contact center** when the organisation has a contact center to send
to: its own connection under the organisation's **Channels**, or the installation's connection.
Otherwise OpenPlanner refuses the choice and the group stays on the own queue. A group that is on
**Contact center** already stays editable. A configuration package that switches a group back to
**Contact center** is refused the same way in the portal and the API; the host command has no
such check.

<!-- field: dispatch_fallback -->
### Fallback when the contact center fails

Only for a group with **Contact center**. With **Own queue** an appointment goes to OpenPlanner's
queue, flagged **Fallback**, when:

- its dispatch fails for good (after the retries), or
- the organisation's contact center is down (see *Health* on Integrations): the whole group then
  falls back. The administrators get an alert, the queue shows a banner, and every appointment in
  the agenda shows **Fallback**.

When the contact center is fine again, the fallback ends by itself and appointments not yet
picked up go to the contact center after all. Whoever manages the group's appointments can also
end the fallback in the queue. The participant notices nothing: the link, the lobby and the rules
for cancelling and moving stay the same.

Choose this only if the team knows the queue and can work it. What the team sees and how it
ends is in [Setting up the contact center](contact-center-setup.md), step 10.

<!-- field: fallback_space_room_id -->
### The team's Webex space (fallback)

Optional. The id of the team's Webex space. During a fallback the organisation's bot (see *Alerts
to administrators* on the organisation's Integrations) posts a message there, and for each appointment that lands in the
queue the start time, the first name and a link to the queue. Never the link to the call: only
whoever picks the appointment up gets that. Those messages stay in Webex after OpenPlanner has
deleted the appointment's data; see [Setting up the contact center](contact-center-setup.md),
steps 10 and 11.

<!-- field: participant_change_lead_minutes -->
### Participant can move until (minutes ahead)

Until how many minutes before the start the participant can move the appointment, 60 by default.
The number is never smaller than **Send to the queue** and at most 1440 (one day). Cancelling
is always possible until the call begins; that is fixed and not a setting. It applies to the
contact center and the own queue. A participant can only cancel an appointment that was booked
later than this number.

<!-- field: queue_visible_from_minutes -->
### Visible in the queue (minutes ahead, own queue)

Only with the own queue. How many minutes before the start an appointment appears in the
agents' queue, from 0 to 120. Default 15. An appointment stays visible until its end.

<!-- field: queue_free_pick_allowed -->
### Agents may choose an appointment (own queue)

Only with the own queue. **No** (default): agents always pick up the next appointment, so every
participant gets the first free agent. **Yes**: they can also pick up another appointment from
the list. That is a working agreement within the team, not a protection.

<!-- field: calendar_invite_address -->
### Calendar invite to (own queue)

Only with the own queue, and optional. A shared mailbox or mailing list of the team, such as
`team-balie@example.org`. Each appointment sends that address a calendar invite with the
time, the participant's first name, the reference and a link to the queue. When the
appointment is moved, cancelled or put on hold, the invite is withdrawn.

The link to the call is left out on purpose: an agent only gets it by picking up the
appointment. The invite lives in the team's mailbox, outside OpenPlanner's retention. Check
the address carefully; it is also shown on the group's overview page and in the audit log.

<!-- field: dispatch_lead_minutes -->
### Send to the queue

How many minutes before the start the appointment goes to Webex Contact Center as a task, from
0 to 60. The participant can still cancel after that through the link in the confirmation; moving is
possible until **Participant can move until**.

Choose enough time for an agent to pick up the task before the participant waits in the video call,
for example 5 minutes.

<!-- field: planner_change_min_lead_minutes -->
### Changes by a planner

Up to how many minutes before the start a planner may move or cancel a booking from the
[agenda](group-agenda.md), 60 by default. After that a message would not reach the participant in
time: call the participant instead. The number is never less than **Send to the queue** and at most
1440 (one day).

<!-- field: phone_mode -->
### Phone number on the form

Whether the booking form asks for a phone number:

| Choice | Meaning |
|---|---|
| Not asked | The form has no phone field. |
| Optional | The participant may give a number, for example for a text-message reminder. |
| Required | The participant cannot book without a number. |

Only ask for a number if the team actually uses it. Like the name and email address, the
number is erased 24 hours after the appointment.

## Subjects and routing

Let participants choose a subject, ask for a preferred language or way of contact, and pass those
choices to the contact center as codes. You set that up on a screen of its own: see
[Subjects and routing](group-routing.md).

## Integrations: video and contact centre

Leave these fields empty while the integration is not set up. Appointments then still work, but
without a video meeting or a contact-centre task. The values come from the administrator of
Webex and Webex Contact Center. The whole set-up, step by step, is in
[Setting up the contact center](contact-center-setup.md).

<!-- field: video_host_email -->
### Webex host

The email address of a licensed Webex account. The video meetings are scheduled on this
account. Staff who log in with an organisation account become cohost automatically, so they can
run the call without the host being present.

Use a functional account (for example `videocalls@municipality.nl`), not a personal one: it
must keep working when someone leaves.

As soon as you save a new address, OpenPlanner checks the integration right away, just like the
**Check integration** button at the bottom of the page: a probe meeting is scheduled and removed
again, and for a group with a contact-center mapping a probe work item goes through the flow
(see *WxCC business address*). The result is shown under **Check integration** after saving.
From then on the platform checks every group with a host or a contact-center mapping by
itself, once a day by default. When something is wrong (no
licence, wrong account, missing rights), the group's audit log shows a system entry
*Integration checked* with Webex's answer under it; it repeats until it is fixed and reports
once that all is well again. So you hear about it before a participant gets an appointment without
a video call.

The check also looks at the **background jobs (worker)**: the part of OpenPlanner that really
creates the video meetings. The probe meeting runs in the admin portal, bookings run in the
worker. The check reports whether the worker runs and which version, whether it runs the same
version as the admin portal (if not, an update is half way), whether it was started with the
Webex and the WxCC settings, and how many jobs of this group failed or wait too long. A job waits too long
once it is more than the platform setting *Job overdue after* (default 10 minutes) past its time.

<!-- field: wxcc_business_address -->
### WxCC business address

**Check integration** sends a **probe work item** through Webex Contact Center with these
fields, exactly as a booking does: with kind `probe`, a reference that belongs to no booking
and the first name "Probe", so without any participant data. It then waits until WxCC reports
the creation and the end (60 seconds by default). That proves token, rights, asset,
subscription and webhook in one go. OpenPlanner ends the item itself. The flow should have a
branch for kind `probe` that keeps the item away from staff; without it you see a warning. When
no event comes back, the result names what is missing (subscription or webhook).

The address of the *digital channel asset* in Webex Contact Center that receives this group's
tasks. Several groups can share an address; the routing value then picks the queue. How to set
up the asset: [Setting up the contact center](contact-center-setup.md), step 3.

<!-- field: wxcc_control_hub -->
### Where to find it in Control Hub

The check uses OpenPlanner's names; this is where each part lives in Control Hub
(admin.webex.com > **Contact Center**). Flows are edited in **Flow Designer**, which opens from
the flow.

| In the check | In Control Hub | What to look at |
|---|---|---|
| Region | the URL of Contact Center, or **Settings** > *Data location* | must match OpenPlanner's region |
| Work item channel | **Digital settings** > **Custom Channels** | *Channel type* Work item; the name is the group's *WxCC work item channel* |
| Asset, business address | **Digital settings** > **Assets** | *Channel*, *Business address* (the group's *WxCC business address*) and **Data schema** |
| Entry point | **Customer experience** > **Channels** | the channel of type Work item that points at the asset; *Status* active, a *Routing flow* chosen |
| Flow | **Customer experience** > **Flows** > the routing flow | *Flow variables*, **Case**, **Queue Contact**, **Screen Pop**, **End Flow**; publish after a change |
| Queue | **Customer experience** > **Queues** | *Channel type* Work item, and agents' **Multimedia profiles** (*User management*) allow work items |
| Service App, scopes | developer.webex.com > *My Webex Apps*; authorised in Control Hub > **Apps** > **Service Apps** | scopes `cjp:config_read`, `cjp:config_write`, `cjp:user` |
| Subscription | not in Control Hub; only through the API | `register-webhooks` on the server creates it |

<!-- field: wxcc_asset_schema -->
### Data schema of the WxCC asset

Webex Contact Center only accepts a work item from OpenPlanner when the *Data schema* of the
asset has exactly these fields. When **Check integration** says the work item is refused, ask
the contact-centre administrator to change the asset in Control Hub: **Contact Center** >
**Digital settings** > **Assets** > the asset with this group's business address > **Data schema**. Per field, use
the pencil to change it and **Add a field** for a field that is missing.

| Field key | Display name (free) | Viewable | Required |
|---|---|---|---|
| `bookingReference` | Afspraak | Yes | **Yes** |
| `firstName` | Voornaam | Yes | No |
| `startTime` | Starttijd | Yes | No |
| `groupName` | Team | Yes | No |
| `meetingLink` | Videogesprek | **No** | No |
| `kind` | Soort | Yes | No |

`meetingLink` is **not viewable**. The agent desktop draws a viewable `meetingLink` as a link of
its own that opens in the desktop's tab, which takes the agent out of the desktop (the browser
asks *Leave site?*). The agent opens the meeting through the flow's **Screen Pop** instead, in a
new browser tab. The value stays in the work item: the Screen Pop reads it there.
**Risk:** without a Screen Pop the agent then has no link to the meeting at all. Check on a test
tenant that the Screen Pop shows the link before you hide the field in production.

Type the field keys exactly, including capitals. Control Hub wants at least one required
field: that is `bookingReference`, and only that one, because a cancellation sends
nothing else. Any other required field, also one OpenPlanner sends, makes Webex Contact Center
refuse those work items. Remove fields of your own or set them to Required No. Save, then click
**Check integration** again.

<!-- field: wxcc_flow -->
### The WxCC flow for this group

Leave **WxCC flow of its own** empty and the group uses OpenPlanner's flow, which **Apply** on
the organisation's contact-center setup imports and publishes
([Connections](organisation-integrations.md), *Setup*); it already has the three parts below.
Name a flow here only when the organisation keeps a flow of its own: OpenPlanner then starts the
group's entry point on it and never imports, publishes or changes it.

**Check integration** reads the flow behind the asset's entry point and warns about three parts
the contact-centre administrator adds in Flow Designer:

1. **Routing to the right queue.** Add a flow variable `openplannerGroup` (type String, *Make
   available in Desktop* not needed) and a **Case** on `openplannerGroup` from the work item's
   data, where OpenPlanner sends the group's *Routing value* (the expression is in
   [Setting up the contact center](contact-center-setup.md), step 5). Give the Case one branch per
   routing value, each to a **Queue Contact** with that group's queue. Without it every work item of the entry point goes to one queue,
   which is fine while only one group uses the asset.
2. **A branch for the probe.** OpenPlanner's check sends a work item with `kind` = `probe`. Put
   a **Case** on `kind` before the queue, with a branch `probe` that goes straight to **End
   Flow**. OpenPlanner ends the probe itself; without the branch an agent may see it for a moment.
3. **Screen Pop.** Add a **Screen Pop** activity with the URL `meetingLink`, so the agent opens
   the video call in one click.

Publish the flow, then click **Check integration** again.

<!-- field: wxcc_events -->
### Events from WxCC back to OpenPlanner

OpenPlanner hears that a work item arrived, was accepted or ended through a **subscription** to
task events at Webex Contact Center, which calls OpenPlanner's webhook address. When the probe
was created but no *task:new* came back, look at the **Webhooks** part of the same check:

- *There is no active subscription*: the platform administrator runs `register-webhooks` on the
  server (runbook, section 4). The Service App needs the scope `cjp:config_write` for it. WxCC
  switches a subscription off after repeated failed deliveries, so run it again after an
  outage or an address change.
- *Test message to wxcc* failed: the webhook address (System status, *Webhook address*) is
  not reachable from the internet, or the proxy refuses the request. Fix the address or the
  proxy, then run `register-webhooks` again.
- Both OK and still no event: the subscription is for another organisation or region. Check
  that the region line of this check is OK and run `register-webhooks` again.

<!-- field: wxcc_conversation -->
### Checking a conversation task

When the service's *Kind of contact-center task* is **Conversation** (and the call page is on for
the installation), **Check integration** walks the conversation's own chain instead of the work
item's, and sends no probe: a test conversation would reach a staff member. Each link is a line
with OK, Warning or Error:

1. **The messaging feature.** The contact center's API does not show whether the feature is on,
   and the check only reads, so this line is always a warning that says it was not read. Check it
   in Control Hub: **Contact Center** > **Digital settings** must show the custom channels; if it
   does not, the supplier still has to switch the messaging feature on for the organisation.
2. **Channel, asset and entry point.** The service's channel is a *Custom messaging* channel
   (Control Hub > Contact Center > **Digital settings** > **Custom Channels**), an asset on it has
   the service's business address (**Assets**), and an active entry point of that type serves the
   asset and starts a flow (**Customer experience** > **Channels**).
3. **The chat address.** The asset's webhook address is OpenPlanner's chat address of the
   organisation, `…/webhooks/contact-center/webex_cc/{organisation}/messages`, and that address
   takes a message signed with its secret (in the **Webhooks** part of the check). Make the secret under *Chat messages* on the contact
   center's card ([Connections](organisation-integrations.md)) and set the address and the secret
   on the asset. The address exists only on the organisation's own connection.
4. **The event subscription.** An active subscription points at the organisation's own address and
   includes `task-message:appended` and `task-message:append-failed` (in the **Webhooks** part). Without them the
   participant's messages stay *Sent* and a message refused after the end is not noticed.
5. **The flow.** The entry point's published flow reaches a *Custom messaging* queue without a
   message step first: no greeting, no wait for a first message. A message step that cannot reach
   OpenPlanner ends the conversation before anyone sees it.
6. **The team.** That queue hands its contacts to a team the contact center holds.
7. **The staff.** Staff of that team can take a conversation: their multimedia profile (their own,
   else the team's) allows *Custom messaging*. The check also looks whether their sessions of the
   last days (platform setting *Staff sessions the check of a conversation looks at*, default 7)
   were logged in to the channel; none is a warning, as staff may sign in without it.

A line that says something *could not be read* is a warning, never an OK: the contact center did
not answer that question. Nothing is created that a staff member sees, and the test messages go to
OpenPlanner's own address only.

<!-- field: wxcc_channel -->
### WxCC work item channel

The name of the work item channel in Webex Contact Center, as the contact-centre administrator
set it up ([Setting up the contact center](contact-center-setup.md), step 2).

<!-- field: wxcc_routing_value -->
### Routing value for the WxCC flow

The value the flow in Webex Contact Center uses to choose the queue. If you leave it empty, the
portal sends the group's web address. Only fill in something else if the flow expects another
value.

<!-- field: contact_center_task_kind -->
### Kind of contact-center task

What a booking or request becomes at the contact center. **Work item** is the default: the staff
member sees the booking's fields and the meeting link in the agent desktop. **Conversation** makes
a messaging task instead: the staff member answers the participant in a conversation in the agent
desktop, and the first message names the appointment (reference, first name, time, the service's
name and the meeting link). The choice **Conversation** appears only on an installation where the
host has switched on the call page (the platform setting *embedded_call_enabled*), and it needs
the messaging feature and a messaging channel in the contact center's control panel; without them
the contact center refuses the task, the timeline says so and no work item is made in its place.
The contact center keeps its own transcript of a conversation; the purge of OpenPlanner does not
reach it. Changing the kind affects new tasks only; tasks that exist keep the kind they were made with.

The kind **Conversation** is in force only while the call page is switched on for the installation:
while it is off, a service that holds Conversation makes work items, and the form says so next to
the choice. This holds for a kind that came in through a configuration import as well: the import
keeps it, and it takes effect when the switch goes on.

<!-- field: wxcc_sample_flow -->
### Sample flow to import

Instead of building the flow by hand, you can generate one. A host administrator runs
`python -m app.cli wxcc-sample-flow --group <web address>` (add `--queue VALUE=QUEUE` for each
routing value and `--fallback-queue` for the default branch). The result is a file for **Control
Hub → Contact Center → Customer experience → Flows → Import**. The flow has the variable
`openplannerGroup`, a branch for kind `probe` that keeps the check item away from staff, a Screen Pop with the meeting link, and a branch with a queue for each routing value of the
groups that share this business address. After importing, check the queues, validate, publish and
link the flow to the entry point; then press **Check integration**. The diagram and the details are
in `docs/wxcc-sample-flow.md`.

<!-- field: trial_call_enabled -->
### Trial call for the participant

With **Yes** the participant can try, before the appointment, whether camera, microphone,
speakers and browser work. The participant is alone in it; nobody from the team joins and no task
is created. The link is in the confirmation, the reminder, on the appointment page and on the page
for the call. It comes in two kinds, depending on how the team's participants join (*How the
participant gets into the call*):

- **In a page of your organisation's own:** the trial call runs in that page, in the participant's
  browser, and makes no Webex meeting. It shows the device check and an **echo test**: the
  participant says a sentence, hears the recording played back and says whether they heard
  themself. The recording stays in the browser and is deleted when the page closes. It needs no
  Webex host, and the two settings below do not apply to it. How long the recording lasts is the
  organisation's setting *Length of the recording of the echo test*.
- **Through Webex's own page:** a real Webex meeting, on the same Webex site as the call itself.
  It only works with a **Webex host**. The trial call uses the host's Webex site, which must allow
  participants to enter before the host. **Check the integration** shows whether it does.

<!-- field: trial_call_minutes -->
### Trial call stays open (minutes)

How long one trial call stays open, from 10 to 60 minutes. Default 30. After that the Webex
meeting is deleted; the participant can open a new trial call. Applies only to a trial call that
is a Webex meeting, not to the test call in the organisation's own page.

<!-- field: trial_calls_per_booking -->
### Trial calls per appointment

How often one appointment may open a trial call, from 1 to 5. Default 3. Each trial call is a
meeting in Webex; this number stops one appointment from creating them without end. Applies only
to a trial call that is a Webex meeting, not to the test call in the organisation's own page,
which makes none and can be repeated.

<!-- field: join_client -->
### How the participant gets into the call

Decides how the participant of this team gets into the call: through a page of Webex or in a page
of your organisation's own. **Straight into the browser** (the default) opens the Webex web app at
once: on a computer the participant has nothing to install and does not see the "app or browser"
question. **Webex lets the participant choose** gives Webex's own page, with the choice between the
app and the browser; pick it if your participants use the Webex app or your organisation prefers it.
On a phone or tablet Webex asks for the Webex app in both cases: there is no web version there.
**In the organisation's own page** has the participant hold the call in our call page, in your
organisation's branding; the participant does not leave that page for Webex, unless you allow
another way below. The staff side does not change: your staff open the meeting from the task, as
always.

The third choice can be made only when the installation's administrator has switched on the call
page (the platform setting *embedded_call_enabled*; on a production installation only after the
host has recorded that the conditions for production use are met), and only after the Service App
check on **Integrations** has been able to create a guest at the video platform (the Service App's guest
scopes). If the organisation has a complete Webex connection of its own, that connection creates
the guests and the check of its own Service App counts, on the organisation's **Integrations** tab;
the installation's check does not count then. That is needed for the whole team: without those scopes no participant can join. If the
platform setting is switched off later, your choice stays, but the participants of this team are
sent to Webex in the meantime, straight into the browser. The texts in the confirmation, on the call page and on the trial call page follow this choice.
Webex can change the behaviour of the direct browser link itself; if the participant does see the
choice between app and browser anyway, set it to **Webex lets the participant choose**.

A service that uses the call page gets meetings without the video platform's own chat, because the
chat beside the page is our own. The trial call of such a service is a test call in that page
and makes no meeting. The integration check also reports for such a service whether the site's closed-captions
option is on (a warning when it is not). That does not say that live captions work in the call
page: try that in a real call. *Conversation* as the kind of task can be chosen only for a
service that uses the call page; as long as the service does not use it, it makes work items.

**The waiting room.** After the click that joins, the participant waits until a staff member lets
them in. The waiting room shows their own picture large, the appointment (when and which team), how
many minutes are left until it begins and that nobody sees or hears them yet. When it takes longer
than the organisation's setting *Minutes after the start of the appointment before the waiting room
shows the contact details* (5 by default, 1 to 30), the page says that it takes longer than usual and
shows the organisation's contact details. Pressing **Leave the waiting room** or **Leave the call**
first asks whether that is really meant. In the call, **Own picture** under **Devices** hides the participant's own
picture; the camera stays on. On a phone held upright the own picture lies under the staff member's,
not over it. When the participant opens the link in the built-in browser
of a mail or social media app, where camera and microphone often fail, the page explains how to open
the link in Safari or Chrome.

**The chat beside the call.** When the task is a *conversation*, the call page has a side bar with
the chat of that appointment, in every state after the start, also when the picture cannot be set
up or the browser refuses the camera or microphone: the participant can always reach you. The
participant writes in the field (Enter sends, Shift and Enter start a new line) and sees each message
as *Sent*, *Delivered* or *Not delivered*; you answer in the conversation in Agent Desktop. Your
messages are shown under the name of the staff member who accepted the task, set by the organisation setting for the
staff member's name in the call (the screen name by default, never the account name unless the organisation chose
that), and under the organisation's word for staff when there is none. The side bar asks the
participant not to write identity numbers; there is no filter on what they write. The chat closes
when the appointment is over, when you end the conversation or when the platform refuses a message
(after the end): the field then makes way for a sentence that says why, and the messages stay
readable until the booking's data is deleted. The contact center keeps its own transcript, which
OpenPlanner's deletion does not reach. How often the page looks for new messages (platform) and how
many messages a participant may send a minute (platform) are set by the platform administrator; the
longest message by the organisation (*Organisation settings*).

<!-- field: embedded_call_webex_option -->
### Way into Webex next to our page

Only for a team that uses the organisation's own page. Decides whether the participant is ever shown
a way into the Webex app next to our call page. **Never** (the default): the participant sees no way
into Webex; if the call does not work they can try again or call you. **Only when our page cannot
give the call**: after a failed connection, or in a browser that cannot run the page, the link "join
another way" appears. **Always, also before joining**: that link is there before the participant
starts too. The link leads to the Webex web app and does not name Webex.

The first choice, **As the organisation**, is the default: the value that your organisation has set
holds for this team, and the choice shows what that value is now. Choose another value to set one
for this team alone; a later change of the organisation's value then no longer reaches it. The field
is there as soon as the organisation's own page can be chosen, so you set both in one go. It acts
only for a team that uses the organisation's own page.

"Never" hides the offer and closes the link, but it is not a lock: the page needs the meeting's
address to join, so a participant who knows how to look can find a way into the Webex app anyway.

<!-- field: offer -->
### Offer per block

For every staffing block you choose what participants can do in it: **Appointments** (the block's
slots, the default), **Direct call** (start a video call right away, without an appointment;
the block then offers no slots) or **Appointments and direct call**. A staffing exception for
one day has the same choice.

During a block with agents that offers direct calls, the booking page shows the button
**Start a call now**. Outside such blocks, on holidays or during an emergency closure, the
button disappears by itself. The group itself no longer has an on/off switch: the offer sits
on the blocks, so a team can take direct calls in the morning and appointments in the
afternoon.

<!-- field: not_picked_up_minutes -->
### Not picked up after

How long a call may wait without an agent picking it up, from 1 to 120 minutes. After that it
is flagged in the overviews. A direct call that has waited this long also no longer counts
towards the maximum below.

<!-- field: direct_call_max_concurrent -->
### Maximum number of direct calls at once

How many direct calls may be open at once: waiting, or in a call with an agent. Usually that is
the number of agents who take direct calls. When the maximum is reached, the participant sees that
all agents are busy, with the choice to try again later or to book an appointment.

Empty means no limit: Webex Contact Center then distributes every call. Scheduled appointments
do not count; the slots already limit those.

<!-- field: embedding_enabled -->
### Embed on websites

With **Yes**, the group can also appear as a widget on the organisation's website, next to the
group's own page. This works only on the websites the organisation allows under
[Embedding on websites](embedding.md). With **No** (the default), the group can only be booked
on its own page, even when the widget is on an allowed website.

## Identity provider mapping

The **IdP value** is the name the identity provider uses for this group in a right, for
example `openplanner:group_admin:org-a/balie`. A new group starts with the code of its
web address as value. Only an organisation admin or the superuser changes the value; the form
warns how many staff members lose access until the identity provider sends the new value. The
full list is on **Identity provider mapping**.

<!-- field: idp_key -->
### IdP value

The name the identity provider uses for this group in a right, for example `balie` in
`openplanner:group_admin:org-a/balie`. Lower-case letters, digits and hyphens; unique
within the organisation. A new group starts with the code of its web address. When you change
the value, staff with a right on the old value lose access until the identity provider sends
the new one; the form counts how many that are.

## Archiving a group

At the bottom of the settings sits **Archive group…**, only for those who may archive groups
(organisation admin or superuser; the right `group.delete` is separate from changing settings).
The confirmation page says what happens and asks you to type the group's name; without a recent
login the portal first asks you to log in again.

After archiving:

- the page `/g/<web address>` and the widget answer "not found" at once; new appointments are
  no longer possible;
- the group leaves the overview, the lists and the menus. Under **Groups** the filter *Archived
  groups only* still shows it, read-only: every change is refused;
- the web address stays reserved, so a new group cannot take it;
- past appointments stay until the usual clean-up period; after that the portal erases the
  group by itself. The log keeps the web address.

Archiving is not possible while appointments lie ahead. Close the group first (**Closure**), let
participants move or cancel, or cancel the appointments from the closure screen, and archive
afterwards. Archiving cannot be undone in the portal.
