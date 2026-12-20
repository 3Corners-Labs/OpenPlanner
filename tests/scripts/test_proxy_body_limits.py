"""The bundled proxy's body limits leave room for configuration imports (ADR 0089, issue 504).

Caddy applies every ``request_body`` whose matcher fits and the smallest limit wins, so the test
works out the effective limit per path from the Caddyfile instead of looking for lines.
"""

import re
from fnmatch import fnmatchcase
from pathlib import Path

from app.config import AGENT_API_PREFIX, Settings

REPO = Path(__file__).parents[2]
CADDYFILE = (REPO / "deploy/proxy/Caddyfile").read_text()
UNITS = {"KB": 1000, "MB": 1000**2, "KiB": 1024, "MiB": 1024**2}
IMPORT_PATHS = {
    "/admin/settings/configuration/plan": "configuration_package_max_mb",
    "/admin/organisations/acme/configuration/plan": "configuration_package_max_mb",
    f"{AGENT_API_PREFIX}/configuration": "configuration_package_max_mb",
    f"{AGENT_API_PREFIX}/configuration/plan": "configuration_package_max_mb",
    f"{AGENT_API_PREFIX}/configuration/apply": "configuration_package_max_mb",
    "/admin/settings/texts/de/import": "text_import_max_mb",  # ADR 0004 §7
}
"""Every upload path with the setting whose ceiling its body limit has to leave room for."""


def _ceiling(setting: str) -> int:
    """Return the largest upload the ``setting`` allows, in bytes."""
    field = Settings.model_fields[setting]
    upper = next(m.le for m in field.metadata if hasattr(m, "le"))
    return int(upper) * 1024 * 1024


def _matchers() -> dict[str, tuple[bool, list[str]]]:
    """Return each named path matcher as (negated, patterns)."""
    found = {}
    for name, negated, patterns in re.findall(r"^\t(@\w+) (not )?path ([^\n]+)$", CADDYFILE, re.M):
        found[name] = (bool(negated), patterns.split())
    return found


def _limit(path: str) -> int | None:
    """Return the effective body limit in bytes for ``path``: the smallest that matches."""
    matchers = _matchers()
    sizes = []
    for name, size, unit in re.findall(r"request_body (@\w+) \{\s*max_size (\d+)(\w+)", CADDYFILE):
        negated, patterns = matchers[name]
        hit = any(fnmatchcase(path, pattern) for pattern in patterns)
        if hit != negated:
            sizes.append(int(size) * UNITS[unit])
    return min(sizes) if sizes else None


def test_every_import_path_takes_an_upload_of_its_settings_ceiling() -> None:
    for path, setting in IMPORT_PATHS.items():
        limit = _limit(path)
        assert limit is not None
        assert limit >= _ceiling(setting), path


def test_other_paths_keep_the_small_limits() -> None:
    assert _limit("/g/demo") == 64 * 1000
    assert _limit("/b/token") == 64 * 1000
    assert _limit("/admin/settings/other") == 1000**2
    assert _limit(f"{AGENT_API_PREFIX}/bookings") == 1000**2


def test_webhooks_take_the_applications_own_limit_from_one_rule() -> None:
    """ADR 0124 point 11: /webhooks/* is cut at the application's 64 KiB, by the webhook rule.

    The general limits leave the path out (a larger one would be applied beside it), and the rule
    is the one both the portal's name and a host of its own use.
    """
    from app.domain.inbound_gate import MAX_BODY_BYTES  # noqa: PLC0415

    assert _limit("/webhooks/webex") is None  # no general limit: the rule's own is the only one
    rule = re.search(r"^\(webhook_rules\) \{\n(.*?)^\}$", CADDYFILE, re.MULTILINE | re.DOTALL)
    assert rule, "the Caddyfile defines no webhook_rules snippet"
    (limit,) = re.findall(r"request_body \{\s*max_size (\d+)KiB\s*\}", rule.group(1))
    assert int(limit) * 1024 == MAX_BODY_BYTES
    assert "error @webhook_not_post 405" in rule.group(1)
    hooks = (REPO / "deploy/proxy/webhooks-site.caddy").read_text()
    assert "import webhook_rules" in hooks
    assert re.search(r"handle /webhooks/\* \{\s*\{\$WEBHOOK_MAIN_RULE\}\s*\}", CADDYFILE)


def test_the_two_names_of_the_one_listener_cannot_be_asked_for_over_each_others_handshake() -> None:
    """ADR 0124 point 11: with a webhook host of its own beside the portal on port 443, a request
    must carry the name its handshake asked for (421 otherwise), or the portal would be served to
    whoever reaches the webhook name."""
    options = re.match(r"\{\n(.*?)^\}$", CADDYFILE[CADDYFILE.index("\n{\n") + 1 :], re.S | re.M)
    assert options, "the Caddyfile has no global options block"
    servers = re.search(r"^\tservers \{\n(.*?)^\t\}$", options.group(1), re.S | re.M)
    assert servers, "the global options have no servers block"
    # The block is the portal's listener and the webhook host's alike: one setting for both.
    assert re.search(r"^\t\tstrict_sni_host$", servers.group(1), re.MULTILINE)
    assert "strict_sni_host" not in (REPO / "deploy/proxy/webhooks-site.caddy").read_text()
