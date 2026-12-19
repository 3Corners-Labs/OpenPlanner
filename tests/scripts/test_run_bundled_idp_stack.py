"""The stack of the bundled identity provider's browser run (ADR 0090 step 3, ADR 0095 step 5).

``scripts/run-bundled-idp-stack.sh`` starts Keycloak with the realm that the render script makes
from the template, and the app next to it; ``e2e/bundled-idp/bundled-idp.spec.ts`` logs in as
``super``. Both need Docker and a browser and run in CI (job *bundled identity provider*). These
tests keep the pieces that must agree honest without them: the addresses the script writes before
rendering end up in the realm and in the login half of the app's file, every name the script and
the spec read exists in what the renderer writes, and the Keycloak image is the one pin of the
compose file.
"""

import json
import re
import shutil
import subprocess
from pathlib import Path
from typing import Any

from tests.scripts.test_render_keycloak_realm import SCRIPT as RENDER_SCRIPT
from tests.scripts.test_render_keycloak_realm import read_env, render

REPO = Path(__file__).parents[2]
STACK = (REPO / "scripts/run-bundled-idp-stack.sh").read_text()
SPEC = (REPO / "e2e/bundled-idp/bundled-idp.spec.ts").read_text()
APP_PORT = "18123"
IDP_PORT = "18124"
"""Other than the script's defaults, so that the test proves the values are used, not remembered."""


def _rendered(directory: Path) -> tuple[dict[str, str], dict[str, str], dict[str, Any]]:
    """Render as the script prepares it: the two addresses in keycloak.env, then the renderer."""
    env = (
        f"KC_OPENPLANNER_BASE_URL=http://127.0.0.1:{APP_PORT}\n"
        f"KC_HOSTNAME=http://127.0.0.1:{IDP_PORT}\n"
    )
    result = render(directory, env)
    assert result.returncode == 0, result.stderr
    secrets = directory / "secrets"
    realm = json.loads((secrets / "keycloak-realm.json").read_text())
    return read_env(secrets / "keycloak.env"), read_env(secrets / "keycloak-app.env"), realm


def test_the_script_prepares_its_addresses_as_the_renderer_reads_them() -> None:
    # The script writes these two keys before rendering; the renderer must still know them.
    for key in ("KC_OPENPLANNER_BASE_URL", "KC_HOSTNAME"):
        assert f"{key}=" in STACK
        assert key in RENDER_SCRIPT.read_text()


def test_the_realm_and_the_login_follow_the_addresses_of_the_stack(tmp_path: Path) -> None:
    keycloak_env, app_env, realm = _rendered(tmp_path)

    clients = {client["clientId"]: client for client in realm["clients"]}
    admin = clients["openplanner-admin"]
    assert admin["redirectUris"] == [f"http://127.0.0.1:{APP_PORT}/admin/callback"]
    assert app_env["OIDC_ISSUER"] == f"http://127.0.0.1:{IDP_PORT}/realms/openplanner"
    assert keycloak_env["KC_HOSTNAME"] == f"http://127.0.0.1:{IDP_PORT}"


def test_every_value_the_stack_and_the_spec_read_is_written_by_the_renderer(
    tmp_path: Path,
) -> None:
    keycloak_env, app_env, _ = _rendered(tmp_path)

    read_by_stack = re.findall(r'read_var "\$app_env" (\w+)', STACK)
    assert sorted(read_by_stack) == [
        "OIDC_CLIENT_ID",
        "OIDC_CLIENT_SECRET",
        "OIDC_ISSUER",
    ]
    assert all(name in app_env for name in read_by_stack)
    # The spec reads the first password of `super` from secrets/keycloak.env.
    assert "KC_SUPER_PASSWORD=" in SPEC
    assert keycloak_env["KC_SUPER_PASSWORD"]


def test_the_spec_walks_the_required_actions_the_realm_gives_super(tmp_path: Path) -> None:
    _, _, realm = _rendered(tmp_path)

    users = {user["username"]: user for user in realm["users"]}
    assert users["super"]["requiredActions"] == ["UPDATE_PASSWORD", "CONFIGURE_TOTP"]
    # The spec's one-time codes follow the realm's policy (RFC 6238 defaults).
    assert realm["otpPolicyAlgorithm"] == "HmacSHA1"
    assert (realm["otpPolicyDigits"], realm["otpPolicyPeriod"]) == (6, 30)
    assert realm["otpPolicyLookAheadWindow"] >= 1  # the second login asks for the next period


def test_the_keycloak_image_is_the_one_of_the_compose_file() -> None:
    program = re.search(r"awk '([^']*)'", STACK)
    assert program, "the script reads the image with awk"
    found = subprocess.run(  # noqa: S603 - fixed argv, no shell
        [shutil.which("awk") or "awk", program.group(1), str(REPO / "docker-compose.yml")],
        capture_output=True,
        text=True,
        check=True,
    ).stdout.strip()

    assert re.fullmatch(r"quay\.io/keycloak/keycloak:\d+\.\d+\.\d+", found), found


def test_the_script_names_its_two_commands() -> None:
    result = subprocess.run(  # noqa: S603 - fixed argv, no shell
        [shutil.which("bash") or "bash", str(REPO / "scripts/run-bundled-idp-stack.sh")],
        capture_output=True,
        text=True,
        check=False,
    )

    assert result.returncode == 2
    assert "up APP_IMAGE | down" in result.stderr
