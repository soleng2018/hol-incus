import shutil
import xml.etree.ElementTree as ET

import pytest

from lab import certs, images, incus
from lab.errors import LabError


@pytest.fixture
def lab(settings, write, tmp_path, monkeypatch):
    write(settings)
    settings["pod_template"]["opnsense"]["radius"]["tls_certs"] = None
    monkeypatch.setattr(certs, "STORE", tmp_path / "store")
    monkeypatch.setattr(images, "SECRETS", tmp_path / "secrets")
    monkeypatch.setattr(images, "GOLDEN", shutil.copytree(images.GOLDEN, tmp_path / "golden"))
    monkeypatch.setattr(images, "_distrobuilder_commit", lambda: "abc")
    certs.ensure(settings, tmp_path)
    return settings


def aliases(lab, base):
    return {image.alias.rpartition("-")[0]: image.alias for image in images.wanted(lab, base)}


def change(path, value):
    def edit(lab, base):
        *parents, last = path
        for key in parents:
            lab = lab[key]
        lab[last] = value

    return edit


def write_file(path):
    return lambda lab, base: (base / path).write_text("changed")


def revoke(lab, base):
    lab["pod_template"]["opnsense"]["radius"]["users"][1]["client_cert"] = False


WINDOWS, OPNSENSE, LINUX = "win11-golden", "opnsense-golden", "linux-golden"


@pytest.mark.parametrize(
    ("edit", "changed"),
    [
        (change(("images", "windows", "password"), "new"), {WINDOWS}),
        (change(("images", "windows", "edition"), "Windows 11 Enterprise"), {WINDOWS}),
        (change(("incus", "mgmt_network", "mgmt_vm_ip"), "10.250.0.3"), {WINDOWS}),
        (write_file("isos/Win11_24H2_x64.iso"), {WINDOWS}),
        (write_file("isos/virtio-win.iso"), {WINDOWS}),
        (write_file("windows-assets/tool.exe"), {WINDOWS}),
        (write_file("golden/windows/Provision.ps1"), {WINDOWS}),
        (write_file("store/ca.crt"), {WINDOWS}),
        (revoke, {WINDOWS}),
        (change(("images", "opnsense", "admin_password"), "new"), {OPNSENSE}),
        (change(("images", "opnsense", "release"), "27.1"), {OPNSENSE}),
        (write_file("golden/opnsense/shaper-packet-loss.patch"), {OPNSENSE}),
        (change(("images", "linux", "source_image"), "images:debian/13"), {LINUX}),
        # Applied to the running firewall (spec 0007), so no new image.
        (change(("images", "opnsense", "student_password"), "new"), set()),
        (change(("pod_template", "clients", 0, "cpu"), 8), set()),
        # Written again with another salt, but the same certificate.
        (write_file("windows-assets/client-certs/employee.pfx"), set()),
    ],
)
def test_only_the_affected_image_gets_a_new_name(edit, changed, lab, tmp_path):
    before = aliases(lab, tmp_path)
    assert before == aliases(lab, tmp_path) and set(before) == {WINDOWS, OPNSENSE, LINUX}
    edit(lab, tmp_path)
    after = aliases(lab, tmp_path)
    assert {name for name in before if before[name] != after[name]} == changed


def test_no_windows_client_means_no_windows_image(lab, tmp_path):
    for client in lab["pod_template"]["clients"]:
        client["os"] = "linux"
    assert set(aliases(lab, tmp_path)) == {OPNSENSE, LINUX}


def test_missing(lab, tmp_path, monkeypatch):
    wanted = images.wanted(lab, tmp_path)
    monkeypatch.setattr(incus, "get", lambda path: [{"name": image.alias} for image in wanted])
    # A firewall image is useless without its API key.
    assert [image.alias.rpartition("-")[0] for image in images.missing(wanted)] == [OPNSENSE]
    images._api_key(aliases(lab, tmp_path)[OPNSENSE])
    assert images.missing(wanted) == []


def test_rebuilding_keeps_the_api_key_that_firewalls_use(lab):
    first = images._api_key("opnsense-golden-abc")
    assert images._api_key("opnsense-golden-abc") == first
    assert images.key_file("opnsense-golden-abc").stat().st_mode & 0o077 == 0


def test_one_failed_build_does_not_stop_the_others(monkeypatch, capsys):
    built = []

    def fail(alias):
        raise LabError("no space")

    monkeypatch.setattr(images, "_prepare_project", lambda: None)
    with pytest.raises(LabError) as error:
        images.build([images.Image("bad-1", fail), images.Image("good-1", built.append)])
    assert error.value.problems == ["bad-1: no space"]
    assert built == ["good-1"]


@pytest.mark.parametrize("name", ["Autounattend.xml", "clone-unattend.xml"])
def test_answer_files_stay_valid_xml_with_awkward_passwords(name):
    values = dict.fromkeys(["LANGUAGE", "EDITION", "PRODUCT_KEY", "USERNAME", "LOGON_COUNT"], "x")
    text = images.fill((images.GOLDEN / "windows" / name).read_text(), {**values, "PASSWORD": 'a<b>&"@USERNAME@'})
    found = [node.text for node in ET.fromstring(text).iter() if node.tag.endswith("Value")]  # noqa: S314
    if name == "clone-unattend.xml":
        assert found == ['a<b>&"@USERNAME@'] * 2
