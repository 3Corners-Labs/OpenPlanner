# Staffing of a capacity pool

A counted capacity pool says how many people work for the services that draw on it, and when.
That is what you set on these pages: the pool's **time zone**, its **weekly blocks** and its
**exceptions**. You open them from **Organisations → organisation → Overview → Skills and
capacity**, with **Staffing** next to the pool. Only organisation admins and the superuser may
change a pool's staffing (the right to manage capacity), each for their own organisations, and the
portal may ask you to log in again first. A pool of another organisation, an archived pool and an
existing pool (the staffing of a service itself) have no staffing pages.

A pool counts people, not names. Do not count the same person in a pool and in a service's own
staffing, or in two pools, at the same moment: the portal plans for two people where there is one,
and it cannot check that for you. What it can see, it shows: see *Own staffing of services on this
pool* below.

Flows of services that draw on the pool book on its staffing as soon as an administrator
activates them; the weekly blocks and exceptions on these pages are what they offer.

## Time zone

The blocks of a pool are read in the pool's own time zone, also when the services that draw on
the pool work in another one. Summer and winter time follow from the zone. Choose the zone first:
the weekly blocks and exceptions of a pool can be entered only after that.

The week card says which zone its times are read in. A block is a local time: when you save
another zone, the blocks keep their local times and so fall at other moments than before, and
the confirmation says so. On the day the clocks go forward an hour of local time does not
exist. When a block of that day touches it, a note above the week names the day and the blocks:
a block that ends in the missing hour ends at the change, a block that starts in it starts when
the hour is over, and a block that lies wholly in it does not take place.

## Shortfalls ahead

When more places are held in the pool than people are counted, the page lists those moments for
the coming days, with how many people are counted and how many places are held. How far ahead is
the organisation setting **Shortfall look-ahead (days)** (default 14). Nothing is moved or
cancelled: existing appointments stay, whatever you change in the staffing. Adjust the staffing,
or move appointments yourself. Each line also says which services hold the places at the start of
that stretch, with how many places each, so you know whose agenda to open.

## Own staffing of services on this pool

The page lists, per weekday, the services with a flow on this pool that also have weekly staffing
of their own at the same time as the pool, for example "Service X also has its own staffing on
Tuesday 11:00–12:00". It compares the weekly blocks of both, in the same time, whatever each
one's time zone; exceptions and holidays are not looked at. It is a warning, not a check: the
portal does not know whether the same people are counted in both. Nothing is blocked.

## Weekly blocks

A block runs from a start to an end time on a weekday, with the number of people counted at the
same time. Blocks of one day may not overlap; touching blocks are fine. Enter 0 people for a
lunch break. **Change** edits a block, **Split** cuts it in two touching blocks (the second part
gets its own number and label, for example 0 and "Lunch"), **Remove** deletes it. A change
applies to appointments made from then on.

Each block says what it is kept for: **appointments**, **direct call** (work without an
appointment), or both. Appointments are never placed in a block kept for direct calls, and the
other way round. A block can have a label that only administrators see, and a period in which it
applies.

## Exceptions

An exception replaces the weekly blocks of one date: no staffing at all, or other blocks. The date
may not lie in the past. The holidays of the organisation's calendars close the pool as well,
unless an exception gives that date its own blocks.

Every change goes to the [audit log](audit.md) with the pool's code, never with a name or a number.
