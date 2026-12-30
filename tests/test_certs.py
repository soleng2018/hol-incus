import subprocess

import pytest
from conftest import supplied_certificates

from lab import certs
from lab.errors import LabError


@pytest.fixture
def lab(settings, tmp_path, monkeypatch):
    monkeypatch.setattr(certs, "STORE", tmp_path / "store")
    settings["pod_template"]["opnsense"]["radius"]["tls_certs"] = None
    settings["images"]["windows"]["files_dir"] = "assets"
    return settings


def openssl(*args):
    return subprocess.run(["openssl", *args], capture_output=True, text=True, check=True).stdout  # noqa: S607


def test_makes_certificates_that_radius_and_windows_accept(lab, tmp_path):
    certs.ensure(lab, tmp_path)
    store, assets = certs.STORE, tmp_path / "assets"
    ca = str(store / "ca.crt")
    openssl(
        "verify",
        "-CAfile",
        ca,
        "-purpose",
        "sslserver",
        "-verify_hostname",
        "radius.selab.net",
        str(store / "server.crt"),
    )
    for name in ("employee", "contractor"):
        openssl("verify", "-CAfile", ca, "-purpose", "sslclient", str(store / f"clients/{name}.crt"))
        shown = openssl("x509", "-in", str(store / f"clients/{name}.crt"), "-noout", "-subject")
        assert shown.replace(" ", "") == f"subject=CN={name}\n"  # Spaces differ between versions
    assert {path.name for path in (assets / "client-certs").iterdir()} == {"employee.pfx", "contractor.pfx"}
    # Only the CA's public half goes to Windows.
    assert [path.read_bytes() for path in (assets / "certs").iterdir()] == [(store / "ca.crt").read_bytes()]
    assert b"PRIVATE" not in (store / "ca.crt").read_bytes()
    assert all(path.stat().st_mode & 0o077 == 0 for path in store.rglob("*.key"))


def test_running_again_changes_nothing(lab, tmp_path):
    def contents():
        return {path: path.read_bytes() for path in tmp_path.rglob("*") if path.is_file()}

    certs.ensure(lab, tmp_path)
    before = contents()
    certs.ensure(lab, tmp_path)
    assert contents() == before


def test_new_password_rewraps_but_keeps_the_certificate(lab, tmp_path):
    certs.ensure(lab, tmp_path)
    before = (certs.STORE / "clients/employee.crt").read_bytes()
    lab["images"]["windows"]["password"] = "another-password"  # noqa: S105
    certs.ensure(lab, tmp_path)
    assert certs._opens(tmp_path / "assets/client-certs/employee.pfx", "another-password")
    assert (certs.STORE / "clients/employee.crt").read_bytes() == before


def test_removed_user_loses_the_pfx_but_other_files_stay(lab, tmp_path):
    certs.ensure(lab, tmp_path)
    own = tmp_path / "assets/client-certs/own.pfx"
    own.touch()
    users = lab["pod_template"]["opnsense"]["radius"]["users"]
    next(user for user in users if user["username"] == "contractor")["client_cert"] = False
    certs.ensure(lab, tmp_path)
    assert {path.name for path in own.parent.iterdir()} == {"employee.pfx", "own.pfx"}


def test_never_makes_a_second_ca_beside_old_certificates(lab, tmp_path):
    certs.ensure(lab, tmp_path)
    (certs.STORE / "ca.crt").unlink()
    with pytest.raises(LabError, match="ca.crt is gone"):
        certs.ensure(lab, tmp_path)


def test_common_name_is_exactly_the_username(lab, tmp_path):
    lab["pod_template"]["opnsense"]["radius"]["users"][1]["username"] = "zoë+x\\y"
    certs.ensure(lab, tmp_path)
    shown = openssl(
        "x509", "-in", str(certs.STORE / "clients/zoë+x\\y.crt"), "-noout", "-subject", "-nameopt", "utf8,sep_multiline"
    )
    assert "CN=zoë+x\\y" in shown


def test_supplied_certificates_need_working_pfx_files(lab, tmp_path):
    certs.ensure(lab, tmp_path)
    own = supply(lab, tmp_path)
    assert certs.problems(lab, tmp_path) == []
    (tmp_path / "assets/client-certs/employee.pfx").unlink()
    (tmp_path / "assets/client-certs/contractor.pfx").write_text("broken")
    missing, broken = certs.problems(lab, tmp_path)
    assert "certificate for employee" in missing and "cannot be opened" in broken
    certs.ensure(lab, tmp_path)
    assert (tmp_path / "assets/certs" / certs.CA_NAME).read_text() == own["ca.pem"]


def supply(lab, folder):
    given = {"ca_cert": "ca.pem", "server_cert": "server.crt", "server_key": "server.key"}
    lab["pod_template"]["opnsense"]["radius"]["tls_certs"] = given
    for user in lab["pod_template"]["opnsense"]["radius"]["users"]:
        pfx = folder / f"assets/client-certs/{user['username']}.pfx"
        user["client_cert"] = pfx.is_file()
    own = supplied_certificates()
    for name, content in own.items():
        (folder / name).write_text(content)
    return own


@pytest.mark.parametrize(
    ("broken", "message"),
    [
        (lambda own: {"ca.pem": own["ca.pem"] * 2}, "must hold exactly one certificate"),
        (lambda own: {"ca.pem": "not a certificate"}, "must hold exactly one certificate"),
        (lambda own: {"ca.pem": own["server.crt"]}, "is not a valid root CA"),
        (lambda own: {"server.crt": (certs.STORE / "server.crt").read_text()}, "was not signed directly by"),
    ],
)
def test_supplied_ca_that_windows_could_not_use_is_refused(lab, tmp_path, broken, message):
    """covers: 0005 AC-9"""
    certs.ensure(lab, tmp_path)
    own = supply(lab, tmp_path)
    assert certs.problems(lab, tmp_path) == []
    for name, content in broken(own).items():
        (tmp_path / name).write_text(content)
    (problem,) = certs.problems(lab, tmp_path)
    assert message in problem


def test_fingerprint_is_the_one_windows_shows(lab, tmp_path):
    """covers: 0005 AC-9"""
    certs.ensure(lab, tmp_path)
    ca = certs.STORE / "ca.crt"
    shown = openssl("x509", "-in", str(ca), "-noout", "-fingerprint", "-sha1")
    assert certs.fingerprint(ca) == shown.strip().partition("=")[2].replace(":", "")


def test_fingerprint_of_something_else_is_refused(tmp_path):
    (tmp_path / "ca.pem").write_text("not a certificate")
    with pytest.raises(LabError, match="not a certificate in PEM form"):
        certs.fingerprint(tmp_path / "ca.pem")
