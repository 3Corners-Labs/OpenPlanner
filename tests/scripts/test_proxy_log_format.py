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
_OPENER = re.compile(r'(?:^|")\s*log\b(?:[ \t]+[^\s{]+)?[ \t]*(\{)?', re.MULTILINE)


def _log_blocks(text: str) -> list[str]:
    """Return the body of every ``log`` directive, its nested blocks included.

    Raises:
        AssertionError: For a ``log`` directive without a block, which Caddy writes to stderr
            in its default format.
    """
    blocks = []
    for opener in _OPENER.finditer(text):
        assert opener.group(1), f"a log directive without a block: {opener.group(0).strip()}"
        depth, end = 1, opener.end()
        while depth:
            depth += {"{": 1, "}": -1}.get(text[end], 0)
            end += 1
        blocks.append(text[opener.end() : end - 1])
    return blocks


@pytest.mark.parametrize("name", FILES)
def test_every_log_block_names_the_waf_encoder(name: str) -> None:
    for block in _log_blocks((PROXY / name).read_text()):
        assert re.findall(r"^\s*format\s+(\S+)", block, re.MULTILINE) == ["waf_finding"], block


def test_the_proxy_has_a_log_on_stderr_and_one_on_its_volume() -> None:
    blocks = _log_blocks((PROXY / "Caddyfile").read_text())
    blocks += _log_blocks((PROXY / "entrypoint.sh").read_text())

    assert len(blocks) == 2
    assert re.search(r"^\s*output stderr$", blocks[0], re.MULTILINE)
    assert re.search(r"^\s*output file \S+/proxy\.log \{", blocks[1], re.MULTILINE)


def test_a_block_with_another_format_or_none_is_found() -> None:
    text = 'log default {\n\toutput stderr\n}\nX="log openplanner {\n\toutput file a {\n\t}\n}"\n'

    assert [re.findall(r"format", block) for block in _log_blocks(text)] == [[], []]
    with pytest.raises(AssertionError):
        _log_blocks("site {\n\tlog\n}\n")
