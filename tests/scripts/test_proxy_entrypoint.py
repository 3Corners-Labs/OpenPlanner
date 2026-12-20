"""The proxy's entrypoint: which certificate source it starts with, and the watcher (ADR 0070).

Runs ``deploy/proxy/entrypoint.sh`` with a fake ``caddy`` on the PATH that logs every ``run``
and ``reload`` with the ``TLS_DIRECTIVE`` it was given, so the shell logic is tested without
Docker. The real proxy is exercised by ``scripts/check-proxy.sh`` in CI.
"""

import json
import os
import re
import shutil
import subprocess
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path

import pytest

from app.domain.proxy_settings import DOCUMENT_NAME, TIMEOUTS, render_document
from app.domain.settings_registry import lookup
from app.domain.web_transport import BUNDLED_IDP_UPSTREAM
from tests.support.compose import compose_file

WEB_ADDRESS = compose_file()["services"]["proxy"]["environment"]["WEB_UPSTREAM"]
"""Web's fixed address and port on edge, as ``docker-compose.yml`` hands it to the proxy."""
ENTRYPOINT = Path(__file__).parents[2] / "deploy/proxy/entrypoint.sh"
SH = shutil.which("sh") or "/bin/sh"
FAKE_CADDY = """#!/bin/sh
# Fake caddy: records the command and the TLS_DIRECTIVE it was started or reloaded with.
echo "$1:${TLS_DIRECTIVE-unset}" >> "$CADDY_LOG"
echo "$1:${IDP_DIRECTIVE-unset}" >> "$CADDY_LOG.idp"
echo "$1:${WEB_UPSTREAM-unset}" >> "$CADDY_LOG.web"
echo "$1:${TRUSTED_PROXIES_DIRECTIVE-unset}" >> "$CADDY_LOG.trusted"
echo "$1:${PROXY_PROTOCOL_DIRECTIVE-unset}" >> "$CADDY_LOG.protocol"
echo "$1:${WAF_DIRECTIVE-unset}" >> "$CADDY_LOG.waf"
printf '%s\n' "$1:${PROXY_LOG_DIRECTIVE-unset}" | head -n 2 >> "$CADDY_LOG.logdir"
echo "$1:${READ_HEADER_TIMEOUT-} ${READ_BODY_TIMEOUT-} ${WRITE_TIMEOUT-} ${IDLE_TIMEOUT-}" \
  >> "$CADDY_LOG.timeouts"
if [ "$1" = run ]; then
  {
    printf 'main<%s>\n' "${WEBHOOK_MAIN_RULE-unset}"
    printf 'site<%s>\n' "${WEBHOOK_SITE_DIRECTIVE-unset}"
    printf 'networks<%s>\n' "${WEBHOOK_NETWORKS-unset}"
    printf 'http<%s>\n' "${HTTP_SITE_ADDRESSES-unset}"
    printf 'host<%s>\n' "${WEBHOOK_HOST-unset}"
  } >> "$CADDY_LOG.webhooks"
  sleep "${CADDY_RUN_SECONDS:-0}"
fi
if [ "$1" = reload ] && [ -n "${CADDY_RELOAD_FAILS:-}" ]; then exit 1; fi
"""


@pytest.fixture
def bin_dir(tmp_path: Path) -> Path:
    """A PATH with the fake caddy and the shell tools the script uses."""
    directory = tmp_path / "bin"
    directory.mkdir()
    (directory / "caddy").write_text(FAKE_CADDY)
    (directory / "caddy").chmod(0o755)
    for tool in ("sh", "head", "sleep", "echo", "cp", "mv", "chmod", "tr", "sed", "date"):
        real = shutil.which(tool)
        if real and not (directory / tool).exists():
            os.symlink(real, directory / tool)
    return directory


@dataclass(frozen=True)
class Outcome:
    """How the entrypoint ended: exit code, what it printed, what the fake caddy logged."""

    returncode: int
    stdout: str
    stderr: str
    logged: list[str]
    idp: list[str]
    web: list[str]
    trusted: list[str]
    timeouts: list[str]
    report: dict[str, str]
    protocol: str
    webhooks: dict[str, str] = field(default_factory=dict)
    """What the Caddyfile reads for ``/webhooks/*`` (ADR 0124 point 11), by variable."""


def run(bin_dir: Path, tmp_path: Path, run_seconds: int = 0, **env: str) -> Outcome:
    """Run the entrypoint and return how it ended.

    Output goes to files, not pipes: the watcher the script leaves behind inherits them, and
    with pipes the test would wait for it instead of for Caddy (the real container stops with
    Caddy, PID 1, and so does the watcher, which checks that PID).
    """
    log = tmp_path / "caddy.log"
    portal = tmp_path / "portal-certs"
    portal.mkdir(exist_ok=True)
    status = tmp_path / "proxy-status"
    status.mkdir(exist_ok=True)
    environment = {
        "PATH": str(bin_dir),
        "CADDY_LOG": str(log),
        "CADDY_RUN_SECONDS": str(run_seconds),
        "TLS_PORTAL_DIR": str(portal),
        "TLS_PORTAL_POLL_SECONDS": "1",
        "PROXY_STATUS_DIR": str(status),
        "WEB_UPSTREAM": WEB_ADDRESS,  # what docker-compose.yml always hands the proxy (ADR 0125)
        **env,
    }
    out, err = tmp_path / "stdout", tmp_path / "stderr"
    with out.open("w") as stdout, err.open("w") as stderr:
        process = subprocess.Popen(  # noqa: S603 - the repository's own script, fake caddy
            [SH, str(ENTRYPOINT)], env=environment, stdout=stdout, stderr=stderr, text=True
        )
        returncode = process.wait(timeout=30)
    time.sleep(1.5)  # let the watcher notice that caddy is gone and write its last line
    lines = log.read_text().splitlines() if log.exists() else []
    idp_log, web_log = Path(f"{log}.idp"), Path(f"{log}.web")
    trusted_log, timeouts_log = Path(f"{log}.trusted"), Path(f"{log}.timeouts")
    idp = idp_log.read_text().splitlines() if idp_log.exists() else []
    web = web_log.read_text().splitlines() if web_log.exists() else []
    trusted = trusted_log.read_text().splitlines() if trusted_log.exists() else []
    timeouts = timeouts_log.read_text().splitlines() if timeouts_log.exists() else []
    protocol_log = Path(f"{log}.protocol")
    protocol = protocol_log.read_text() if protocol_log.exists() else ""
    webhooks_log = Path(f"{log}.webhooks")
    webhooks = dict(
        re.findall(r"^(\w+)<(.*?)>$", webhooks_log.read_text(), re.MULTILINE | re.DOTALL)
        if webhooks_log.exists()
        else []
    )
    for used in (idp_log, web_log, trusted_log, timeouts_log, protocol_log, webhooks_log):
        used.unlink(missing_ok=True)  # the next run in the same test starts its own
    state = status / "state"
    report = dict(
        line.split("=", 1) for line in (state.read_text().splitlines() if state.exists() else [])
    )
    return Outcome(
        returncode,
        out.read_text(),
        err.read_text(),
        lines,
        idp,
        web,
        trusted,
        timeouts,
        report,
        protocol,
        webhooks,
    )


def write_pair(portal: Path, serial: str) -> None:
    """Write the three files the way ``web`` does: the pair first, the serial last."""
    (portal / "fullchain.pem").write_text("chain")
    (portal / "privkey.pem").write_text("key")
    (portal / "serial").write_text(serial + "\n")


def test_without_a_domain_nothing_starts(bin_dir: Path, tmp_path: Path) -> None:
    outcome = run(bin_dir, tmp_path, ACME_EMAIL="ops@example.nl")

    assert outcome.returncode == 1
    assert "TLS_DOMAIN is required" in outcome.stderr
    assert outcome.logged == []


def test_acme_is_the_default_without_any_pair(bin_dir: Path, tmp_path: Path) -> None:
    outcome = run(bin_dir, tmp_path, TLS_DOMAIN="afspraak.example.nl", ACME_EMAIL="ops@example.nl")

    assert outcome.returncode == 0, outcome.stderr
    assert outcome.logged == ["run:"]


def test_a_portal_pair_present_at_start_is_served_from_the_start(
    bin_dir: Path, tmp_path: Path
) -> None:
    portal = tmp_path / "portal-certs"
    portal.mkdir()
    write_pair(portal, "ab" * 32)

    outcome = run(bin_dir, tmp_path, TLS_DOMAIN="afspraak.example.nl", ACME_EMAIL="ops@example.nl")

    assert outcome.returncode == 0, outcome.stderr
    assert outcome.logged == [f"run:tls {portal}/fullchain.pem {portal}/privkey.pem"]
    assert "portal certificate " + "ab" * 32 in outcome.stdout


def test_the_watcher_reloads_when_the_pair_appears_and_when_it_is_withdrawn(
    bin_dir: Path, tmp_path: Path
) -> None:
    portal = tmp_path / "portal-certs"
    portal.mkdir()

    def change_the_pair() -> None:
        started = tmp_path / "caddy.log"
        deadline = time.monotonic() + 10
        while not started.exists() and time.monotonic() < deadline:
            time.sleep(0.05)  # caddy runs first, however slow the start under load
        time.sleep(0.2)
        write_pair(portal, "cd" * 32)
        time.sleep(2.5)
        (portal / "serial").unlink()

    changer = threading.Thread(target=change_the_pair)
    changer.start()
    outcome = run(
        bin_dir,
        tmp_path,
        run_seconds=6,
        TLS_DOMAIN="afspraak.example.nl",
        ACME_EMAIL="ops@example.nl",
    )
    changer.join()

    assert outcome.returncode == 0, outcome.stderr
    assert outcome.logged[0] == "run:"
    assert f"reload:tls {portal}/fullchain.pem {portal}/privkey.pem" in outcome.logged
    assert outcome.logged[-1] == "reload:"  # back to ACME
    assert outcome.logged.count("reload:") == 1  # an unchanged serial never reloads
    assert "portal certificate " + "cd" * 32 + " applied" in outcome.stdout
    assert "withdrawn; back to ACME" in outcome.stdout


def test_a_half_written_portal_pair_is_ignored(bin_dir: Path, tmp_path: Path) -> None:
    portal = tmp_path / "portal-certs"
    portal.mkdir()
    (portal / "serial").write_text("ef" * 32 + "\n")  # no PEM files yet

    outcome = run(bin_dir, tmp_path, TLS_DOMAIN="afspraak.example.nl", ACME_EMAIL="x@y.nl")

    assert outcome.logged == ["run:"]


def test_the_operators_files_win_and_the_watcher_never_runs(bin_dir: Path, tmp_path: Path) -> None:
    portal = tmp_path / "portal-certs"
    portal.mkdir()
    write_pair(portal, "ab" * 32)
    (tmp_path / "own.crt").write_text("cert")
    (tmp_path / "own.key").write_text("key")

    outcome = run(
        bin_dir,
        tmp_path,
        run_seconds=2,
        TLS_DOMAIN="afspraak.example.nl",
        TLS_CERT_FILE=str(tmp_path / "own.crt"),
        TLS_KEY_FILE=str(tmp_path / "own.key"),
    )

    assert outcome.returncode == 0, outcome.stderr
    assert outcome.logged == [f"run:tls {tmp_path}/own.crt {tmp_path}/own.key"]


def test_one_file_of_the_operators_pair_stops_the_container(bin_dir: Path, tmp_path: Path) -> None:
    outcome = run(
        bin_dir, tmp_path, TLS_DOMAIN="afspraak.example.nl", TLS_CERT_FILE="/certs/only.pem"
    )

    assert outcome.returncode == 1
    assert "go together" in outcome.stderr
    assert outcome.logged == []


# ADR 0112: the internal authority and the route to the bundled identity provider.


def internal(tmp_path: Path, *, published: bool = True) -> dict[str, str]:
    """The settings of an internal-CA run: a writable volume and, optionally, Caddy's root."""
    volume, pki = tmp_path / "internal-ca", tmp_path / "pki"
    volume.mkdir(exist_ok=True)
    pki.mkdir(exist_ok=True)
    if published:
        root = "-----BEGIN CERTIFICATE-----\nroot\n-----END CERTIFICATE-----\n"
        (pki / "root.crt").write_text(root)
    return {
        "TLS_DOMAIN": "docker01.example.nl",
        "TLS_INTERNAL": "true",
        "TLS_INTERNAL_CA_DIR": str(volume),
        "TLS_CA_ROOT": str(pki / "root.crt"),
    }


def test_the_internal_authority_needs_no_mailbox_and_publishes_only_the_root(
    bin_dir: Path, tmp_path: Path
) -> None:
    outcome = run(bin_dir, tmp_path, **internal(tmp_path))

    assert outcome.returncode == 0, outcome.stderr
    assert outcome.logged == ["run:tls internal"]
    published = tmp_path / "internal-ca" / "root.crt"
    assert "BEGIN CERTIFICATE" in published.read_text()
    assert [p.name for p in (tmp_path / "internal-ca").iterdir()] == ["root.crt"]
    assert published.stat().st_mode & 0o777 == 0o644  # a public certificate


def test_the_internal_authority_ignores_the_portal_pair_and_starts_no_watcher(
    bin_dir: Path, tmp_path: Path
) -> None:
    portal = tmp_path / "portal-certs"
    portal.mkdir()
    write_pair(portal, "ab" * 32)

    outcome = run(bin_dir, tmp_path, run_seconds=3, **internal(tmp_path))

    assert outcome.logged == ["run:tls internal"]


def test_the_internal_authority_needs_a_writable_volume(bin_dir: Path, tmp_path: Path) -> None:
    settings = internal(tmp_path)
    settings["TLS_INTERNAL_CA_DIR"] = str(tmp_path / "missing")

    outcome = run(bin_dir, tmp_path, **settings)

    assert outcome.returncode == 1
    assert "is not writable by uid 10001" in outcome.stderr
    assert outcome.logged == []


def test_operator_files_win_over_the_internal_authority(bin_dir: Path, tmp_path: Path) -> None:
    cert, key = tmp_path / "c.pem", tmp_path / "k.pem"
    cert.write_text("c")
    key.write_text("k")

    outcome = run(
        bin_dir, tmp_path, TLS_CERT_FILE=str(cert), TLS_KEY_FILE=str(key), **internal(tmp_path)
    )

    assert outcome.logged == [f"run:tls {cert} {key}"]


IDP_ADDRESS = BUNDLED_IDP_UPSTREAM
"""The bundled identity provider's fixed address and port (ADR 0125 step 2)."""
ACME = {"TLS_DOMAIN": "a.example.nl", "ACME_EMAIL": "ops@example.nl"}
COMPOSE = {**ACME, "WEB_UPSTREAM": WEB_ADDRESS}
"""What the proxy gets from ``docker-compose.yml`` and an ACME ``proxy.env``."""


def test_the_identity_provider_is_routed_only_when_an_upstream_is_named(
    bin_dir: Path, tmp_path: Path
) -> None:
    plain = run(bin_dir, tmp_path, **COMPOSE)
    routed = run(bin_dir, tmp_path, **COMPOSE, IDP_UPSTREAM=IDP_ADDRESS)

    assert plain.idp == ["run:"]
    # The route and its rules are one file (ADR 0126), which reads IDP_UPSTREAM itself.
    assert routed.idp == ["run:import /etc/caddy/idp.caddy"]
    assert "warning" not in routed.stderr  # an address, never a name (ADR 0125 step 2)
    dockerfile = (ENTRYPOINT.parent / "Dockerfile").read_text()
    assert "COPY idp.caddy /etc/caddy/idp.caddy" in dockerfile
    assert "reverse_proxy {$IDP_UPSTREAM}" in (ENTRYPOINT.parent / "idp.caddy").read_text()


def test_everything_else_goes_to_web_at_the_address_compose_names(
    bin_dir: Path, tmp_path: Path
) -> None:
    """ADR 0125 step 2: never the name web, which the host's DNS may answer while it is down."""
    outcome = run(bin_dir, tmp_path, **COMPOSE)

    assert outcome.web == [f"run:{WEB_ADDRESS}"]
    assert "warning" not in outcome.stderr


def test_a_compose_file_without_web_upstream_is_refused(bin_dir: Path, tmp_path: Path) -> None:
    """ADR 0125 step 3: no fallback to the name web, a minor after the release of step 2."""
    outcome = run(bin_dir, tmp_path, **ACME, WEB_UPSTREAM="")

    assert outcome.returncode == 1
    assert "WEB_UPSTREAM is required" in outcome.stderr
    assert "docs/install.md" in outcome.stderr  # where the operator updates the checkout
    assert outcome.logged == []


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("WEB_UPSTREAM", "web:8000"),
        ("IDP_UPSTREAM", "idp:8080"),
        ("IDP_UPSTREAM", "idp.example.nl:8080"),
        ("WEB_UPSTREAM", "localhost:8000"),
    ],
)
def test_a_name_in_an_upstream_is_refused_not_just_named(
    bin_dir: Path, tmp_path: Path, name: str, value: str
) -> None:
    """ADR 0125 step 3: the host's DNS may answer a name while its container is down."""
    outcome = run(bin_dir, tmp_path, **{**COMPOSE, name: value})

    assert outcome.returncode == 1
    assert f"{name}={value} is a name" in outcome.stderr
    assert "ADR 0125" in outcome.stderr
    assert outcome.logged == []


@pytest.mark.parametrize("name", ["IDP_UPSTREAM", "WEB_UPSTREAM"])
def test_an_upstream_with_an_odd_character_is_refused(
    bin_dir: Path, tmp_path: Path, name: str
) -> None:
    outcome = run(bin_dir, tmp_path, **{**COMPOSE, name: f"{IDP_ADDRESS}; respond 200"})

    assert outcome.returncode == 1
    assert f"{name} must be host:port" in outcome.stderr
    assert outcome.logged == []


@pytest.mark.parametrize("name", ["IDP_UPSTREAM", "WEB_UPSTREAM"])
@pytest.mark.parametrize(
    "value",
    ["10.0.0.5", "8000", "10.0.0.5:", ":8000", "10.0.0.9:8000:9000", "10.0.0.5:80.1", "10..0.5:80"]
    + [
        "1.2.3.4.5:8000",
        "1.2.3:8000",
        "1.2.3.4.:80",
        ".1.2.3:80",
        "1.2.3.4.5.6:80",
        "10.0.0.5:http",
        "10.0.0.5:80:90",
    ],
)
def test_an_upstream_that_is_no_address_and_port_is_refused(
    bin_dir: Path, tmp_path: Path, name: str, value: str
) -> None:
    """ADR 0125 step 3: a numeric host and a port, or Caddy fails later on a value that passed."""
    outcome = run(bin_dir, tmp_path, **{**COMPOSE, name: value})

    assert outcome.returncode == 1
    assert f"{name} must be host:port" in outcome.stderr
    assert outcome.logged == []


def test_no_upstream_is_trusted_by_default(bin_dir: Path, tmp_path: Path) -> None:
    """ADR 0129: without PROXY_TRUSTED_NETWORKS the peer is the visitor, as before."""
    outcome = run(bin_dir, tmp_path, **COMPOSE)

    assert outcome.trusted == ["run:"]
    assert "X-Forwarded-For of" not in outcome.stdout


def test_trusted_networks_are_read_right_to_left_and_announced(
    bin_dir: Path, tmp_path: Path
) -> None:
    networks = "10.20.0.0/16, 192.0.2.10\n2001:db8::/48"

    outcome = run(bin_dir, tmp_path, **COMPOSE, PROXY_TRUSTED_NETWORKS=networks)

    directive = "\n".join(outcome.trusted)  # a multi-line directive: one log line per line of it
    assert directive.startswith("run:trusted_proxies static 10.20.0.0/16 192.0.2.10 2001:db8::/48")
    assert "trusted_proxies_strict" in directive
    assert "10.20.0.0/16 192.0.2.10 2001:db8::/48 (right to left" in outcome.stdout


@pytest.mark.parametrize("everything", ["0.0.0.0/0", "::/0", "10.0.0.0/00"])
def test_a_range_that_trusts_every_address_is_refused(
    bin_dir: Path, tmp_path: Path, everything: str
) -> None:
    outcome = run(bin_dir, tmp_path, **COMPOSE, PROXY_TRUSTED_NETWORKS=f"192.0.2.10 {everything}")

    assert outcome.returncode == 1
    assert "matches every address" in outcome.stderr
    assert outcome.logged == []


@pytest.mark.parametrize(
    "odd", ["10.0.0.0/8; respond 200", "edge.example.nl", "10.0.0.0/8/9", "/8", "10.0.0.0/"]
)
def test_anything_but_addresses_and_ranges_is_refused(
    bin_dir: Path, tmp_path: Path, odd: str
) -> None:
    outcome = run(bin_dir, tmp_path, **COMPOSE, PROXY_TRUSTED_NETWORKS=odd)

    assert outcome.returncode == 1
    assert "is not an IP address or CIDR range" in outcome.stderr
    assert outcome.logged == []


def test_more_than_32_trusted_entries_are_refused(bin_dir: Path, tmp_path: Path) -> None:
    networks = " ".join(f"192.0.2.{n}" for n in range(1, 34))

    outcome = run(bin_dir, tmp_path, **COMPOSE, PROXY_TRUSTED_NETWORKS=networks)

    assert outcome.returncode == 1
    assert "at most 32 entries, 33 given" in outcome.stderr


# ADR 0129 step 2a: the portal's document, within the host's floor, and the proxy's report.

EDGE = "10.20.30.0/28 192.0.2.10"
HOST_EDGE = {**COMPOSE, "PROXY_TRUSTED_NETWORKS": "10.20.30.0/28, 192.0.2.10"}


def portal_writes(tmp_path: Path, **values: object) -> str:
    """Write the document as web does and return its serial."""
    portal = tmp_path / "portal-certs"
    portal.mkdir(exist_ok=True)
    text = render_document(values)
    (portal / DOCUMENT_NAME).write_text(text)
    return next(line[7:] for line in text.splitlines() if line.startswith("serial="))


def trusted_line(outcome: Outcome, index: int = 0) -> str:
    """Return the networks of one start or reload, as the Caddyfile's directive names them."""
    starts = [line for line in outcome.trusted if line.startswith(("run:", "reload:"))]
    return starts[index].split(":", 1)[1].removeprefix("trusted_proxies static ")


def test_without_a_document_the_host_decides_and_the_report_says_so(
    bin_dir: Path, tmp_path: Path
) -> None:
    outcome = run(bin_dir, tmp_path, **HOST_EDGE)

    assert outcome.returncode == 0, outcome.stderr
    assert outcome.timeouts == ["run:10s 30s 60s 120s"]
    assert outcome.report["result"] == "none"
    assert outcome.report["host_networks"] == EDGE
    assert outcome.report["trusted_networks"] == EDGE
    assert outcome.report["read_header_timeout_max"] == "10"


def test_the_portal_narrows_the_edge_and_shortens_a_timeout_at_start(
    bin_dir: Path, tmp_path: Path
) -> None:
    serial = portal_writes(
        tmp_path,
        proxy_untrusted_networks="192.0.2.10",
        proxy_read_header_timeout_seconds=5,
    )

    outcome = run(bin_dir, tmp_path, **HOST_EDGE)

    assert outcome.returncode == 0, outcome.stderr
    assert trusted_line(outcome) == "10.20.30.0/28"
    assert outcome.timeouts == ["run:5s 30s 60s 120s"]
    assert outcome.report["result"] == "applied"
    assert outcome.report["seen"] == outcome.report["applied"] == serial
    assert outcome.report["trusted_networks"] == "10.20.30.0/28"


def test_a_portal_value_never_goes_past_the_hosts_longest(bin_dir: Path, tmp_path: Path) -> None:
    portal_writes(tmp_path, proxy_idle_timeout_seconds=120, proxy_write_timeout_seconds=20)

    outcome = run(
        bin_dir, tmp_path, **COMPOSE, PROXY_MAX_IDLE_SECONDS="60", PROXY_MAX_WRITE_SECONDS="30"
    )

    assert outcome.timeouts == ["run:10s 30s 20s 60s"]
    assert outcome.report["idle_timeout"] == "60"
    assert outcome.report["idle_timeout_max"] == "60"


def test_the_portal_never_trusts_what_the_host_does_not_name(bin_dir: Path, tmp_path: Path) -> None:
    """The document can only drop entries: an entry the host does not name changes nothing."""
    portal = tmp_path / "portal-certs"
    portal.mkdir()
    (portal / DOCUMENT_NAME).write_text(
        "version=1\nserial=ab\nuntrusted_networks=198.51.100.0/24\n"
    )

    outcome = run(bin_dir, tmp_path, **HOST_EDGE)

    assert trusted_line(outcome).startswith(EDGE)
    assert "198.51.100.0/24" not in "\n".join(outcome.trusted)


@pytest.mark.parametrize(
    ("lock", "trusted", "timeouts", "named"),
    [
        ("networks", EDGE, "run:5s 30s 60s 120s", "networks"),
        ("timeouts", "10.20.30.0/28", "run:10s 30s 60s 120s", "timeouts"),
        ("all", EDGE, "run:10s 30s 60s 120s", "networks timeouts waf"),
        ("networks, timeouts", EDGE, "run:10s 30s 60s 120s", "networks timeouts"),
    ],
)
def test_a_part_the_host_locks_ignores_the_portal(
    bin_dir: Path, tmp_path: Path, lock: str, trusted: str, timeouts: str, named: str
) -> None:
    portal_writes(
        tmp_path, proxy_untrusted_networks="192.0.2.10", proxy_read_header_timeout_seconds=5
    )

    outcome = run(bin_dir, tmp_path, **HOST_EDGE, PROXY_PORTAL_LOCKED=lock)

    assert trusted_line(outcome).startswith(trusted)
    assert outcome.timeouts == [timeouts]
    assert outcome.report["locked"] == named


@pytest.mark.parametrize(
    ("line", "refused"),
    [
        ("untrusted_networks=192.0.2.10; respond 200", "untrusted_networks"),
        ("untrusted_networks=192.0.2.10\n}\nimport /etc/passwd", "format"),
        ("read_header_timeout=1", "read_header_timeout"),
        ("idle_timeout=10s", "idle_timeout"),
        ("write_timeout=99999", "write_timeout"),
    ],
)
def test_a_document_with_caddyfile_syntax_is_refused_and_the_last_good_stays(
    bin_dir: Path, tmp_path: Path, line: str, refused: str
) -> None:
    portal = tmp_path / "portal-certs"
    portal.mkdir()
    (portal / DOCUMENT_NAME).write_text(f"version=1\nserial=ab\n{line}\n")

    outcome = run(bin_dir, tmp_path, **HOST_EDGE)

    assert outcome.returncode == 0, outcome.stderr
    assert trusted_line(outcome).startswith(EDGE)  # the host's own: nothing else was good yet
    assert outcome.timeouts == ["run:10s 30s 60s 120s"]
    assert outcome.report["result"] == "refused"
    assert outcome.report["reason"] == refused
    assert outcome.report["applied"] == ""
    assert "the last good ones stay" in outcome.stderr


@pytest.mark.parametrize("version", ["version=2", ""])
def test_a_document_of_another_version_is_refused(
    bin_dir: Path, tmp_path: Path, version: str
) -> None:
    portal = tmp_path / "portal-certs"
    portal.mkdir()
    (portal / DOCUMENT_NAME).write_text(f"{version}\nserial=ab\nread_header_timeout=5\n")

    outcome = run(bin_dir, tmp_path, **HOST_EDGE)

    assert outcome.report["result"] == "refused"
    assert outcome.report["reason"] == "version"
    assert outcome.timeouts == ["run:10s 30s 60s 120s"]


def test_a_line_of_a_later_step_is_ignored_with_a_warning(bin_dir: Path, tmp_path: Path) -> None:
    portal = tmp_path / "portal-certs"
    portal.mkdir()
    (portal / DOCUMENT_NAME).write_text(
        "version=1\nserial=ab\npublic_base_url=x\nidle_timeout=60\n"
    )

    outcome = run(bin_dir, tmp_path, **COMPOSE)

    assert outcome.report["result"] == "applied"
    assert outcome.timeouts == ["run:10s 30s 60s 60s"]
    assert "public_base_url is not known to this image" in outcome.stderr


def wait_for(path: Path) -> None:
    """Wait until ``path`` exists: caddy runs first, however slow the start under load."""
    deadline = time.monotonic() + 10
    while not path.exists() and time.monotonic() < deadline:
        time.sleep(0.05)
    time.sleep(0.2)


def test_the_watcher_applies_a_new_document_and_keeps_the_last_good_on_a_refusal(
    bin_dir: Path, tmp_path: Path
) -> None:
    def portal_changes() -> None:
        wait_for(tmp_path / "caddy.log")
        portal_writes(tmp_path, proxy_untrusted_networks="192.0.2.10")
        time.sleep(2.5)
        (tmp_path / "portal-certs" / DOCUMENT_NAME).write_text(
            "version=1\nserial=cd\nuntrusted_networks=10.20.30.0/28; respond 200\n"
        )

    changer = threading.Thread(target=portal_changes)
    changer.start()
    outcome = run(bin_dir, tmp_path, run_seconds=6, **HOST_EDGE)
    changer.join()

    assert outcome.returncode == 0, outcome.stderr
    assert outcome.logged.count("reload:") == 1  # the refused document never reloads
    assert trusted_line(outcome, 1) == "10.20.30.0/28"
    assert "proxy settings from the portal applied: trusted 10.20.30.0/28" in outcome.stdout
    assert outcome.report["result"] == "refused"
    assert outcome.report["seen"] == "cd"
    assert outcome.report["trusted_networks"] == "10.20.30.0/28"  # the last good one runs


def test_a_failed_reload_keeps_the_last_good_and_says_so(bin_dir: Path, tmp_path: Path) -> None:
    def portal_changes() -> None:
        wait_for(tmp_path / "caddy.log")
        portal_writes(tmp_path, proxy_untrusted_networks="192.0.2.10")

    changer = threading.Thread(target=portal_changes)
    changer.start()
    outcome = run(bin_dir, tmp_path, run_seconds=4, CADDY_RELOAD_FAILS="1", **HOST_EDGE)
    changer.join()

    assert outcome.report["result"] == "reload_failed"
    assert outcome.report["applied"] == ""
    assert outcome.report["trusted_networks"] == EDGE
    assert "the last good ones stay" in outcome.stderr


HOST_MAXIMUMS = {
    "read_header_timeout": "proxy_max_read_header_seconds",
    "read_body_timeout": "proxy_max_read_body_seconds",
    "write_timeout": "proxy_max_write_seconds",
    "idle_timeout": "proxy_max_idle_seconds",
}
"""Each document line and the registry entry of the host's longest for it (proxy.env)."""


def minimum_of(key: str) -> int:
    """Return a setting's lower bound from the registry, the one source of the bounds."""
    spec = lookup(key)
    assert spec is not None
    assert spec.minimum is not None
    return int(spec.minimum)


@pytest.mark.parametrize("key", sorted(HOST_MAXIMUMS.values()))
def test_the_hosts_longest_is_bounded_as_the_registry_says(
    bin_dir: Path, tmp_path: Path, key: str
) -> None:
    name, lowest = key.upper(), minimum_of(key)

    below = run(bin_dir, tmp_path, **COMPOSE, **{name: str(lowest - 1)})
    at = run(bin_dir, tmp_path, **COMPOSE, **{name: str(lowest)})

    assert below.returncode == 1
    assert f"{name} must be whole seconds from {lowest} to 3600" in below.stderr
    assert below.logged == []
    assert at.returncode == 0, at.stderr


@pytest.mark.parametrize("value", ["3601", "2m", "60; respond 200", " "])
def test_a_hosts_longest_that_is_no_bounded_number_stops_the_proxy(
    bin_dir: Path, tmp_path: Path, value: str
) -> None:
    outcome = run(bin_dir, tmp_path, **COMPOSE, PROXY_MAX_IDLE_SECONDS=value)

    assert outcome.returncode == 1
    assert "PROXY_MAX_IDLE_SECONDS must be whole seconds" in outcome.stderr


@pytest.mark.parametrize(("setting", "line"), sorted(TIMEOUTS.items(), key=lambda i: i[1]))
def test_a_document_value_below_the_portals_minimum_is_refused(
    bin_dir: Path, tmp_path: Path, setting: str, line: str
) -> None:
    """The proxy's lower bound of each document line is the portal's (settings_registry)."""
    lowest = minimum_of(setting)
    assert lowest == minimum_of(HOST_MAXIMUMS[line])
    portal = tmp_path / "portal-certs"
    portal.mkdir()
    (portal / DOCUMENT_NAME).write_text(f"version=1\nserial=ab\n{line}={lowest - 1}\n")

    refused = run(bin_dir, tmp_path, **COMPOSE)
    (portal / DOCUMENT_NAME).write_text(f"version=1\nserial=ab\n{line}={lowest}\n")
    applied = run(bin_dir, tmp_path, **COMPOSE)

    assert refused.report["reason"] == line
    assert applied.report["result"] == "applied"


def test_an_unknown_lock_stops_the_proxy(bin_dir: Path, tmp_path: Path) -> None:
    outcome = run(bin_dir, tmp_path, **COMPOSE, PROXY_PORTAL_LOCKED="tls")

    assert outcome.returncode == 1
    assert "tls is not networks, timeouts, waf or all" in outcome.stderr


# ADR 0129 step 2b: the PROXY protocol from load balancers at layer 4, the host's alone.


def test_without_proxy_protocol_networks_no_header_is_read(bin_dir: Path, tmp_path: Path) -> None:
    outcome = run(bin_dir, tmp_path, **COMPOSE)

    assert outcome.protocol == "run:\n"
    assert outcome.report["proxy_protocol_networks"] == ""


def test_the_proxy_protocol_is_read_from_the_named_balancers_only(
    bin_dir: Path, tmp_path: Path
) -> None:
    outcome = run(
        bin_dir,
        tmp_path,
        **COMPOSE,
        PROXY_PROTOCOL_NETWORKS="10.20.40.0/28, 192.0.2.20, 2001:db8::7",
    )

    assert outcome.returncode == 0, outcome.stderr
    directive = outcome.protocol.removeprefix("run:")
    assert directive.startswith("listener_wrappers {")
    # Caddy's wrapper reads only ranges: a single address is written as its /32 or /128.
    assert "allow 10.20.40.0/28 192.0.2.20/32 2001:db8::7/128" in directive
    assert "fallback_policy reject" in directive  # a header from anyone else: refused
    assert "timeout 10s" in directive  # the read header timeout, the host's or the portal's
    assert directive.index("proxy_protocol") < directive.index("tls")  # before the handshake
    assert outcome.report["proxy_protocol_networks"] == "10.20.40.0/28 192.0.2.20 2001:db8::7"
    assert "PROXY protocol header of: 10.20.40.0/28 192.0.2.20 2001:db8::7" in outcome.stdout


def test_the_proxy_protocol_waits_as_long_as_the_portal_allows_for_headers(
    bin_dir: Path, tmp_path: Path
) -> None:
    portal_writes(tmp_path, proxy_read_header_timeout_seconds=4)

    outcome = run(bin_dir, tmp_path, **COMPOSE, PROXY_PROTOCOL_NETWORKS="192.0.2.20")

    assert "timeout 4s" in outcome.protocol


@pytest.mark.parametrize(
    ("networks", "refusal"),
    [
        ("0.0.0.0/0", "matches every address"),
        ("lb.example.nl", "is not an IP address or CIDR range"),
        ("192.0.2.20 }\nimport /etc/passwd", "is not an IP address or CIDR range"),
        (" ".join(f"192.0.2.{n}" for n in range(1, 34)), "at most 32 entries, 33 given"),
    ],
)
def test_proxy_protocol_networks_follow_the_trusted_networks_rules(
    bin_dir: Path, tmp_path: Path, networks: str, refusal: str
) -> None:
    outcome = run(bin_dir, tmp_path, **COMPOSE, PROXY_PROTOCOL_NETWORKS=networks)

    assert outcome.returncode == 1
    assert "PROXY_PROTOCOL_NETWORKS: " in outcome.stderr
    assert refusal in outcome.stderr
    assert outcome.logged == []


# ADR 0129 step 3: the proxy's own lines, as JSON, on its volume for OpenPlanner's worker.


def proxy_log(tmp_path: Path) -> list[dict[str, object]]:
    path = tmp_path / "proxy-status" / "proxy.log"
    return [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []


def test_caddy_logs_to_the_volume_when_it_is_writable(bin_dir: Path, tmp_path: Path) -> None:
    outcome = run(bin_dir, tmp_path, **COMPOSE)

    assert outcome.returncode == 0, outcome.stderr
    rendered = (tmp_path / "caddy.log.logdir").read_text().splitlines()
    assert rendered[0] == "run:log openplanner {"
    assert f"output file {tmp_path / 'proxy-status'}/proxy.log {{" in rendered[1]


def test_without_a_writable_volume_caddy_starts_without_the_file_log(
    bin_dir: Path, tmp_path: Path
) -> None:
    outcome = run(bin_dir, tmp_path, **COMPOSE, PROXY_STATUS_DIR=str(tmp_path / "missing"))

    assert outcome.returncode == 0, outcome.stderr
    assert (tmp_path / "caddy.log.logdir").read_text().splitlines()[0] == "run:"


def test_the_entrypoint_writes_its_own_lines_as_json(bin_dir: Path, tmp_path: Path) -> None:
    portal = tmp_path / "portal-certs"
    portal.mkdir()
    (portal / DOCUMENT_NAME).write_text('version=1\nserial=ab\nread_header_timeout=5 "x\\\n')

    outcome = run(bin_dir, tmp_path, **COMPOSE)

    assert outcome.returncode == 0, outcome.stderr
    (line,) = proxy_log(tmp_path)  # one JSON object, quotes and backslashes escaped
    assert line["logger"] == "proxy.refused"
    assert line["level"] == "warn"
    assert str(line["msg"]).startswith("the proxy settings from the portal were refused (")
    assert isinstance(line["ts"], int)


def test_the_entrypoints_log_line_escapes_quotes_backslashes_and_control_characters(
    tmp_path: Path,
) -> None:
    source = ENTRYPOINT.read_text()
    start = source.index("log_line() {")
    function = source[start : source.index("\n}\n", start) + 3]
    script = (
        f'STATUS_DIR="{tmp_path}"\nstatus_writable() {{ true; }}\n{function}'
        'log_line warn proxy.refused "$(printf \'a "quoted" \\\\ back\\tslash\\001\')"\n'
    )

    subprocess.run([SH, "-c", script], check=True, timeout=10)  # noqa: S603 - our own function

    (line,) = [json.loads(text) for text in (tmp_path / "proxy.log").read_text().splitlines()]
    assert line["msg"] == 'a "quoted" \\ backslash'


def test_a_line_that_cannot_be_written_stops_nothing(tmp_path: Path) -> None:
    (tmp_path / "proxy.log").mkdir()  # the append fails
    source = ENTRYPOINT.read_text()
    start = source.index("log_line() {")
    function = source[start : source.index("\n}\n", start) + 3]
    script = f'set -eu\nSTATUS_DIR="{tmp_path}"\nstatus_writable() {{ true; }}\n{function}'
    script += "log_line info entrypoint lost\necho still-running\n"

    done = subprocess.run(  # noqa: S603 - our own function
        [SH, "-c", script], capture_output=True, text=True, timeout=10, check=False
    )

    assert (done.returncode, done.stdout, done.stderr) == (0, "still-running\n", "")


def test_a_start_without_a_document_is_one_line(bin_dir: Path, tmp_path: Path) -> None:
    run(bin_dir, tmp_path, **COMPOSE)

    assert [(line["logger"], line["msg"]) for line in proxy_log(tmp_path)] == [
        ("entrypoint", "the proxy started with the host's settings")
    ]


# ADR 0129 step 4: the WAF's mode, the host's floor raised by the portal, never lowered.

WAF_ON = "import /etc/caddy/waf.caddy On"
WAF_DETECT = "import /etc/caddy/waf.caddy DetectionOnly"


def waf_directive(tmp_path: Path) -> list[str]:
    """Return the WAF directive of every start and reload of the fake caddy."""
    return (tmp_path / "caddy.log.waf").read_text().splitlines()


def test_the_waf_detects_by_default(bin_dir: Path, tmp_path: Path) -> None:
    outcome = run(bin_dir, tmp_path, **COMPOSE)

    assert outcome.returncode == 0, outcome.stderr
    assert waf_directive(tmp_path) == [f"run:{WAF_DETECT}"]
    assert (outcome.report["waf_mode"], outcome.report["waf_mode_floor"]) == ("detect", "detect")


@pytest.mark.parametrize(
    ("floor", "portal", "lock", "directive", "mode"),
    [
        ("off", "", "", "", "off"),
        ("block", "", "", WAF_ON, "block"),
        ("detect", "block", "", WAF_ON, "block"),
        ("off", "detect", "", WAF_DETECT, "detect"),
        ("block", "detect", "", WAF_ON, "block"),
        ("detect", "block", "waf", WAF_DETECT, "detect"),
        ("off", "block", "all", "", "off"),
    ],
)
def test_the_portal_raises_the_hosts_waf_mode_unless_the_host_locks_it(
    bin_dir: Path, tmp_path: Path, floor: str, portal: str, lock: str, directive: str, mode: str
) -> None:
    if portal:
        portal_writes(tmp_path, proxy_waf_mode=portal)

    outcome = run(bin_dir, tmp_path, **COMPOSE, PROXY_MIN_WAF_MODE=floor, PROXY_PORTAL_LOCKED=lock)

    assert outcome.returncode == 0, outcome.stderr
    assert waf_directive(tmp_path) == [f"run:{directive}"]
    assert (outcome.report["waf_mode"], outcome.report["waf_mode_floor"]) == (mode, floor)


@pytest.mark.parametrize("value", ["off", "Block", "block; respond 200", ""])
def test_a_document_that_lowers_or_breaks_the_waf_mode_is_refused(
    bin_dir: Path, tmp_path: Path, value: str
) -> None:
    portal = tmp_path / "portal-certs"
    portal.mkdir()
    (portal / DOCUMENT_NAME).write_text(f"version=1\nserial=ab\nwaf_mode={value}\n")

    outcome = run(bin_dir, tmp_path, **COMPOSE, PROXY_MIN_WAF_MODE="block")

    assert outcome.report["result"] == "refused"
    assert outcome.report["reason"] == "waf_mode"
    assert waf_directive(tmp_path) == [f"run:{WAF_ON}"]


@pytest.mark.parametrize("value", ["on", "DetectionOnly", "block "])
def test_a_waf_mode_the_host_misspells_stops_the_proxy(
    bin_dir: Path, tmp_path: Path, value: str
) -> None:
    outcome = run(bin_dir, tmp_path, **COMPOSE, PROXY_MIN_WAF_MODE=value)

    assert outcome.returncode == 1
    assert "PROXY_MIN_WAF_MODE must be off, detect or block" in outcome.stderr


# ADR 0124 point 11: the webhook rule, the host of its own and the networks the host admits.


def test_webhooks_go_through_the_rule_on_the_portals_name_by_default(
    bin_dir: Path, tmp_path: Path
) -> None:
    outcome = run(bin_dir, tmp_path, **COMPOSE)

    assert outcome.returncode == 0, outcome.stderr
    assert outcome.webhooks["main"] == "import webhook_rules"
    assert outcome.webhooks["site"] == ""
    assert outcome.webhooks["networks"] == "unset"  # any source: the application's own lists
    assert outcome.webhooks["http"] == f"http://{COMPOSE['TLS_DOMAIN']}:8080"
    assert outcome.webhooks["host"] == ""


def test_webhook_networks_become_one_refusal_before_the_application(
    bin_dir: Path, tmp_path: Path
) -> None:
    outcome = run(
        bin_dir,
        tmp_path,
        **COMPOSE,
        WEBHOOK_PROXY_NETWORKS="198.51.100.0/24, 192.0.2.10\n2001:db8::/48",
    )

    assert outcome.returncode == 0, outcome.stderr
    assert outcome.webhooks["networks"] == "198.51.100.0/24 192.0.2.10 2001:db8::/48"
    assert "admitted from: 198.51.100.0/24 192.0.2.10 2001:db8::/48 only" in outcome.stdout


@pytest.mark.parametrize(
    ("networks", "refusal"),
    [
        ("0.0.0.0/0", "matches every address"),
        ("::/0", "matches every address"),
        ("192.0.2.1 10.0.0.0/00", "matches every address"),
        ("hooks.example.nl", "is not an IP address or CIDR range"),
        ("192.0.2.20 }\nimport /etc/passwd", "is not an IP address or CIDR range"),
        (" ".join(f"192.0.2.{n}" for n in range(1, 34)), "at most 32 entries, 33 given"),
        (",", "names no address"),
        ("10.0.0.0/abc", "is not an IP address or CIDR range"),
        ("10.0.0.0/1000", "is not an IP address or CIDR range"),
        ("10.0.0.0/129", "is not an IP address or CIDR range"),
    ],
)
def test_webhook_networks_follow_the_rules_of_every_list_of_the_edge(
    bin_dir: Path, tmp_path: Path, networks: str, refusal: str
) -> None:
    outcome = run(bin_dir, tmp_path, **COMPOSE, WEBHOOK_PROXY_NETWORKS=networks)

    assert outcome.returncode == 1
    assert "WEBHOOK_PROXY_NETWORKS: " in outcome.stderr
    assert refusal in outcome.stderr
    assert outcome.logged == []


def test_a_webhook_host_of_its_own_serves_webhooks_alone_and_the_portal_refuses_them(
    bin_dir: Path, tmp_path: Path
) -> None:
    outcome = run(bin_dir, tmp_path, **COMPOSE, WEBHOOK_BASE_URL="https://Hooks.Example.nl/")

    assert outcome.returncode == 0, outcome.stderr
    assert outcome.webhooks["host"] == "hooks.example.nl"
    assert outcome.webhooks["site"] == "import /etc/caddy/webhooks-site.caddy"
    assert outcome.webhooks["main"] == "error 404"
    assert outcome.webhooks["http"] == (
        f"http://{COMPOSE['TLS_DOMAIN']}:8080, http://hooks.example.nl:8080"
    )
    assert "served on their own name hooks.example.nl" in outcome.stdout


def test_the_webhook_address_on_the_portals_own_name_is_no_host_of_its_own(
    bin_dir: Path, tmp_path: Path
) -> None:
    same = f"https://{COMPOSE['TLS_DOMAIN'].upper()}"

    outcome = run(bin_dir, tmp_path, **COMPOSE, WEBHOOK_BASE_URL=same)

    assert outcome.returncode == 0, outcome.stderr
    assert outcome.webhooks["site"] == ""
    assert outcome.webhooks["host"] == ""
    assert outcome.webhooks["main"] == "import webhook_rules"


@pytest.mark.parametrize(
    "odd",
    [
        "http://hooks.example.nl",
        "hooks.example.nl",
        "https://hooks.example.nl/webhooks",
        "https://hooks.example.nl:8443",
        "https://user@hooks.example.nl",
        "https://hooks",
        "https://hooks.example.nl {\nimport /etc/passwd\n}",
        "https://.example.nl",
        "https://hooks..example.nl",
    ],
)
def test_a_webhook_address_that_is_no_plain_https_host_is_refused(
    bin_dir: Path, tmp_path: Path, odd: str
) -> None:
    outcome = run(bin_dir, tmp_path, **COMPOSE, WEBHOOK_BASE_URL=odd)

    assert outcome.returncode == 1
    assert "WEBHOOK_BASE_URL" in outcome.stderr
    assert outcome.logged == []
