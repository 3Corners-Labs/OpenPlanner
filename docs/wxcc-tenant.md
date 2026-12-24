# A contact-center tenant as a description

A small environment for building a Webex Contact Center (WxCC) test tenant from text, and for
taking it down again: one JSON document says what should exist (skills, teams, queues, the flow,
the entry point) next to the OpenPlanner services that send work to it. A script checks the
document and turns it into two ordered plans, one that builds the environment and one that
removes it. A person in Control Hub, an AI client with the Webex Contact Center MCP server or
the executor in this directory, which calls the configuration API, applies a plan. The check
and the plans call nothing; the executor sends nothing until it is told to.

It is a trial next to the product, not part of it: no route, no setting, no table. The live
tenant is still judged by `python -m app.cli wxcc-config-check` and **Check integration**
(runbook, *Checking the WxCC routing configuration*).

| File | What |
|---|---|
| `scripts/wxcc_tenant.py` | the syntax (Pydantic models), the check and the plan |
| `scripts/wxcc_tenant_apply.py` | the executor: reads the tenant, builds what is missing, removes what the prefix marks |
| `scripts/wxcc_tenant_payloads.py` | what the configuration API is sent for each kind of object |
| `docs/wxcc-tenant/v1.json` | the JSON Schema of the syntax, generated; a test fails when it differs |
| `docs/wxcc-tenant/example.json` | an example: one team with two skills; a service whose bookings become work items on a skills-based queue, and one whose bookings become conversations |
| `docs/wxcc-tenant/capabilities.json` | per kind of object: the call of the configuration API that makes it and the one that removes it, the MCP tools, and where a person does it |

```sh
uv run python -m scripts.wxcc_tenant check docs/wxcc-tenant/example.json   # 0 ok, 1 errors, 2 syntax
uv run python -m scripts.wxcc_tenant plan docs/wxcc-tenant/example.json    # refused while errors remain
uv run python -m scripts.wxcc_tenant plan docs/wxcc-tenant/example.json --teardown  # the way back
uv run python -m scripts.wxcc_tenant schema > docs/wxcc-tenant/v1.json # after changing the syntax
```

The example is not a tenant of yours: the tests read it, and it stays as it is. For a tenant,
copy it to a folder outside the repository under the tenant's name (`lab.json` in the commands
below) and change the copy: a real description names staff addresses, and its secrets stand
beside it (*The secrets*).

## The syntax (version 1)

The names are our own and say what should exist. They are not platform payloads: whoever applies
the description reads the platform's field names from the platform (Control Hub, or the input
schema of the MCP tool). An unknown key is refused, so a typing error is never ignored.

Top level: `version` (1), `name`, `region` (`eu1`, `eu2`, `us1`, `ca1`, `anz1`, `jp1`, `sg1`),
`variables`, then one list per kind. The kinds are listed in the order they are applied; each refers only to
kinds above it, by name.

| Kind | Keys (default) | Refers to |
|---|---|---|
| `skills` | `name`, `code` (empty: the name), `type` (`boolean`; `proficiency`, `text`, `enum`), `values` (for `enum`) | – |
| `skill_profiles` | `name`, `skills`: list of `skill`, `value` (`true`) | skills |
| `multimedia_profiles` | `name`, `work_item` (1), `custom_messaging`, `telephony`, `chat`, `email`, `social` (0) | – |
| `sites` | `name`, `multimedia_profile` (the platform asks every site for one) | multimedia profiles |
| `desktop_layouts` | `name`, `description` (the layout's content is not in version 1) | – |
| `teams` | `name`, `site` (a name: one of `sites`, or a site the tenant already has), `skill_profile`, `multimedia_profile`, `desktop_layout` | the three profiles |
| `users` | `email`, `teams`, `skill_profile`, `multimedia_profile` | teams, profiles |
| `queues` | `name`, `channel_type` (`work_item`; `custom_messaging`, …), `routing` (`skills_based`; `longest_available_agent`), `teams` | teams |
| `channels` | `name`, `type` (`work_item`; `custom_messaging`) | – |
| `assets` | `name`, `channel`, `business_address`, `data_schema` (`openplanner`, for a work item asset), `message_webhook` (`openplanner`, for a messaging asset) | channels |
| `flows` | `name`, `variables`, `probe` (true), `screen_pop` (true), `messages_before_queue` (false), `routes`, `fallback_queue` | queues, skills |
| `entry_points` | `name`, `channel_type` (`work_item`; `custom_messaging`), `asset`, `flow`, `active` (true) | assets, flows |

`services` is the OpenPlanner side, one entry per service (group) that sends work to the tenant:
`slug`, `routing_value` (empty: the slug), `task_kind` (`form`, a work item; or `conversation`),
`channel` and `business_address` (the two fields of the service's *Contact center* settings),
and `requirements`: each set of contact-center skill
codes one of its bookings can require, for example `[["intake"], ["advies", "intake"]]`.

### Variables: the prefix marks what belongs to the environment

`variables` holds values the description names more than once. One of them has a meaning:
`prefix` is the first part of the name of every object this environment makes, and so the mark
of what a teardown may remove.

```json
"variables": {"prefix": "LAB"},
"skills": [{"name": "{prefix}_intake", "code": "intake"}],
"queues": [{"name": "{prefix}_openplanner_balie", "teams": ["{prefix}_balie"]}]
```

`{name}` in any value is replaced before the description is read, so the check and the plans
show `LAB_openplanner_balie`. The same description with another prefix is a second environment
next to the first, in the same tenant. A variable's name is lower case (`[a-z][a-z0-9_]*`); a
value that names a variable which is not defined is refused as a syntax error (exit code 2);
keys are never replaced, and a variable's own value is taken as written. The queue naming advice
still holds: name parts are split on `-`, `_` and spaces, so `LAB_openplanner_balie` is named
after `balie`.

An object carries the prefix when its name is the prefix or starts with it followed by `_`, `-`
or a space: `LAB_balie` does, `LABEL_other` and `Global Layout` do not. What the description
only uses (the tenant's default desktop layout, a shared team) is named without the prefix and
is never removed.

A skill's `code` is what OpenPlanner sends in `openplannerSkills` (the skill's contact-center
code on *Skills and capacity*). It lets the skill's name carry the prefix while the code, and so
OpenPlanner's own settings, stay the same in every environment.

### A flow is described by what it does

A flow names its routes, not its activities. A route is `when` (flow variable to value, all must
hold), `require` (the skill requirement set on the contact: `skill`, `value`, `op` `is` or
`at_least`) and `queue`. The first route that matches wins, so the most specific comes first;
`fallback_queue` takes the rest. `probe` and `screen_pop` are the two fixed parts of
[the sample flow](wxcc-sample-flow.md): a work item of kind `probe` ends before any queue
(ADR 0082), and the agent gets a Screen Pop of `meetingLink`.

A route may test the three variables OpenPlanner writes without declaring them
(`docs/webhooks.md`, *Outbound: WxCC work item*):

| Variable | Value |
|---|---|
| `openplannerGroup` | the service's routing value |
| `openplannerSkills` | the contact-center codes of the skills the booking requires, sorted and joined by commas; absent when it requires none |
| `openplannerInteraction` | the interaction kind, only when it is not `video` |

Any other variable (a routing variable of ADR 0081, such as the subject) is declared in the
flow's `variables` first.

**One service, one team, several skills.** The example describes the layout the product owner
described on 2026-12-17: a service is one team and one skills-based queue; the participant's subject
decides which skills the booking requires, and the flow sets them as the requirement. An agent
with several skills is in that one team, so capacity is not managed per skill.

### Two kinds of task: a work item or a conversation

A work item is not a conversation: the agent sees its fields and its link and cannot write to
the participant in it (Cisco's release notes call it a non-conversational task). Chat with the
participant is the other kind of task OpenPlanner sends, a `customMessaging` conversation
(ADR 0123 steps 7a to 7c; *Kind of contact-center task* in the service's settings). A contact
moment is one task of one kind, so a service is `form` or `conversation`, and each kind has a
chain of its own:

| | `form` (work item) | `conversation` |
|---|---|---|
| channel, entry point, queues | type `work_item` | type `custom_messaging` |
| asset | `data_schema` `openplanner` | `message_webhook` `openplanner`: the address and secret of *Chat messages* in the portal (runbook, *Chat messages of a conversation task*) |
| flow | ends the probe, Screen Pop of `meetingLink` | queues at once: `messages_before_queue` false |
| routing | `openplannerGroup`, `openplannerSkills`, routing variables | the same |

The two assets may share one business address: the channel's name selects the asset. The
conversation rules come from the runs on the lab tenant
(`docs/research/call-page-on-the-meetings-sdk.md`, 9.3 and 9.4): a flow step that sends a
message while OpenPlanner's address cannot be reached ends the task, and the sample messaging
flow's greeting, wait for a first message and repeating queue text do not suit an appointment.

## What the check holds

Errors block (exit code 1); warnings are advice.

| Code | Level | When |
|---|---|---|
| `duplicate` | error | a name is used twice within a kind, two skills share a code, or two assets of one channel share a business address |
| `reference` | error | a name refers to an object the description does not hold |
| `skill.value` | error | a profile value or a requirement does not fit its skill's type |
| `route.variable` | error | a route tests a variable the flow does not declare |
| `route.not_skills_based` | error | a route sets a requirement and queues to a queue that is not skills based |
| `route.unstaffed` | warning | no agent of the queue's teams holds a route's skills together (an agent's own profile, else the team's) |
| `multimedia.capacity` | warning | the team of a work item queue has a multimedia profile that takes no work item, or the team of a custom messaging queue one that takes no custom messaging |
| `service.channel` | error | the service's channel is not of the type of its kind of task |
| `service.asset` | error | no asset on that channel has the service's business address |
| `service.schema` | error | the asset of a `form` service lacks the work item data schema |
| `service.message_webhook` | error | the asset of a `conversation` service does not deliver its messages to OpenPlanner |
| `service.entry_point` | error | no active entry point of that type for that asset |
| `queue.type` | error | the service's flow queues to a queue of another channel type |
| `skills.unrouted` | error | work that requires a set of skills would reach a queue without that requirement |
| `service.branch` | warning | the flow has no route for the service's routing value (it takes the fallback queue) |
| `queue.naming` | warning | no queue the service reaches is named after its routing value (the naming advice of `wxcc-config-check`) |
| `flow.probe`, `flow.screen_pop` | warning | the flow of a `form` service lacks the probe branch or the Screen Pop |
| `flow.messages` | warning | the flow of a `conversation` service sends or awaits a message before the queue |

The service rows are the chain of the runbook (*Matching a group to its queue*), read from the
description instead of from the tenant.

## Building an environment and taking it down

`capabilities.json` records, per kind, the ways an object is made and removed, as Cisco
documented them on the date in the file:

- **The configuration API** (`api`, `api_remove`). Cisco's API reference documents create,
  update and delete for every kind in the syntax: skills, skill profiles, multimedia profiles,
  desktop layouts, teams, queues, channels, assets and entry points under
  `/organization/{orgid}/…`, and flows (import, publish, delete) under
  `/{orgId}/project/{projectId}/…`. Writes need the scope `cjp:config_write`; OpenPlanner's own
  service app needs only `cjp:config_read` for its checks, so use a separate integration or
  service app of the test tenant for writing.
- **The MCP server** (`read`, `write`, `remove`). Its page names fewer writes: flows can be
  authored (`wxcc-create-flow` and its helpers, a dry run with `wxcc-validate-flow`) but not
  published or deleted, entry points can be written and deleted (`wxcc-admin-config`), and
  queues, teams, users and skill profiles can only be read (`wxcc-view-config`).
- **By hand** (`by_hand`): the screen in Control Hub.

A plan line names every way there is, the configuration API first. When Cisco adds a call or a
tool, change the file; the plans follow without a change of code.

```text
10 create queues LAB_openplanner_balie | api: POST /organization/{orgid}/v2/contact-service-queue | by hand: … | read back: wxcc-view-config contact-service-queue
```

### The way back

`plan --teardown` lists what to remove, in the reverse order of the build so nothing is removed
while something still refers to it: entry points, flows, assets, channels, queues, then the
users' assignments, teams, profiles and skills.

- Only an object that carries the prefix is removed. Everything else the description names is
  printed as `kept`.
- A user is never deleted. A user who is in a team of this environment or holds one of its
  profiles gets a `detach` step before the team and the profiles go.
- A description without a `prefix` has no teardown: the command is refused (exit code 1).
- Deleting a flow through the API is permanent, by Cisco's description of the call.

The working agreement for whoever applies a plan, a person or a model:

1. Run `check`. A description with errors is not applied.
2. Run `plan`, or `plan --teardown`, and follow its order.
3. Per step, read first. Building: the object may exist; create what is missing, change what
   differs. Taking down: find the object by its exact name and remove that one; a name that is
   not in the teardown plan is never removed, whatever it looks like.
4. A step without an `api` or `mcp` way is for a person: give them the values from the
   description and the screen from the plan, then read the result back.
5. A flow through the MCP tools: start from `wxcc-get-flow-template`, look up activities with
   `wxcc-describe-activity` and ids with `wxcc-get-choices`, validate with `wxcc-validate-flow`
   without saving, then create it. Publishing is the API's publish call or Flow Designer.
6. Every write and every removal is confirmed by a person before it is sent, and is done on a
   test tenant: the MCP server labels its write tools destructive.
7. Afterwards the live tenant is checked by OpenPlanner: `wxcc-config-check`, then **Check
   integration** on the service.

A description of a real tenant holds staff addresses: keep it outside the repository. It never
holds participant data, tokens or an asset's webhook secret. The plans number users and print
no address.

## The executor

`scripts/wxcc_tenant_apply.py` carries out the plans through the configuration API. Every
command reads the tenant first; none sends a change without `--execute`.

```sh
uv run python -m scripts.wxcc_tenant_apply shape lab.json        # the fields the tenant answers with
uv run python -m scripts.wxcc_tenant_apply snapshot lab.json     # exists, missing, extra
uv run python -m scripts.wxcc_tenant_apply build lab.json        # dry run: the calls and bodies
uv run python -m scripts.wxcc_tenant_apply build lab.json --execute --org ORG_ID
uv run python -m scripts.wxcc_tenant_apply teardown lab.json     # dry run
uv run python -m scripts.wxcc_tenant_apply teardown lab.json --execute --org ORG_ID \
    --prefix LAB --flows ../flows
```

**The secrets.** The token and a messaging asset's webhook stand in a file beside the
description, with its name: `lab.env` for `lab.json` (`--env-file` names another). The executor
reads it by itself:

```sh
# lab.env, beside lab.json, outside any repository; chmod 600
# The access token, not the refresh token or a client secret.
WXCC_TENANT_TOKEN=
# Only a messaging asset needs these: the address and secret of Chat messages in the portal.
WXCC_TENANT_WEBHOOK_URL=
WXCC_TENANT_WEBHOOK_SECRET=
```

A file that other accounts can read, or that stands inside a git repository, is refused, and a
line that is wrong is named by its number only. A comment is a line of its own that starts with
`#`; a name left empty counts as not given. A run says in a `note` line which names it took
from the file, never a value. The same names set in the shell win over the file, for one
command with another token:

```sh
WXCC_TENANT_TOKEN="$(pbpaste)" uv run python -m scripts.wxcc_tenant_apply snapshot lab.json
```

What does not look like an access token (too short, more than one word) is refused before
anything is sent; a token the platform does not accept is reported with its size, not its value.

| Outcome | Meaning |
|---|---|
| `exists`, `gone` | nothing to do: a build leaves an existing object as it is, a teardown finds nothing to remove |
| `would create`, `would assign`, `would delete`, `would detach` | a dry run: the call it would send, with `<id of …>` for an object an earlier step makes |
| `created`, `assigned`, `deleted`, `detached` | sent, and accepted |
| `blocked` | waits for something the line names (a flow, a user, a value of the environment); later steps go on |
| `by hand` | not made by the executor: a flow without a saved file, a desktop layout |
| `failed` | the API refused; the run stops there. Run it again after the cause is gone: what exists is skipped |

Exit code 0, 1 when an executed run has a `blocked` or `failed` step, the description has
errors or the tenant cannot be read, 2 for a refusal before anything is read or sent.

**The shape of the answers.** `shape` asks each listing for a few objects and prints the names
of their fields, with a value only where it is a fixed word of the API (`SKILLS_BASED`), a
boolean or a small number; a name, a description, an id and any other text is `text`, and of a
user only the field names are shown. It is how the bodies in `scripts/wxcc_tenant_payloads.py`
are compared with objects that someone made by hand in the tenant, before the first write.
`--kinds tenant_configuration,organization_setting` shows what the tenant as a whole is set to
(read only): a waiting time for work items or custom messaging there tells that the tenant has
that digital feature.

**Reading the tenant.** The configuration answers only on the host of the organisation's own
region; another host answers 404. The executor tries the region of the description first and
the others after its 404, and says so in a `note` line (`--base-url` names a host and switches
this off). A listing is asked under the address the reference gives and, after a 404, under the
API's other version (`/x` and `/v2/x`). A kind that still cannot be read is printed as
`unreadable <kind>: GET <address> answered <status>`: a snapshot then shows its objects as
`unknown` and goes on, so one run names every address to correct; a build or a teardown is
refused, because a plan on a tenant that is only partly read would be wrong.

**Safeguards.** The executor changes a tenant other people may use, so:

- `--execute` needs `--org`, the id of the organisation you mean to change. It is compared with
  the organisation of the token; the first line of every run prints that id.
- A teardown also needs `--prefix`, typed out, and removes only the objects `plan --teardown`
  lists, each found by its exact name. `snapshot` shows other objects that carry the prefix as
  `extra`; no command removes them.
- A build creates and never changes or deletes. A user is never created or deleted: `assign`
  adds the teams and profiles of the description to what the user has, `detach` takes away
  those of this environment.
- `--kinds skills,skill_profiles` limits a run to those kinds, to try a tenant one kind at a
  time.
- The token (`WXCC_TENANT_TOKEN`; scope `cjp:config_write` to change, `cjp:config_read` to
  read) and a messaging asset's webhook (`WXCC_TENANT_WEBHOOK_URL`,
  `WXCC_TENANT_WEBHOOK_SECRET`: the address and secret of *Chat messages* in the portal) come
  from the file of secrets or the environment, never from the description or an argument. They
  are not printed, also not when the API repeats a request in a
  refusal; a user is "user 1" and what the API says about a refused user is left out.

**Flows.** The executor does not write a flow's content: author it once with the MCP tools or
in Flow Designer, under the name in the description. Until the flow exists its entry point is
`blocked`; the next build makes it. From then on the flow travels with the environment:

- `teardown --flows DIR` exports the flow to `DIR/<name>.json` before it deletes it, together
  with the ids of the described objects by name. Without `--flows` a teardown that would delete
  a flow is refused, unless `--discard-flows` says the flow may be lost.
- `build --flows DIR` imports the saved flow again, with every saved id replaced by the id the
  object of that name has now (a rebuilt queue has a new id), and publishes it.
- `save-flows --flows DIR` exports without removing anything.

A saved flow holds routing values, queue names and the tenant's ids, no participant data; keep
the directory outside the repository, with the description.

**Fixed values.** A description does not hold a queue's service level (60 s), its largest
number of contacts (50) and time in queue (3600 s), a channel's icon or a messaging channel's
policy (5000 characters, no attachments). They are constants in
`scripts/wxcc_tenant_payloads.py`: values of a test environment, not settings of the product.

## Not yet seen

- Seen on a test tenant on 2026-12-21: `/site` ignores `page` and answers every page with the same
  list. `read_listing` stops at a page without a new item; a list as long as the page asked for
  then counts as not read whole.
- Seen on a test tenant on 2026-12-18: every listing is read (the region is found, the
  addresses answer), and a skill, a skill profile, a multimedia profile, a site and a team are
  made, and a queue of each kind (skills based and longest available on work items, custom
  messaging). The tenant wanted `skillType` in upper case (`BOOLEAN`) where the reference shows
  `Boolean` (of the other three types only the spelling is assumed), and a multimedia profile
  with `manuallyAssignable`, which the reference calls optional; it refused
  `checkAgentAvailability` and `maxActiveContacts` on a work item queue, which the reference
  requires, and wanted `imiOrgType` on a custom messaging queue, which the reference names for
  an entry point only (`MIXED_MODE` was accepted). On 2026-12-22 the same tenant refused
  `imiOrgType` on a custom messaging entry point (`unsupported property`): only the queue
  carries it. No other kind has been written
  and nothing has been removed yet: those calls and bodies come from Cisco's pages, not from a
  run, and the MCP server has not been used at all.
  The executor is tested against a tenant in memory (`tests/fakes/wxcc_config_api.py`) that
  answers as the reference describes. Try a real tenant one kind at a time (`--kinds`), dry run
  first, and correct `scripts/wxcc_tenant_payloads.py` where the tenant answers otherwise.
- The calls the reference describes least, most likely to need a correction: making a channel
  (a form with one JSON part, `logoFileInfo`, and a Momentum icon name), a user's change (a
  partial update with `teamIds`, `skillProfileId`, `multimediaProfileId`; emptying a profile
  with `null`), and a skills-based queue (`routingType` `SKILLS_BASED` with `queueRoutingType`
  `TEAM_BASED`, as in the reference's example).
- *Apply*'s flows (ADR 0132 step 3). Seen on a test tenant on 2026-12-21: `v2/flows:import`
  refuses Flow Designer's own export format with 400 ("The provided request body is not
  readable", a plain sentence in `errors`), so *Apply* sends the same layout as a Flow API
  document (`as_api_document`: `nodes`, `edges`, `eventFlows`), which `v2/flows:validate` (a dry
  run) found valid; an asset was made as sent, and the flows listing answers under `/flows`. Not
  yet seen: the import and `flows/{id}:publish` themselves, and the words of a
  custom messaging Queue Contact and of `associatedChannels` (`CUSTOM_MESSAGING`,
  `customMessaging`; the latter is the reference's own example). An entry point is made with its
  asset, channel, flow, the flow's version label (`flowTagId`) and the service level, without `maximumActiveContacts`, which the tenant
  refused on a work item queue; a custom messaging entry point gets `imiOrgType`. A refusal shows
  the platform's reason on the page.
- An entry point with a flow needs `flowTagId` (test tenant, 2026-12-21: "flowTag is null/empty
  or not valid for flowId"). *Apply* and the executor send `Latest`, the label the platform moves
  at every publish; the entry point has not been made with it yet.
- Whether an exported flow imports unchanged through the API.
- The value of an `enum` skill in a skill profile: the executor reports it as `blocked`.
- Whether a flow made through `wxcc-create-flow` or the API's import opens complete in Flow
  Designer. A flow in the API's FlowV2 format imported through Flow Designer's own import as an
  empty canvas ([sample flow](wxcc-sample-flow.md), *What is verified*).
- How a flow sets a skill requirement from `openplannerSkills`. The description therefore names
  one route per set of codes, which a Case on the variable can always express.
- Which count of a multimedia profile a conversation uses. The API names `workItem` and
  `customMessaging` next to chat, email and social, and the check holds each for its own kind of
  queue; on the lab tenant the test agent's desktop showed capacity 0 on every channel but
  voice (research, first run; not solved).
- Removing a site: the reference says the platform refuses while the site still has teams or
  users of others.
- The meeting inside the agent desktop for a conversation: the Screen Pop on a flow variable
  `meetingLink` raised no error and showed nothing (research, eighth run).
- The Control Hub screens of skills, skill profiles, teams, users and desktop layouts; the file
  says where a screen is still to be confirmed.
