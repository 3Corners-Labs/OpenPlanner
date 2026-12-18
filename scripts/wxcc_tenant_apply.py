"""Build a described Webex Contact Center test environment through the API, and take it down.

The executor of ``scripts/wxcc_tenant.py`` (``docs/wxcc-tenant.md``): it reads the tenant, makes
what the description names and the tenant lacks, and removes again what the description's
prefix marks. Four commands:

- ``snapshot FILE``: read only; per object ``exists`` or ``missing``, and ``extra`` for an
  object that carries the prefix and is not in the description.
- ``build FILE``: the build plan, object by object. A dry run unless ``--execute``.
- ``teardown FILE``: the teardown plan. A dry run unless ``--execute``.
- ``save-flows FILE --flows DIR``: export the described flows to files.

Safeguards, because this changes a tenant other people may use:

- Nothing is sent without ``--execute``, and ``--execute`` needs ``--org``: the id of the
  organisation you mean to change, compared with the one the token belongs to.
- A teardown also needs ``--prefix``, typed out, and removes only objects ``teardown`` of the
  description lists: found by their exact name, never by a pattern. A user is never deleted.
- Deleting a flow is permanent, so a flow is saved to ``--flows DIR`` first, or thrown away
  with ``--discard-flows``; without either the teardown is refused. A later build imports the
  saved flow again and rewrites the ids of the environment's objects by their names.
- An existing object is left as it is: a build creates, it never changes or deletes.
- The token comes from the environment (``WXCC_TENANT_TOKEN``, scope ``cjp:config_write`` to
  change, ``cjp:config_read`` to read) and a messaging asset's webhook from
  ``WXCC_TENANT_WEBHOOK_URL`` and ``WXCC_TENANT_WEBHOOK_SECRET``. None of them is printed, and
  neither is a user's address: a user is "user 1".

The calls and their bodies follow Cisco's API reference; ``docs/wxcc-tenant.md`` says which of
them have been seen working on a tenant.
"""

import argparse
import json
import os
import sys
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import httpx
from pydantic import ValidationError

from app.adapters.wxcc_config import PROJECT_ID
from scripts.wxcc_tenant import (
    HOME,
    KINDS,
    PREFIX,
    Flow,
    Step,
    Tenant,
    User,
    check,
    load_capabilities,
    marked,
    names_of,
    parse,
    teardown,
)
from scripts.wxcc_tenant_payloads import (
    WEBHOOK_SECRET_ENV,
    WEBHOOK_URL_ENV,
    Blocked,
    Context,
    masked,
    payload,
)

TOKEN_ENV = "WXCC_TENANT_TOKEN"  # noqa: S105 - the variable's name
PAGE_SIZE = 100
MAX_PAGES = 20
TIMEOUT_SECONDS = 30.0


@dataclass(frozen=True)
class Resource:
    """Where the API keeps one kind: the paths under ``/organization/{org}``."""

    listing: str
    create: str | None = None
    delete: str | None = None


RESOURCES = {
    "skills": Resource("/skill", "/skill", "/skill"),
    "skill_profiles": Resource("/skill-profile", "/skill-profile", "/skill-profile"),
    "multimedia_profiles": Resource(
        "/multimedia-profile", "/multimedia-profile", "/multimedia-profile"
    ),
    # A layout's content is not in version 1 of the syntax: made by hand, removed here.
    "desktop_layouts": Resource("/v2/desktop-layout", None, "/desktop-layout"),
    "teams": Resource("/team", "/team", "/team"),
    "users": Resource("/v2/user"),
    "queues": Resource(
        "/v2/contact-service-queue", "/v2/contact-service-queue", "/contact-service-queue"
    ),
    "channels": Resource("/v2/channel", "/channel", "/channel"),
    "assets": Resource("/v2/asset", "/asset", "/asset"),
    "entry_points": Resource("/v2/entry-point", "/entry-point", "/entry-point"),
    "sites": Resource("/site"),
}
"""Every kind the executor reads; ``flows`` live under the flow project instead."""


class Refused(Exception):  # noqa: N818 - an answer of the API, like ExportRefused
    """The API did not do what was asked: ``status`` and a short ``detail``."""

    def __init__(self, status: int, detail: str = "") -> None:
        """Keep the status and the detail for the step's outcome."""
        super().__init__(f"{status} {detail}".strip())
        self.status = status
        self.detail = detail


class Api:
    """The configuration API of one organisation, over an ``httpx.Client`` that holds the token."""

    def __init__(self, http: httpx.Client, org: str) -> None:
        """Take the client that holds the token, and the organisation it works on."""
        self.http = http
        self.org = org

    def config(self, path: str) -> str:
        """Return the address of a configuration object."""
        return f"/organization/{self.org}{path}"

    def flows(self, path: str = "") -> str:
        """Return an address under the organisation's flow project."""
        return f"/{self.org}/project/{PROJECT_ID}{path}"

    def send(self, method: str, path: str, **how: Any) -> Any:
        """Send one call and return its JSON, if any.

        Raises:
            Refused: For any answer that is not a success.
        """
        response = self.http.request(method, path, **how)
        if not response.is_success:
            raise Refused(response.status_code, " ".join(response.text.split())[:300])
        return response.json() if response.content else None

    def listing(self, path: str, size: str = "pageSize") -> list[dict[str, Any]]:
        """Return every item of a listing: the ``/v2`` shape with ``data``, or a plain list."""
        items: list[dict[str, Any]] = []
        for page in range(MAX_PAGES):
            body = self.send("GET", path, params={"page": str(page), size: str(PAGE_SIZE)})
            paged = isinstance(body, dict)
            data = [i for i in (body.get("data") if paged else body) or [] if isinstance(i, dict)]
            items.extend(data)
            # A plain list says nothing about its size, and the API may cap a page below what
            # was asked: only an empty page ends it.
            pages = int((body.get("meta") or {}).get("totalPages") or 1) if paged else MAX_PAGES
            if not data or page + 1 >= pages:
                break
        return items


class State:
    """What the tenant holds: per kind, the object under each name (a user: the address)."""

    def __init__(self) -> None:
        """Start empty; ``read_state`` fills it."""
        self.items: dict[str, dict[str, dict[str, Any]]] = {}

    def find(self, kind: str, name: str) -> dict[str, Any] | None:
        """Return the object of ``kind`` called ``name``, if the tenant has it."""
        return self.items.get(kind, {}).get(name.lower() if kind == "users" else name)

    def put(self, kind: str, name: str, item: Mapping[str, Any]) -> None:
        """Record an object that was just made."""
        self.items.setdefault(kind, {})[name] = dict(item)

    def drop(self, kind: str, name: str) -> None:
        """Forget an object that was just removed."""
        self.items.get(kind, {}).pop(name, None)


def read_state(api: Api) -> State:
    """Read every kind of object from the tenant.

    Raises:
        Refused: When a listing is refused.
    """
    state = State()
    for kind, resource in RESOURCES.items():
        key = "email" if kind == "users" else "name"
        for item in api.listing(api.config(resource.listing)):
            name = str(item.get(key) or "")
            state.put(kind, name.lower() if kind == "users" else name, item)
    for item in api.listing(api.flows("/flows"), size="size"):
        state.put("flows", str(item.get("name") or ""), item)
    return state


@dataclass(frozen=True)
class Outcome:
    """What happened to one step: ``outcome`` in a few fixed words, ``detail`` to explain."""

    number: int
    kind: str
    name: str
    outcome: str
    detail: str = ""

    def line(self) -> str:
        """Return the outcome as one line of output."""
        text = f"{self.number:02d} {self.kind} {self.name}: {self.outcome}"
        return f"{text} | {self.detail}" if self.detail else text


class Runner:
    """Carries out the plans of one description against one tenant."""

    def __init__(
        self,
        api: Api,
        tenant: Tenant,
        state: State,
        *,
        execute: bool = False,
        kinds: Sequence[str] = KINDS,
        flows_dir: Path | None = None,
        env: Mapping[str, str] | None = None,
    ) -> None:
        """Take the tenant's state as read, and what this run may do.

        Args:
            api: The organisation's configuration API.
            tenant: The description.
            state: What the tenant holds, from ``read_state``.
            execute: Send the calls; a dry run otherwise.
            kinds: The kinds this run touches.
            flows_dir: Where flows are saved to and imported from, if anywhere.
            env: The environment, for a messaging asset's webhook.
        """
        self.api = api
        self.tenant = tenant
        self.state = state
        self.execute = execute
        self.kinds = tuple(kinds)
        self.flows_dir = flows_dir
        self.context = Context(tenant, self._id, env or {})

    def build(self) -> Iterator[Outcome]:
        """Make what is missing, in the order of the build plan; stop at a refused call."""
        number = 0
        for kind in KINDS:
            for position, item in enumerate(getattr(self.tenant, kind), 1):
                number += 1
                if kind not in self.kinds:
                    continue
                name = f"user {position}" if kind == "users" else item.name
                outcome = self._outcome(number, kind, name, lambda k=kind, i=item: self._make(k, i))
                yield outcome
                if outcome.outcome == "failed":
                    return

    def teardown(self) -> Iterator[Outcome]:
        """Remove what the prefix marks, in the order of the teardown plan; stop at a refusal."""
        steps, _ = teardown(self.tenant, load_capabilities(HOME / "capabilities.json"))
        for step in steps:
            if step.kind not in self.kinds:
                continue
            outcome = self._outcome(
                step.number, step.kind, step.name, lambda s=step: self._remove(s)
            )
            yield outcome
            if outcome.outcome == "failed":
                return

    def save_flows(self) -> Iterator[tuple[str, str]]:
        """Export every described flow the tenant has to ``flows_dir``; yield name and result."""
        for flow in self.tenant.flows:
            found = self.state.find("flows", flow.name)
            if found is not None:
                self._save(flow.name, found)
            yield flow.name, "saved" if found is not None else "missing"

    def _outcome(self, number: int, kind: str, name: str, act: Any) -> Outcome:
        """Run one step and turn what it raises into an outcome."""
        try:
            outcome, detail = act()
        except Blocked as blocked:
            outcome, detail = "blocked", blocked.reason
        except Refused as refused:
            # What the API says about a user may hold their address: the status is enough.
            detail = str(refused.status) if kind == "users" else self._scrubbed(str(refused))
            outcome = "failed"
        return Outcome(number, kind, name, outcome, detail)

    def _scrubbed(self, text: str) -> str:
        """Return an answer of the API without the webhook values it may repeat."""
        for name in (WEBHOOK_SECRET_ENV, WEBHOOK_URL_ENV):
            if value := self.context.env.get(name):
                text = text.replace(value, "(set)")
        return text

    def _id(self, kind: str, name: str) -> str:
        """Return the id of an object, or in a dry run a stand-in for one a step will make."""
        found = self.state.find(kind, name)
        if found is not None:
            return str(found["id"])
        if not self.execute and self._will_exist(kind, name):
            return f"<id of {kind} {name}>"
        raise Blocked(f"{kind} {name} does not exist yet")

    def _will_exist(self, kind: str, name: str) -> bool:
        """Return whether an executed build would have made this object by now."""
        if kind not in self.kinds or kind not in KINDS or name not in names_of(self.tenant, kind):
            return False
        if kind == "flows":
            return self._saved(name) is not None
        return RESOURCES[kind].create is not None

    def _make(self, kind: str, item: Any) -> tuple[str, str]:
        if kind == "users":
            return self._assign(item)
        if self.state.find(kind, item.name) is not None:
            return "exists", ""
        if kind == "flows":
            return self._import(item)
        path = RESOURCES[kind].create
        if path is None:
            return "by hand", "its content is not in the description: make it in Control Hub"
        body = payload(kind, item, self.context)
        address = self.api.config(path)
        if not self.execute:
            return "would create", f"POST {address} {json.dumps(masked(body))}"
        # A channel is a form with one JSON part (and, for a logo of its own, a file).
        form = {"files": {"logoFileInfo": (None, json.dumps(body), "application/json")}}
        made = self.api.send("POST", address, **(form if kind == "channels" else {"json": body}))
        self.state.put(kind, item.name, made)
        return "created", ""

    def _assign(self, user: User) -> tuple[str, str]:
        """Give a user the teams and profiles the description names; keep what they have."""
        current = self._user(user)
        if current is None:
            raise Blocked("not a contact-center user of this tenant: add the user in Control Hub")
        teams = [str(t) for t in current.get("teamIds") or []]
        wanted = [self._id("teams", team) for team in user.teams]
        body: dict[str, Any] = {}
        if any(team not in teams for team in wanted):
            body["teamIds"] = teams + [team for team in wanted if team not in teams]
        for key, kind, name in (
            ("skillProfileId", "skill_profiles", user.skill_profile),
            ("multimediaProfileId", "multimedia_profiles", user.multimedia_profile),
        ):
            if name and current.get(key) != self._id(kind, name):
                body[key] = self._id(kind, name)
        return self._patch(current, body, ("exists", "would assign", "assigned"))

    def _detach(self, user: User) -> tuple[str, str]:
        """Take a user out of the environment's teams and profiles; the user stays."""
        current = self._user(user)
        if current is None:
            return "gone", ""
        ours = {
            kind: {
                str(found["id"])
                for name in names_of(self.tenant, kind)
                if marked(name, self.tenant.variables[PREFIX])
                and (found := self.state.find(kind, name)) is not None
            }
            for kind in ("teams", "skill_profiles", "multimedia_profiles")
        }
        teams = [str(t) for t in current.get("teamIds") or []]
        body: dict[str, Any] = {}
        if any(team in ours["teams"] for team in teams):
            body["teamIds"] = [team for team in teams if team not in ours["teams"]]
        for key, kind in (
            ("skillProfileId", "skill_profiles"),
            ("multimediaProfileId", "multimedia_profiles"),
        ):
            if current.get(key) in ours[kind]:
                body[key] = None
        return self._patch(current, body, ("gone", "would detach", "detached"))

    def _user(self, user: User) -> dict[str, Any] | None:
        """Return the user as the tenant holds them, with their teams; ``None`` when unknown."""
        found = self.state.find("users", user.email)
        if found is None:
            return None
        whole = self.api.send("GET", self.api.config(f"/user/{found['id']}"))
        return whole if isinstance(whole, dict) else found

    def _patch(
        self, current: Mapping[str, Any], body: Mapping[str, Any], words: tuple[str, str, str]
    ) -> tuple[str, str]:
        """Send a user's change; ``words`` are the outcomes for nothing to do, dry run and done."""
        nothing, would, done = words
        if not body:
            return nothing, ""
        if not self.execute:
            return would, f"PATCH {self.api.config('/user/<id>')} {json.dumps(body)}"
        self.api.send("PATCH", self.api.config(f"/user/{current['id']}"), json=dict(body))
        return done, ""

    def _import(self, flow: Flow) -> tuple[str, str]:
        """Import a saved flow under the ids the environment has now, and publish it."""
        saved = self._saved(flow.name)
        if saved is None:
            return "by hand", (
                "no saved flow: author it with the MCP tools or in Flow Designer, then build again"
            )
        text = json.dumps(saved["flow"])
        for old, (kind, name) in saved["ids"].items():
            if old in text:
                text = text.replace(old, self._id(kind, name))
        if not self.execute:
            return "would create", "import the saved flow with the ids of today, then publish it"
        kind_of_flow = {"flowType": "FLOW"}
        answer = self.api.send(
            "POST", self.api.flows("/v2/flows:import"), json=json.loads(text), params=kind_of_flow
        )
        made = answer.get("flow") or answer
        ident = str(made.get("id") or made.get("flowId"))
        self.api.send(
            "POST",
            self.api.flows(f"/flows/{ident}:publish"),
            json={"comment": "built from the description"},
            params=kind_of_flow,
        )
        self.state.put("flows", flow.name, {"id": ident, "name": flow.name})
        return "created", ""

    def _remove(self, step: Step) -> tuple[str, str]:
        if step.kind == "users":
            return self._detach(self.tenant.users[int(step.name.split()[-1]) - 1])
        found = self.state.find(step.kind, step.name)
        if found is None:
            return "gone", ""
        if step.kind == "flows":
            address = self.api.flows(f"/flows/{found['id']}")
            note = "saved first" if self.flows_dir else "not saved: it cannot be brought back"
        else:
            address = self.api.config(f"{RESOURCES[step.kind].delete}/{found['id']}")
            note = ""
        if not self.execute:
            return "would delete", f"DELETE {address}" + (f" ({note})" if note else "")
        if step.kind == "flows":
            if self.flows_dir:
                self._save(step.name, found)
            self.api.send("DELETE", address, params={"flowType": "FLOW"})
        else:
            self.api.send("DELETE", address)
        self.state.drop(step.kind, step.name)
        return "deleted", ""

    def _saved(self, name: str) -> dict[str, Any] | None:
        """Return the saved flow called ``name``: its document and the ids it was saved with."""
        path = self.flows_dir / f"{name}.json" if self.flows_dir else None
        if path is None or not path.is_file():
            return None
        saved: dict[str, Any] = json.loads(path.read_text())
        return saved

    def _save(self, name: str, found: Mapping[str, Any]) -> None:
        """Export a flow to ``flows_dir`` with the ids of the described objects, by name."""
        if self.flows_dir is None:
            raise Blocked("no directory to save the flow in")
        document = self.api.send(
            "GET", self.api.flows(f"/v2/flows/{found['id']}:export"), params={"version": "latest"}
        )
        ids = {
            str(item["id"]): [kind, described]
            for kind in (*KINDS, "sites")
            if kind not in ("users", "flows")
            for described in self._described(kind)
            if (item := self.state.find(kind, described)) is not None
        }
        self.flows_dir.mkdir(parents=True, exist_ok=True)
        saved = {"flow": document, "ids": ids}
        (self.flows_dir / f"{name}.json").write_text(json.dumps(saved, indent=2) + "\n")

    def _described(self, kind: str) -> list[str]:
        """Return the names of a kind the description uses (a site: those of its teams)."""
        if kind == "sites":
            return sorted({team.site for team in self.tenant.teams if team.site})
        return names_of(self.tenant, kind)


def snapshot(tenant: Tenant, state: State) -> Iterator[str]:
    """Yield, per described object, whether the tenant has it, and what else carries the prefix."""
    prefix = tenant.variables.get(PREFIX, "")
    for kind in KINDS:
        described = names_of(tenant, kind)
        for position, name in enumerate(described, 1):
            shown = f"user {position}" if kind == "users" else name
            word = "exists" if state.find(kind, name) is not None else "missing"
            yield f"{kind} {shown}: {word}"
        if kind == "users" or not prefix:
            continue
        for name in sorted(state.items.get(kind, {})):
            if marked(name, prefix) and name not in described:
                yield f"{kind} {name}: extra (carries the prefix, not in the description)"


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    commands = parser.add_subparsers(dest="command", required=True)
    for name in ("snapshot", "build", "teardown", "save-flows"):
        command = commands.add_parser(name)
        command.add_argument("file", type=Path)
        command.add_argument("--base-url", help="the API host, when not that of the region")
        command.add_argument("--org", help="the organisation id you mean; needed to change it")
        command.add_argument("--flows", type=Path, help="directory of saved flows")
        if name in ("build", "teardown"):
            command.add_argument("--execute", action="store_true", help="send the calls")
            command.add_argument("--kinds", help="only these kinds, separated by commas")
    commands.choices["teardown"].add_argument("--prefix", help="the prefix, typed out")
    commands.choices["teardown"].add_argument(
        "--discard-flows", action="store_true", help="delete flows without saving them"
    )
    return parser


def _description(path: Path, out: Any) -> tuple[Tenant | None, int]:
    """Read and check a description; ``None`` with the exit code when it cannot be applied."""
    try:
        tenant = parse(json.loads(path.read_text()))
    except ValidationError as error:
        for problem in error.errors(include_input=False, include_url=False):
            out(f"syntax {'.'.join(str(p) for p in problem['loc'])}: {problem['msg']}\n")
        return None, 2
    except ValueError as error:  # not JSON, or a variable that is not defined
        out(f"syntax: {error}\n")
        return None, 2
    errors = [f for f in check(tenant) if f.level == "error"]
    for finding in errors:
        out(f"error {finding.code} {finding.path}: {finding.message}\n")
    return (None, 1) if errors else (tenant, 0)


def _refusal(args: argparse.Namespace, tenant: Tenant, org: str | None) -> str | None:
    """Return why this run may not start, if anything stands in its way."""
    execute = getattr(args, "execute", False)
    kinds = (getattr(args, "kinds", None) or "").split(",")
    if getattr(args, "kinds", None) and not set(kinds) <= set(KINDS):
        return f"--kinds takes: {', '.join(KINDS)}"
    if args.org and org and args.org != org:
        return f"--org {args.org} is not the organisation of the token"
    if not (args.org or org):
        return "the token's organisation is unknown: name it with --org"
    if execute and not args.org:
        return f"--execute needs --org: the organisation you mean to change (the token's is {org})"
    if args.command == "save-flows" and not args.flows:
        return "save-flows needs --flows DIR"
    prefix = tenant.variables.get(PREFIX, "")
    if args.command == "teardown" and not prefix:
        return f"a teardown needs the variable {PREFIX}: it marks what may be removed"
    if args.command == "teardown" and execute and args.prefix != prefix:
        return f"a teardown needs --prefix {prefix}, typed out: it removes what carries it"
    return None


def main(
    argv: Sequence[str] | None = None,
    *,
    transport: httpx.BaseTransport | None = None,
    env: Mapping[str, str] | None = None,
) -> int:
    """Run a command; 1 for errors or a step that did not succeed, 2 for a refusal.

    Args:
        argv: The command line; the process's own when ``None``.
        transport: Stands in for the network in tests.
        env: Stands in for the process environment in tests.
    """
    args = _parser().parse_args(argv)
    values = os.environ if env is None else env
    out = sys.stdout.write
    tenant, code = _description(args.file, out)
    if tenant is None:
        return code
    token = values.get(TOKEN_ENV)
    if not token:
        out(f"refused: set {TOKEN_ENV} to a token of the test tenant\n")
        return 2
    base = args.base_url or f"https://api.wxcc-{tenant.region}.cisco.com"
    with httpx.Client(
        base_url=base,
        headers={"Authorization": f"Bearer {token}"},
        timeout=TIMEOUT_SECONDS,
        transport=transport,
    ) as http:
        try:
            return _run(args, tenant, http, values, out)
        except Refused as refused:
            out(f"failed: the tenant could not be read ({refused.status})\n")
        except httpx.HTTPError:
            out(f"failed: {base} could not be reached\n")
        return 1


def _organisation(http: httpx.Client) -> str | None:
    """Return the organisation the token belongs to, when the API tells."""
    response = http.get("/v2/subscriptions")
    org = (response.json().get("meta") or {}).get("orgId") if response.is_success else None
    return org if isinstance(org, str) else None


def _run(
    args: argparse.Namespace, tenant: Tenant, http: httpx.Client, env: Mapping[str, str], out: Any
) -> int:
    """Carry out one command against the tenant behind ``http``."""
    org = _organisation(http)
    refusal = _refusal(args, tenant, org)
    if refusal:
        out(f"refused: {refusal}\n")
        return 2
    execute = bool(getattr(args, "execute", False))
    state = read_state(api := Api(http, args.org or org or ""))
    kinds = (getattr(args, "kinds", None) or ",".join(KINDS)).split(",")
    runner = Runner(api, tenant, state, execute=execute, kinds=kinds, flows_dir=args.flows, env=env)
    sending = "executing" if execute else "dry run: nothing is sent (--execute sends)"
    out(f"organisation {api.org} | {tenant.name} | {args.command} | {sending}\n")
    if args.command == "snapshot":
        out("".join(f"{line}\n" for line in snapshot(tenant, state)))
        return 0
    if args.command == "save-flows":
        out("".join(f"flows {name}: {word}\n" for name, word in runner.save_flows()))
        return 0
    if args.command == "teardown":
        steps, kept = teardown(tenant, load_capabilities(HOME / "capabilities.json"))
        flows = [s.name for s in steps if s.kind == "flows" and state.find("flows", s.name)]
        if execute and flows and "flows" in kinds and not (args.flows or args.discard_flows):
            out(
                f"refused: deleting a flow is permanent ({', '.join(flows)}): save it with "
                "--flows DIR, or throw it away with --discard-flows\n"
            )
            return 2
    outcomes = list(
        _shown(runner.teardown() if args.command == "teardown" else runner.build(), out)
    )
    if args.command == "teardown":
        out("".join(f"kept {name}\n" for name in kept))
    stuck = any(o.outcome in ("failed", "blocked") for o in outcomes)
    return int(execute and stuck)


def _shown(outcomes: Iterator[Outcome], out: Any) -> Iterator[Outcome]:
    """Write each outcome as it comes, so a long run shows where it is."""
    for outcome in outcomes:
        out(outcome.line() + "\n")
        yield outcome


if __name__ == "__main__":
    sys.exit(main())
