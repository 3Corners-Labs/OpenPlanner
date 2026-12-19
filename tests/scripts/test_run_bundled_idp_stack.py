"""The stack of the bundled identity provider's browser run (ADR 0090 step 3, ADR 0095 step 5).

``scripts/run-bundled-idp-stack.sh`` starts Keycloak with the realm that the render script makes
from the template, and the app next to it; ``e2e/bundled-idp/bundled-idp.spec.ts`` logs in as
``super``. Both need Docker and a browser and run in CI (the chromium accessibility job). These
tests run the script's own ``prepare`` step, which needs no Docker, and keep the pieces that must
agree honest: the addresses it chooses end up in the realm and in the file the app reads, the
realm gives ``super`` the required actions and the one-time code policy the spec relies on, and
the way it starts Keycloak is the way ``docker-compose.yml``'s service ``idp`` does.
"""

import json
import os
import re
import shutil
import subprocess
from pathlib import Path
from typing import Any

import pytest

from tests.scripts.test_render_keycloak_realm import read_env
from tests.support.compose import compose_file

REPO = Path(__file__).parents[2]
SCRIPT = REPO / "scripts/run-bundled-idp-stack.sh"
BASH = shutil.which("bash") or "/bin/bash"
APP_PORT = "18123"
IDP_PORT = "18124"
"""Other than the script's defaults, so that the test proves the values are used, not remembered."""


def run_script(*arguments: str, work: Path | None = None) -> subprocess.CompletedProcess[str]:
    """Run the script with the test's ports and, when given, a work directory."""
    env = {
        **os.environ,
        "BUNDLED_IDP_E2E_APP_PORT": APP_PORT,
        "BUNDLED_IDP_E2E_IDP_PORT": IDP_PORT,
    }
    if work is not None:
        env["BUNDLED_IDP_E2E_DIR"] = str(work)
    return subprocess.run(  # noqa: S603 - fixed argv, no shell
        [BASH, str(SCRIPT), *arguments],
        capture_output=True,
        text=True,
        check=False,
        env=env,
    )


@pytest.fixture
def prepared(tmp_path: Path) -> tuple[Path, dict[str, Any]]:
    """The work directory the script prepared, and the realm it rendered."""
    result = run_script("prepare", work=tmp_path)
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == str(tmp_path)
    realm: dict[str, Any] = json.loads((tmp_path / "secrets/keycloak-realm.json").read_text())
    return tmp_path, realm


def test_the_realm_and_the_login_follow_the_addresses_of_the_stack(
    prepared: tuple[Path, dict[str, Any]],
) -> None:
    work, realm = prepared
    app_env = read_env(work / "secrets/keycloak-app.env")

    clients = {client["clientId"]: client for client in realm["clients"]}
    assert clients["openplanner-admin"]["redirectUris"] == [
        f"http://127.0.0.1:{APP_PORT}/admin/callback"
    ]
    assert read_env(work / "secrets/keycloak.env")["KC_HOSTNAME"] == f"http://127.0.0.1:{IDP_PORT}"
    assert app_env["OIDC_ISSUER"] == f"http://127.0.0.1:{IDP_PORT}/realms/openplanner"
    # What the app container is started with: the login of an installation.
    assert {"OIDC_DISCOVERY_URL", "OIDC_CLIENT_ID", "OIDC_CLIENT_SECRET"} <= set(app_env)


def test_the_spec_reads_what_the_script_prepared(prepared: tuple[Path, dict[str, Any]]) -> None:
    work, _ = prepared
    keycloak_env = read_env(work / "secrets/keycloak.env")

    # The spec takes the first password of `super`, and the config both addresses, from here.
    assert keycloak_env["KC_SUPER_PASSWORD"]
    assert keycloak_env["KC_OPENPLANNER_BASE_URL"] == f"http://127.0.0.1:{APP_PORT}"
    assert keycloak_env["KC_HOSTNAME"] == f"http://127.0.0.1:{IDP_PORT}"


def test_the_spec_walks_the_required_actions_the_realm_gives_super(
    prepared: tuple[Path, dict[str, Any]],
) -> None:
    _, realm = prepared

    users = {user["username"]: user for user in realm["users"]}
    assert users["super"]["requiredActions"] == ["UPDATE_PASSWORD", "CONFIGURE_TOTP"]
    # The spec's one-time codes follow the realm's policy (RFC 6238 defaults).
    assert realm["otpPolicyAlgorithm"] == "HmacSHA1"
    assert (realm["otpPolicyDigits"], realm["otpPolicyPeriod"]) == (6, 30)
    assert realm["otpPolicyLookAheadWindow"] >= 1  # the second login asks for the next period


def test_the_keycloak_image_is_the_one_of_the_compose_file() -> None:
    result = run_script("image")

    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == compose_file()["services"]["idp"]["image"]


def test_keycloak_starts_as_the_compose_service_idp_starts_it() -> None:
    service = compose_file()["services"]["idp"]
    script = SCRIPT.read_text()

    # Every variable and the command the script gives the container are the service's own.
    variables = re.findall(r"-e (KC_\w+)=(\S+) \\", script)
    assert len(variables) == 3
    for name, value in variables:
        assert str(service["environment"][name]).lower() == value.lower(), name
    command = re.search(r'"\$keycloak" (start-dev [^>]*?) >/dev/null', script)
    assert command, "the script starts Keycloak with start-dev"
    assert service["command"][1:] == command.group(1).split()[1:]
    assert service["command"][0].endswith("start-dev}")


def test_the_script_names_its_commands() -> None:
    result = run_script()

    assert result.returncode == 2
    assert "prepare | up APP_IMAGE | image | down" in result.stderr
