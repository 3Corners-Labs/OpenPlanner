"""The certificate and the seal key of the test store (scripts/secret_store_tls.py)."""

import stat
from pathlib import Path

from cryptography import x509
from cryptography.hazmat.primitives import serialization

from scripts.secret_store_tls import NAMES, SEAL_KEY_BYTES, STORE_ADDRESS, main, make_certificates


def test_the_server_certificate_is_signed_by_the_authority_and_names_the_store() -> None:
    authority, server, key = make_certificates()
    ca_cert, leaf = (
        x509.load_pem_x509_certificate(authority),
        x509.load_pem_x509_certificate(server),
    )
    names = leaf.extensions.get_extension_for_class(x509.SubjectAlternativeName).value

    leaf.verify_directly_issued_by(ca_cert)
    assert set(names.get_values_for_type(x509.DNSName)) == set(NAMES)
    assert "secret-store" in NAMES  # a client on the compose network may use the service name
    assert {str(a) for a in names.get_values_for_type(x509.IPAddress)} == {
        STORE_ADDRESS,
        "127.0.0.1",
    }
    assert serialization.load_pem_private_key(key, password=None).public_key().public_numbers() == (
        leaf.public_key().public_numbers()  # type: ignore[attr-defined]
    )
    assert ca_cert.extensions.get_extension_for_class(x509.BasicConstraints).value.ca is True
    assert leaf.extensions.get_extension_for_class(x509.BasicConstraints).value.ca is False


def test_the_files_go_where_each_reader_looks_and_a_second_run_changes_nothing(
    tmp_path: Path,
) -> None:
    store, files = tmp_path / "store", tmp_path / "files"

    assert main(["x", str(store), str(files)]) == 0
    first = {p: p.read_bytes() for p in (*store.iterdir(), *files.iterdir())}
    assert main(["x", str(store), str(files)]) == 0

    assert sorted(p.name for p in store.iterdir()) == ["seal.key", "server-key.pem", "server.pem"]
    assert [p.name for p in files.iterdir()] == [
        "secret-store-ca.pem"
    ]  # the authority's public half
    assert len((store / "seal.key").read_bytes()) == SEAL_KEY_BYTES
    assert first == {p: p.read_bytes() for p in first}
    for path in first:
        assert stat.S_IMODE(path.stat().st_mode) == 0o644


def test_an_interrupted_run_is_completed_by_the_next_one(tmp_path: Path) -> None:
    store, files = tmp_path / "store", tmp_path / "files"
    assert main(["x", str(store), str(files)]) == 0
    seal = (store / "seal.key").read_bytes()
    # A run that stopped after the store's files but before the application's CA file.
    (files / "secret-store-ca.pem").unlink()

    assert main(["x", str(store), str(files)]) == 0

    ca_cert = x509.load_pem_x509_certificate((files / "secret-store-ca.pem").read_bytes())
    leaf = x509.load_pem_x509_certificate((store / "server.pem").read_bytes())
    leaf.verify_directly_issued_by(ca_cert)  # the pair on disk belongs together again
    assert (store / "seal.key").read_bytes() == seal  # a whole seal key is never replaced
    assert not list(store.glob("*.new"))
    assert not list(files.glob("*.new"))


def test_a_truncated_seal_key_is_made_again_and_no_certificate_without_the_last_file(
    tmp_path: Path,
) -> None:
    store, files = tmp_path / "store", tmp_path / "files"
    assert main(["x", str(store), str(files)]) == 0
    (store / "seal.key").write_bytes(b"short")  # a write that was cut off
    (store / "server.pem").unlink()  # the marker of a finished run is gone

    assert main(["x", str(store), str(files)]) == 0

    assert len((store / "seal.key").read_bytes()) == SEAL_KEY_BYTES
    assert (store / "server.pem").is_file()


def test_a_wrong_call_is_refused(tmp_path: Path) -> None:
    assert main(["x"]) == 2
