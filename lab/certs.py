"""Certificates for 802.1X: one lab CA, the RADIUS server's certificate and one per EAP-TLS user (spec 0005).

Made once and kept, because new ones would mean a new Windows image.
"""

import hashlib
import os
import re
import ssl
import subprocess
import tempfile
from pathlib import Path
from typing import Any

from lab.errors import LabError

STORE = Path("/etc/labctl/secrets/radius")
CA_NAME = "lab-radius-ca.crt"  # in <files_dir>/certs


def client_users(config: dict[str, Any]) -> list[str]:
    users = config["pod_template"]["opnsense"]["radius"]["users"]
    return [user["username"] for user in users if user.get("client_cert")]


def supplied(config: dict[str, Any]) -> bool:
    """True if the user brought their own server certificate. config.py checks that it is all three files."""
    return any((config["pod_template"]["opnsense"]["radius"].get("tls_certs") or {}).values())


def problems(config: dict[str, Any], base: Path) -> list[str]:
    """What stops the certificates from being made or used."""
    found = [f"radius.users: {name} cannot be used as a file name" for name in client_users(config) if "/" in name]
    if not found and supplied(config):
        found += _chain_problems(*server_files(config, base)[:2])
        for name in client_users(config):
            path = _pfx(config, base, name)
            if not path.is_file():
                found.append(f"{path}: missing. You supply tls_certs, so also supply a client certificate for {name}")
            elif not _opens(path, config["images"]["windows"]["password"]):
                found.append(f"{path}: cannot be opened with images.windows.password")
    return found


def _chain_problems(ca: Path, server: Path) -> list[str]:
    """Windows trusts exactly this CA. With anything but the root that signed the server, every sign in would fail."""
    if ca.read_text(errors="replace").count("-----BEGIN CERTIFICATE-----") != 1:
        return [f"{ca}: must hold exactly one certificate in PEM form, the root CA"]
    # Without the system's own CAs, which would vouch for an intermediate.
    check = ["verify", "-no-CApath", "-no-CAstore", "-CAfile", str(ca)]
    for path, problem in (
        (ca, "is not a valid root CA. An intermediate CA does not work here"),
        (server, f"is not valid, or was not signed directly by {ca}"),
    ):
        try:
            _openssl(*check, str(path))
        except LabError:
            return [f"{path}: {problem}"]
    return []


def files(config: dict[str, Any], base: Path) -> list[Path]:
    """The public certificates that go into the Windows image. Some may not exist yet."""
    if supplied(config):
        return [base / config["pod_template"]["opnsense"]["radius"]["tls_certs"]["ca_cert"]]
    return [STORE / "ca.crt", *(STORE / "clients" / f"{name}.crt" for name in client_users(config))]


def server_files(config: dict[str, Any], base: Path) -> tuple[Path, Path, Path]:
    """CA certificate, server certificate and server key, for the firewall. Never the CA's key."""
    if supplied(config):
        given = config["pod_template"]["opnsense"]["radius"]["tls_certs"]
        return base / given["ca_cert"], base / given["server_cert"], base / given["server_key"]
    return STORE / "ca.crt", STORE / "server.crt", STORE / "server.key"


def ensure(config: dict[str, Any], base: Path) -> None:
    """Makes what is missing, and puts what Windows needs into files_dir."""
    ca = files(config, base)[0]
    if not supplied(config):
        _generate(config, base)
    target = base / config["images"]["windows"]["files_dir"] / "certs" / CA_NAME
    if not target.is_file() or target.read_bytes() != ca.read_bytes():
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(ca.read_bytes())


def fingerprint(path: Path) -> str:
    """How Windows names a certificate: SHA-1 of its binary form. Only a name here, so SHA-1 is good enough."""
    found = re.search("-----BEGIN CERTIFICATE-----.+?-----END CERTIFICATE-----", path.read_text(), re.DOTALL)
    if not found:
        raise LabError(f"{path}: is not a certificate in PEM form")
    return hashlib.sha1(ssl.PEM_cert_to_DER_cert(found[0]), usedforsecurity=False).hexdigest().upper()


def _generate(config: dict[str, Any], base: Path) -> None:
    clients = STORE / "clients"
    clients.mkdir(mode=0o700, parents=True, exist_ok=True)
    if not (STORE / "ca.crt").is_file():
        if any(clients.iterdir()) or (STORE / "server.crt").is_file():
            raise LabError(
                f"{STORE}: ca.crt is gone but certificates made with it remain. Restore it, or empty the folder"
            )
        _certificate(
            STORE / "ca",
            "Nile lab RADIUS CA",
            ["basicConstraints=critical,CA:TRUE", "keyUsage=critical,keyCertSign,cRLSign"],
        )
    domain = config["pod_template"]["opnsense"]["dhcp"]["domain"]
    if not (STORE / "server.crt").is_file():
        name = f"radius.{domain}"
        _certificate(STORE / "server", name, _leaf("serverAuth", f"subjectAltName=DNS:{name}"), signed=True)

    password, wanted = config["images"]["windows"]["password"], client_users(config)
    for name in wanted:
        if not (clients / f"{name}.crt").is_file():
            # The common name is exactly the username: RADIUS looks up the segment by it.
            _certificate(clients / name, name, _leaf("clientAuth"), signed=True)
        pfx = _pfx(config, base, name)
        if not (pfx.is_file() and _opens(pfx, password)):
            pfx.parent.mkdir(parents=True, exist_ok=True)
            pair = ["-inkey", f"{clients / name}.key", "-in", f"{clients / name}.crt"]
            _openssl(
                "pkcs12", "-export", *pair, "-name", name, "-out", str(pfx), "-passout", "env:PFX", password=password
            )
    # Users that no longer get one. Only files made here, never the user's own.
    for made in clients.glob("*.crt"):
        if made.stem not in wanted:
            _pfx(config, base, made.stem).unlink(missing_ok=True)


def _pfx(config: dict[str, Any], base: Path, name: str) -> Path:
    return base / config["images"]["windows"]["files_dir"] / "client-certs" / f"{name}.pfx"


def _leaf(usage: str, *more: str) -> list[str]:
    return ["basicConstraints=critical,CA:FALSE", "keyUsage=critical,digitalSignature,keyEncipherment",
            f"extendedKeyUsage={usage}", *more]  # fmt: skip


def _certificate(path: Path, name: str, extensions: list[str], signed: bool = False) -> None:
    """Writes path.key and path.crt. The .crt comes last and whole, so its presence means that both are good."""
    subject = "/CN=" + "".join(f"\\{letter}" if letter in "/+\\" else letter for letter in name)
    issuer = ["-CA", str(STORE / "ca.crt"), "-CAkey", str(STORE / "ca.key")] if signed else []
    added = [word for extension in extensions for word in ("-addext", extension)]
    with tempfile.TemporaryDirectory(dir=STORE) as folder:
        # Its own settings, because the system's openssl.cnf adds extensions of its own.
        settings, new = Path(folder) / "openssl.cnf", Path(folder) / "new.crt"
        settings.write_text("[req]\ndistinguished_name = dn\n[dn]\n")
        _openssl(
            "req", "-x509", "-config", str(settings), "-utf8", "-newkey", "rsa:2048", "-noenc", "-days", "3650",
            "-subj", subject, *issuer, *added, "-keyout", f"{path}.key", "-out", str(new),
        )  # fmt: skip
        new.rename(f"{path}.crt")


def _opens(pfx: Path, password: str) -> bool:
    try:
        _openssl("pkcs12", "-in", str(pfx), "-noout", "-passin", "env:PFX", password=password)
    except LabError:
        return False
    return True


def _openssl(*args: str, password: str = "") -> None:
    # Fixed program, no shell. The password goes through the environment, never the command line.
    result = subprocess.run(  # noqa: S603
        ["openssl", *args],  # noqa: S607
        env={**os.environ, "PFX": password},
        capture_output=True,
        text=True,
        umask=0o077,
    )
    if result.returncode:
        raise LabError(f"openssl {args[0]} failed: {result.stderr.strip()}")
