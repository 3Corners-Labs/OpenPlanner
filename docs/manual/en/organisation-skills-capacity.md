# Skills and capacity

This screen holds two lists of an organisation: the **skills** and the **capacity pools**. A
skill says which expertise is needed to handle a request, such as intake or legal advice. A
capacity pool is the time that flows draw on, together with the skills that every counted member
of staff of the pool holds. You open the screen with **Organisations → organisation → Overview →
Skills and capacity**.

Everyone who may open the organisation can read the two lists. The form to add something and the
links to change and archive are there only for those who hold that right: managing skills is
reserved for organisation admins and the superuser (each for their own organisations), and so is
managing capacity pools. Before you change anything, the portal may ask you to log in again. The
old address of the capacity pools sends you on to this screen.

## Skills

A skill grants no rights and no access to data: rights decide what someone may see, skills decide
which requests someone may pick up.

The list shows each skill with its name in your language (the other language underneath), its
code, how many members of staff hold it and where it is used: in how many capacity pools and
flows. Skills you archived are shown with the tick **Archived skills only**. An organisation can
have a limited number of skills that are not archived; the superuser sets that maximum (Advanced
settings, Staff).

### Adding a skill

<!-- field: skill_code -->
#### Code

The code is how the skill is recognised in reports and in configuration: lower-case letters,
digits and hyphens, at most 40 characters, for example `intake` or `legal-advice`. It must be
unused in your organisation. You cannot change the code after you add the skill; the page then
shows it as fixed.

<!-- field: label_nl -->
#### Name in Dutch

The name members of staff see when their portal is in Dutch. At most 80 characters.

<!-- field: label_en -->
#### Name in English

The name members of staff see when their portal is in English. At most 80 characters. Both names
are required, and you can change them at any time.

### Archiving a skill

**Archive** opens a page that says what happens, and asks you to confirm. After archiving, no
new requirement and no new grant can use the skill. Requests, requirements and grants that
already have it keep it, and work that was already accepted does not change. An archived skill
does not count towards the maximum and can no longer be changed. There is no delete.

### Giving skills to members of staff

That is done on the page of the member of staff: **Staff → person → Skills**. A change applies
from the next request that is picked up or started. Every change on this screen and on the
person's page goes to the [audit log](audit.md) with the skill codes, never with a name.

### What a person may pick up, and why

Below the skills, the person's page has the table **What this person may pick up**, per
organisation. It lists every flow that is active now, per service, with the skills the work
needs and the answer **Yes**, or **No: lacks** followed by the missing skills. A subject that
adds skills to a flow has a row of its own. The table is about skills only: it does not say
whether the person may open a service's queue, which follows from their rights. A flow that is
still a draft or has been archived is not listed. You see the table with the right to view
staff; it changes with the skills you give, from the next page load.

## Capacity pools

For each pool the list shows the skills every counted member of staff holds, and the flows that
draw on it. If flows of other services also draw on a pool and you may not see those services,
the list says "and N flows of other services" and nothing more.

### Kinds of pools

- **Existing**: the staffing of a service itself, unchanged. These pools were made for the
  services that already existed. They are only shown here, and only to those who may see that
  service; you cannot change or archive them.
- **Own pool**: a pool you made that one flow draws on.
- **Shared pool**: a pool you made that more than one flow draws on.

Pools you archived are shown with the tick **Archived capacity pools only**. An organisation can
have a limited number of own and shared pools that are not archived; existing pools do not
count. The superuser sets that maximum.

### Mind the counting

A pool promises that every counted member of staff has all skills of the pool. Do not count the
same person in two pools at the same time: the portal cannot check that for you yet. How many
members of staff work in a pool per time block is not set here yet; that comes once flows use the
pool.

### Adding and changing a capacity pool

<!-- field: pool_code -->
#### Code

The code by which the pool is recognised in configuration and when settings are moved to another
installation: lower-case letters, numbers and hyphens, at most 40 characters, unused by another pool
of your organisation. You cannot change the code after you add the pool.

<!-- field: pool_name -->
#### Name of the pool

The name by which you recognise the pool, at most 80 characters. Another pool that is not archived
cannot have the same name, so that you can tell them apart; you can rename a pool at any time
without changing its code.

Below the name you tick the skills that every counted member of staff holds. Only skills that
are not archived can be ticked; an archived skill the pool already guarantees stays shown, marked
archived, so you can untick it. A flow that draws on the pool may only require skills that are
ticked here.

### Archiving a capacity pool

**Archive** opens a page that says what happens, and asks you to confirm. A pool that a flow
still draws on, in a draft or a published revision, cannot be archived: the page then names the
flows. Take the pool out of those flows first. An archived pool can no longer be changed. Every
change goes to the [audit log](audit.md).

## How it fits together

Skills, pools and flows are set up on different screens: skills and pools here, flows on the
service's *Flows* tab, a person's skills on the staff page. **See how it fits together** (top of
this page) reads them together and changes nothing. It is shown to everyone who may read the
organisation, and lists the services you may see.

Per service, one row per flow: how a participant reaches it (appointment, on demand, or both), the
pool it draws on, the skills it needs (and what a subject adds to them), where the work goes and
what the contact center then receives. The last column lists **open points**: a skill that has no
contact-center code while the flow goes to the contact center, a pool that does not guarantee a
skill the flow needs, a flow without a pool. They are the same facts the flow's readiness list
judges when you activate it; an unusual set-up is not an open point. How your organisation, team
or service sets up its flows and mappings is your own choice.

### What the contact center receives

For a flow that goes to the contact center, the platform gets flow variables to route on:

- `openplannerGroup`: the service's routing value (the slug when you set none). The platform's
  flow uses it to choose the queue.
- `openplannerSkills`: the contact-center codes of the skills the booking needs, sorted and
  comma-separated. All of them are needed at once. It is absent when no skill is needed, and a
  needed skill without a code makes the dispatch refuse. A subject that adds skills sends the flow's
  skills and its own together.
- `openplannerInteraction`: the kind of contact, only for a kind other than video.
- The variables the service maps to its subjects and to the language and channel preference, with
  the value per code.

What the platform does with them, for example choosing a queue or a team, is set in its own flow.
A flow on the own queue sends nothing to a contact center.

### Not used by a flow

Below the services the page lists skills and pools that no flow in the services you see uses. That
is not an error: they may be ready for later, or used by a service you do not see.
