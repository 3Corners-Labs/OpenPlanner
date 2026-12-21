# Queue

In a group with **OpenPlanner's own queue**, agents pick up video appointments on this screen
instead of in the contact center. You open it through **group → Agenda → Queue**. Agents, group
admins and organisation admins of the group can see it; someone who may open only the queue
lands here straight from the **Agenda** tab. A group that works with the contact center has no
such part.

## What you see

Today's appointments that start soon (see **Visible in the queue** in the group settings) or
are still going on. For each appointment: the time, the participant's first name, the
appointment reference and the status:

- **Not started yet**: the participant has not joined the call yet.
- **Participant waiting**: the participant is in the call and waits for an agent.
- **Picked up by a colleague** or **Picked up by you**.
- **Held by the contact center**: the contact center has this work and an agent there handles it.
  You cannot pick it up here. If the contact center gives it back, it becomes open again.
- **Not picked up**: nobody picked the appointment up within the time set for the group.
  OpenPlanner records this once per appointment as the system event `queue.not_picked_up` in
  the audit log, and the overview counts these appointments per group.

Direct calls are in the same list, with **Direct call** below the time. You never see the
participant's email address or phone number.

The status also says how the video link is doing: **Video link being prepared** while the
call is still being created, and **Video link failed** when that did not work. Nothing there
means the link is ready.

The list refreshes itself every few seconds (the administrator sets the interval). You do not
need to reload; **Refresh** does it by hand as well. A new or waiting participant is read out
by the screen reader.

**Pause updates** stops the page from asking until you press **Resume updates**, and the page says so in words while it is paused. When the page could not be updated three times in a row, it says in words that what you see may be out of date, and reads that out once.

## Picking up an appointment

Choose **Pick up next**. You get the participant who has waited longest; if nobody is waiting,
the appointment that starts first. That way every participant gets the first free agent.

You then see the button **Join the call**. Only you see that link, so two colleagues never start
the same call at once. If a colleague was just ahead of you, you see "Already picked up by a
colleague" and can pick up the next one.

The page of the picked-up appointment shows where the participant is (not in the call yet,
waiting in the lobby, call in progress) and refreshes itself. The participant, in turn, sees
at once that an agent has accepted the call.

If the video link failed, this page says so, with a link to the appointment's timeline for
whoever may see it. The participant sees the same message and the advice to book an
appointment. Release the appointment.

If **Agents may choose an appointment** is on for the group, every free appointment also has a
**Pick up** button.

## Releasing

If the call does not work, for example because of a technical problem, choose **Release**. The
appointment goes back into the queue. A group admin can also release a colleague's appointment,
for example when that colleague had to leave.

Picking up and releasing are in the audit log, with your name and the appointment reference.

## Fallback

A contact-center group can fall back to this queue (setting *Fallback when the contact center
fails*). Appointments that come in this way carry the label **Fallback**. While the whole group
falls back, a banner shows at the top; **End the fallback** sends appointments not yet picked up
to the contact center after all.
