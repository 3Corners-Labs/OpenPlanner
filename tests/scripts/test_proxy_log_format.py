"""Every log of the bundled proxy writes through the WAF's log encoder (ADR 0129 step 4).

A WAF line carries the request's URI and the data a rule matched until the encoder
``waf_finding`` (``deploy/proxy/waflog``) reduces it. A log block with another format would
write those to stderr or ``proxy.log`` unseen, so every block names the encoder.
"""

import re
from pathlib import Path

import pytest

PROXY = Path(__file__).parents[2] / "deploy/proxy"
FILES = ["Caddyfile", "entrypoint.sh", "idp.caddy", "waf.caddy"]


@pytest.mark.parametrize("name", FILES)
def test_every_log_block_names_the_waf_encoder(name: str) -> None:
    text = (PROXY / name).read_text()
    outputs = re.findall(r"^\s*output\s", text, re.MULTILINE)
    formats = re.findall(r"^\s*format\s+(\S+)", text, re.MULTILINE)

    assert formats == ["waf_finding"] * len(outputs)


def test_the_proxy_has_a_log_on_stderr_and_one_on_its_volume() -> None:
    caddyfile = (PROXY / "Caddyfile").read_text()
    entrypoint = (PROXY / "entrypoint.sh").read_text()

    assert re.search(r"log default \{\s*output stderr\s*format waf_finding", caddyfile)
    assert re.search(r"output file \S+proxy\.log", entrypoint)
