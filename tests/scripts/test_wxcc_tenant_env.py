"""The file of secrets beside a tenant description: what is taken from it, and what is refused."""

from pathlib import Path

import pytest

from scripts.wxcc_tenant_env import Unusable, beside, read

NAMES = ("WXCC_TENANT_TOKEN", "WXCC_TENANT_WEBHOOK_URL")


def secrets(tmp_path: Path, text: str, mode: int = 0o600) -> Path:
    path = tmp_path / "lab.env"
    path.write_text(text)
    path.chmod(mode)
    return path


def test_the_file_stands_beside_its_description() -> None:
    assert beside(Path("tenants/lab.json")) == Path("tenants/lab.env")


def test_values_are_read_and_an_empty_name_is_left_out(tmp_path: Path) -> None:
    path = secrets(
        tmp_path,
        "# of the lab\n\nexport WXCC_TENANT_TOKEN = 'abc=def'\nWXCC_TENANT_WEBHOOK_URL=\n",
    )
    assert read(path, NAMES) == {"WXCC_TENANT_TOKEN": "abc=def"}


@pytest.mark.parametrize("line", ["a-token-pasted-on-its-own", "TOKEN=a-token-under-a-wrong-name"])
def test_a_wrong_line_is_named_by_its_number_only(tmp_path: Path, line: str) -> None:
    path = secrets(tmp_path, f"WXCC_TENANT_WEBHOOK_URL=\n{line}\n")
    with pytest.raises(Unusable) as refusal:
        read(path, NAMES)
    assert "line 2" in str(refusal.value)
    assert "a-token" not in str(refusal.value)


def test_a_file_others_can_read_is_refused(tmp_path: Path) -> None:
    path = secrets(tmp_path, "WXCC_TENANT_TOKEN=abc\n", mode=0o644)
    with pytest.raises(Unusable, match="chmod 600"):
        read(path, NAMES)


def test_a_file_in_a_repository_is_refused(tmp_path: Path) -> None:
    (tmp_path / ".git").mkdir()
    (tmp_path / "tenants").mkdir()
    path = secrets(tmp_path / "tenants", "WXCC_TENANT_TOKEN=abc\n")
    with pytest.raises(Unusable, match="outside any repository"):
        read(path, NAMES)


def test_a_file_that_is_not_there_or_not_text_is_said_plainly(tmp_path: Path) -> None:
    with pytest.raises(Unusable, match="cannot be read"):
        read(tmp_path / "nowhere.env", NAMES)
    path = tmp_path / "lab.env"
    path.write_bytes(b"\xff\xfe\x00")
    path.chmod(0o600)
    with pytest.raises(Unusable, match="not a text file"):
        read(path, NAMES)
