"""The plan as the plan page shows it: rows, refusals and the warnings to read first."""

from dataclasses import replace

from app.admin.configuration_view import ACTION_LABELS, document_lines, plan_view
from app.domain.configuration_changes import Change, ChangeAction, Refusal
from app.domain.configuration_plan import Plan
from app.domain.configuration_v1_names import PLATFORM_SECRET_KIND
from app.domain.errors import ErrorCode
from app.domain.held_changes import Line


def _(key: str, **_values: object) -> str:
    return key


def change(kind: str, action: ChangeAction, key: tuple[str, ...], *fields: str) -> Change:
    return Change(kind, key, key, "/".join(key), action, fields)


def test_changes_become_rows_with_field_names_and_deletes_have_none() -> None:
    plan = Plan(
        (
            change("group", ChangeAction.UPDATE, ("acme", "team"), "name", "timezone"),
            change("group", ChangeAction.DELETE, ("acme", "old")),
        ),
        (),
        "abc",
    )

    view = plan_view(plan, _)

    assert [(r.action, r.fields) for r in view.changes] == [
        ("update", "name, timezone"),
        ("delete", ""),
    ]
    assert view.deletes == 1
    assert view.can_apply
    assert view.plan_hash == "abc"
    assert view.warnings == ("admin.configuration.warning.deletes",)


def test_a_refusal_stops_the_apply_and_is_explained() -> None:
    plan = Plan(
        (change("group", ChangeAction.UPDATE, ("a", "b"), "name"),),
        (Refusal("organisations[a].groups[b]", ErrorCode.NOT_PERMITTED, "name"),),
        "abc",
    )

    view = plan_view(plan, _)

    assert not view.can_apply
    assert [(r.path, r.field) for r in view.refusals] == [("organisations[a].groups[b]", "name")]


def test_claim_values_and_the_webex_tokens_warn() -> None:
    plan = Plan(
        (
            change("organisation", ChangeAction.UPDATE, ("acme",), "idp_key"),
            change(PLATFORM_SECRET_KIND, ChangeAction.UPDATE, ("webex_service_app",), "secret"),
        ),
        (),
        "abc",
    )

    assert plan_view(plan, _).warnings == (
        "admin.configuration.warning.claims",
        "admin.configuration.warning.webex",
    )


def test_a_plan_without_changes_cannot_be_applied() -> None:
    assert not plan_view(Plan((), (), "abc"), _).can_apply


def test_an_archive_is_its_own_row_with_the_field_it_marks_and_a_warning_that_is_no_delete() -> (
    None
):
    plan = Plan(
        (
            change("skill", ChangeAction.ARCHIVE, ("acme", "passport"), "archived"),
            change("service_flow", ChangeAction.ARCHIVE, ("acme", "balie", "advies"), "state"),
        ),
        (),
        "abc",
    )

    view = plan_view(plan, _)

    assert [(r.action, r.label, r.fields) for r in view.changes] == [
        ("archive", "admin.configuration.action.archive", "archived"),
        ("archive", "admin.configuration.action.archive", "state"),
    ]
    assert view.deletes == 0
    assert view.warnings == ("admin.configuration.warning.archives",)
    assert view.can_apply


def test_a_plan_with_too_many_changes_is_explained_and_offers_no_apply() -> None:
    plan = Plan(
        (change("group", ChangeAction.UPDATE, ("a", "b"), "name"),),
        (Refusal("", ErrorCode.CONFIGURATION_TOO_MANY_CHANGES),),
        "abc",
    )

    view = plan_view(plan, _)

    assert not view.can_apply
    assert [r.message for r in view.refusals] == ["admin.form.error.configuration_too_many_changes"]


def test_pools_without_a_code_are_a_warning_with_their_own_count() -> None:
    plan = Plan((change("group", ChangeAction.UPDATE, ("a", "b"), "name"),), (), "abc", left_out=2)

    view = plan_view(plan, _)

    assert view.warnings == ("admin.configuration.warning.pools_without_code",)
    assert view.counts == {"admin.configuration.warning.pools_without_code": 2}


def test_who_approves_sees_everything_a_document_does() -> None:
    """The lines are compared when it is carried out, so a change without a line would slip in."""
    update = ChangeAction.UPDATE
    moved = replace(
        change("log_destination", update, ("Splunk",), "url", "token", "enabled"),
        values={"url": "https://nieuw.example", "token": "geheim", "enabled": False},
        was={"url": "https://oud.example", "token": None, "enabled": True},
        secrets=frozenset({"token"}),
    )
    client = replace(
        change("api_client", ChangeAction.CREATE, ("Bot",), "name", "secret"),
        values={"name": "Bot", "networks": [], "enabled": True, "secret": "geheim", "other": None},
        secrets=frozenset({"secret", "other"}),
    )
    changes = (
        moved,
        client,
        change("log_destination", ChangeAction.CREATE, ("Leeg",)),
        change("log_destination", ChangeAction.DELETE, ("Oud",), "url"),
        change("group", update, ("acme", "team"), "name"),
    )

    lines = document_lines(Plan(changes, (), "abc"))

    does, new, gone = (ACTION_LABELS[a] for a in (update, ChangeAction.CREATE, ChangeAction.DELETE))
    assert lines == [
        Line(
            does,
            "https://nieuw.example",
            "https://oud.example",
            detail="log_destination Splunk: url",
        ),
        Line(does, secret=True, detail="log_destination Splunk: token"),
        Line(does, False, True, detail="log_destination Splunk: enabled"),
        Line(new, "Bot", detail="api_client Bot: name"),
        Line(new, secret=True, detail="api_client Bot: secret"),
        Line(new, True, detail="api_client Bot: enabled"),
        Line(new, detail="api_client Bot: networks", empty="admin.approvals.any_address"),
        Line(new, "log_destination Leeg", about=True),
        Line(gone, "log_destination Oud", about=True),
        Line(does, "group acme/team: name", about=True),
    ]
