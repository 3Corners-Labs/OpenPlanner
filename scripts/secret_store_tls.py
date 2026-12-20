"""Makes the certificate and the seal key of the test store (ADR 0134 step 2b).

Runs once, as the compose service ``secret-store-tls``, inside the application image (which has
``cryptography``; the OpenBao image has no ``openssl``). The test store serves HTTPS only
(ADR 0134 point 4), so it needs a certificate that the application can verify:

* a throw-away certificate authority, whose key is not kept, signs one server certificate for the
  store's fixed address on the host's network, its service names and the host's loopback;
* the authority's public certificate goes to the directory the application reads its connection
  files from (``SECRET_STORE_FILES_DIR``), because a CA file of a connection is named inside it;
* the server certificate, its key and the 32-byte key of the store's static seal go to a volume
  that only the store mounts.

A finished run is kept as it is, so a second run changes nothing; remove the volumes to start over.
Every file is written whole under a temporary name and then renamed, and ``server.pem`` goes last:
a run that stops halfway leaves no ``server.pem``, so the next run makes the certificates again
(the store cannot have started without it). The seal key is the exception: one of the right
length is never replaced, because a store that already opened under it could not open again.
Test material only: the two keys are world-readable (mode 0644) on purpose, inside a volume that
only the store mounts, because this script and the store run as different users.
"""

import datetime
import ipaddress
import secrets
import sys
from pathlib import Path

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID

STORE_ADDRESS = "172.31.240.34"
"""The store's fixed address on the network ``secret-store`` of ``docker-compose.yml``."""
NAMES = ("secret-store", "localhost")
"""DNS names the certificate also holds: the compose service name, and the host's loopback."""
VALID_DAYS = 365
SEAL_KEY_BYTES = 32
"""The static seal's key: 32 bytes for AES-256-GCM-96, read as raw bytes from the file."""


def _name(common_name: str) -> x509.Name:
    """Return a distinguished name that holds only a common name."""
    return x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, common_name)])


def _private_pem(key: ec.EllipticCurvePrivateKey) -> bytes:
    """Return a private key as unencrypted PKCS#8 PEM."""
    return key.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption(),
    )


def make_certificates() -> tuple[bytes, bytes, bytes]:
    """Make the authority's certificate and the store's certificate and key.

    Returns:
        The authority's certificate, the server certificate and the server key, all PEM.
    """
    now = datetime.datetime.now(datetime.UTC)
    authority_key = ec.generate_private_key(ec.SECP256R1())
    authority = (
        x509.CertificateBuilder()
        .subject_name(_name("OpenPlanner test store CA"))
        .issuer_name(_name("OpenPlanner test store CA"))
        .public_key(authority_key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - datetime.timedelta(minutes=5))
        .not_valid_after(now + datetime.timedelta(days=VALID_DAYS))
        .add_extension(x509.BasicConstraints(ca=True, path_length=0), critical=True)
        .add_extension(
            x509.KeyUsage(
                digital_signature=False,
                content_commitment=False,
                key_encipherment=False,
                data_encipherment=False,
                key_agreement=False,
                key_cert_sign=True,
                crl_sign=True,
                encipher_only=False,
                decipher_only=False,
            ),
            critical=True,
        )
        .sign(authority_key, hashes.SHA256())
    )
    server_key = ec.generate_private_key(ec.SECP256R1())
    names: list[x509.GeneralName] = [x509.DNSName(name) for name in NAMES]
    names += [
        x509.IPAddress(ipaddress.ip_address(STORE_ADDRESS)),
        x509.IPAddress(ipaddress.ip_address("127.0.0.1")),
    ]
    server = (
        x509.CertificateBuilder()
        .subject_name(_name("secret-store"))
        .issuer_name(authority.subject)
        .public_key(server_key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - datetime.timedelta(minutes=5))
        .not_valid_after(now + datetime.timedelta(days=VALID_DAYS))
        .add_extension(x509.SubjectAlternativeName(names), critical=False)
        .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
        .add_extension(x509.ExtendedKeyUsage([x509.oid.ExtendedKeyUsageOID.SERVER_AUTH]), False)
        .sign(authority_key, hashes.SHA256())
    )
    return (
        authority.public_bytes(serialization.Encoding.PEM),
        server.public_bytes(serialization.Encoding.PEM),
        _private_pem(server_key),
    )


def _write_atomic(path: Path, content: bytes) -> None:
    """Write a world-readable file whole: under a temporary name, then renamed into place."""
    temporary = path.with_name(path.name + ".new")
    temporary.write_bytes(content)
    temporary.chmod(0o644)
    temporary.replace(path)


def _seal_key_is_whole(path: Path) -> bool:
    """Tell whether the seal key file exists with exactly the length the store reads."""
    return path.is_file() and path.stat().st_size == SEAL_KEY_BYTES


def main(argv: list[str]) -> int:
    """Write the files of the store and of the application's connection into their volumes.

    Args:
        argv: ``[program, store_directory, files_directory]``.

    Returns:
        The exit status: 0, or 2 for a wrong call.
    """
    if len(argv) != 3:
        sys.stderr.write("usage: secret_store_tls.py STORE_DIR FILES_DIR\n")
        return 2
    store_directory, files_directory = Path(argv[1]), Path(argv[2])
    store_directory.mkdir(parents=True, exist_ok=True)
    files_directory.mkdir(parents=True, exist_ok=True)
    store_directory.chmod(0o755)
    files_directory.chmod(0o755)
    seal_key = store_directory / "seal.key"
    ca_file = files_directory / "secret-store-ca.pem"
    server_file = store_directory / "server.pem"
    if server_file.is_file() and ca_file.is_file() and _seal_key_is_whole(seal_key):
        return 0
    authority, server, server_key = make_certificates()
    if not _seal_key_is_whole(seal_key):
        _write_atomic(seal_key, secrets.token_bytes(SEAL_KEY_BYTES))
    _write_atomic(store_directory / "server-key.pem", server_key)
    _write_atomic(ca_file, authority)
    _write_atomic(server_file, server)  # last: its presence says the run finished
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
