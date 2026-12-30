"""The build steps, with the server and the outside programs replaced."""

import json
import shutil
from types import SimpleNamespace

import pytest

from lab import certs, images, incus
from lab.errors import LabError


@pytest.fixture
def builder(monkeypatch, tmp_path):
    """Remembers every command. `found` lists the names that the server reports."""
    fake = SimpleNamespace(commands=[], inside=[], found=[], status="Stopped", cached=[], pushed={}, fail=None)

    def get(path):
        if path.startswith("/1.0/instances/"):
            return {"status": fake.status}
        if path.startswith("/1.0/images/aliases/"):
            return {"target": "fingerprint"}
        if path.startswith("/1.0/images/fingerprint"):
            return {"cached": fake.cached.pop(0)}
        return [{"name": name} for name in fake.found]

    def run(*args, **_):
        fake.commands.append(args)
        if args[:2] == ("file", "push"):
            fake.pushed[args[3].rpartition("/")[2]] = open(args[2]).read()
        if fake.fail and fake.fail in args:
            raise LabError("it broke")
        return ""

    monkeypatch.setattr(incus, "get", get)
    monkeypatch.setattr(incus, "run", run)
    monkeypatch.setattr(incus, "execute", lambda _, *command, **__: fake.inside.append(command) or "")
    monkeypatch.setattr(images, "SECRETS", tmp_path / "secrets")
    monkeypatch.setattr(images, "CACHE", tmp_path / "cache")
    return fake


def names(commands, *start):
    return [command for command in commands if command[: len(start)] == start]


# Temporary VMs


def test_temporary_vm_is_removed_before_and_after_even_on_failure(builder):
    builder.found = ["build-x", "somebody-elses-vm"]
    with pytest.raises(LabError), images._temporary_vm("build-x"):
        raise LabError("it broke")
    assert builder.commands == [("delete", "-f", "lab:build-x")] * 2


def test_volume_is_released_by_its_vm_before_it_is_deleted(builder):
    builder.found = ["build-x"]
    with images._temporary_volume("local", "build-x"):
        builder.commands.clear()
    assert [command[0] for command in builder.commands] == ["delete", "storage"]


def test_project_is_made_once(builder):
    images._prepare_project()
    builder.found = ["labbuild"]
    images._prepare_project()
    assert len(names(builder.commands, "project", "create")) == 1


def test_wait_gives_up(monkeypatch):
    clock = iter(range(0, 1000, 50))
    monkeypatch.setattr(images.time, "monotonic", lambda: next(clock))
    monkeypatch.setattr(images.time, "sleep", lambda _: None)
    with pytest.raises(LabError, match="waited 2 minutes for Windows"):
        images._wait("Windows", lambda: False, 120)


# Linux


def test_linux_image_is_copied_again_if_it_was_only_cached(builder):
    builder.cached = [True]
    images._build_linux({"source_image": "images:ubuntu/26.04/cloud"}, "linux-golden-1")
    kinds = [command[1] for command in builder.commands]
    assert kinds == ["copy", "delete", "copy"]


def test_linux_rebuild_frees_the_name_first(builder):
    builder.found, builder.cached = ["linux-golden-1"], [False]
    images._build_linux({"source_image": "images:ubuntu/26.04/cloud"}, "linux-golden-1")
    assert [command[:3] for command in builder.commands][0] == ("image", "alias", "delete")
    assert len(names(builder.commands, "image", "copy")) == 1


# OPNsense


def test_firewall_secrets_never_appear_in_a_command(builder, settings):
    """covers: 0005 AC-1"""
    settings["images"]["opnsense"]["admin_password"] = "hunter2"  # noqa: S105
    images._build_opnsense(settings, "opnsense-golden-1")
    secrets = json.loads(builder.pushed["secrets.json"])
    assert secrets["admin_password"] == "hunter2"  # noqa: S105
    everything = repr(builder.commands + builder.inside)
    assert not any(value in everything for value in secrets.values())
    (push,) = [command for command in builder.commands if command[-1] == "0600"]
    assert push[3].endswith("/secrets.json")


def test_firewall_image_carries_its_name_and_nothing_is_left(builder, settings):
    """labctl finds the API key of a running firewall by this name."""
    builder.found = ["build-opnsense"]
    images._build_opnsense(settings, "opnsense-golden-1")
    (publish,) = names(builder.commands, "publish")
    assert "name=opnsense-golden-1" in publish
    assert builder.commands[-1] == ("delete", "-f", "lab:build-opnsense")


def test_failed_firewall_build_publishes_nothing_and_cleans_up(builder, settings):
    builder.found, builder.fail = ["build-opnsense"], "restart"
    with pytest.raises(LabError, match="it broke"):
        images._build_opnsense(settings, "opnsense-golden-1")
    assert not names(builder.commands, "publish")
    assert builder.commands[-1][0] == "delete"


# Windows


def test_windows_build_ends_when_the_vm_switches_off(builder):
    assert images._windows_done("build-windows")


def test_windows_build_stops_early_with_the_reason(builder, monkeypatch):
    builder.status = "Running"
    monkeypatch.setattr(incus, "execute", lambda *_, **__: "driver missing\r\n")
    with pytest.raises(LabError, match="driver missing"):
        images._windows_done("build-windows")


def test_windows_build_goes_on_while_there_is_no_agent(builder, monkeypatch):
    def no_agent(*_, **__):
        raise LabError("agent is not running")

    builder.status = "Running"
    monkeypatch.setattr(incus, "execute", no_agent)
    assert not images._windows_done("build-windows")


def test_windows_build_needs_enough_disk(builder, settings, write, tmp_path, monkeypatch):
    write(settings)
    (tmp_path / "isos/Win11_24H2_x64.iso").write_bytes(b"x" * 1000)
    monkeypatch.setattr(images.shutil, "disk_usage", lambda _: SimpleNamespace(free=2000))
    with pytest.raises(LabError, match="to repack the Windows ISO"):
        images._build_windows(settings, tmp_path, "win11-golden-1")
    assert builder.commands == []


@pytest.fixture
def windows(builder, settings, write, tmp_path, monkeypatch):
    """A made up Windows ISO with two editions, and stand ins for mount, wiminfo and distrobuilder."""
    write(settings)
    seen = SimpleNamespace(tools=[], folder={})
    editions = "\n\n".join(
        f"Index:  {index}\nName:  {name}\nDefault Language:  {language}\n"
        for index, (name, language) in enumerate([("Windows 11 Home", "de-DE"), ("Windows 11 Pro", "en-US")], 1)
    )

    def tool(*command):
        seen.tools.append(command)
        if command[0] == "mount":
            iso = tmp_path.__class__(command[-1])
            (iso / "efi/microsoft/boot").mkdir(parents=True)
            (iso / "efi/microsoft/boot/efisys_noprompt.bin").write_text("no prompt")
            (iso / "sources").mkdir()
            (iso / "sources/install.wim").touch()
        if command[0] == "distrobuilder":
            folder = tmp_path.__class__(command[-1]).parent
            seen.folder = {str(p.relative_to(folder)): p.read_text() for p in folder.rglob("*") if p.is_file()}
        return editions if command[0] == "wiminfo" else ""

    monkeypatch.setattr(images, "_tool", tool)
    seen.settings, seen.base = settings, tmp_path
    return seen


def test_windows_iso_installs_without_questions(windows, tmp_path):
    """covers: 0005 AC-1"""
    windows.settings["images"]["windows"]["password"] = "a<b>&c"  # noqa: S105
    (tmp_path / "work").mkdir()
    images._repack(windows.settings, windows.base, tmp_path / "work")
    assert windows.folder["overlay/efi/microsoft/boot/efisys.bin"] == "no prompt"
    answers = windows.folder["Autounattend.xml"]
    assert "en-US" in answers and "Windows 11 Pro" in answers and "@PASSWORD@" not in answers
    assert "scripts/Autounattend.xml" not in windows.folder
    assert json.loads(windows.folder["scripts/settings.json"])["pfx_password"] == "a<b>&c"  # noqa: S105
    assert "a<b>&c" not in repr(windows.tools)
    ca = certs.fingerprint(tmp_path / "certs/ca.pem")
    assert json.loads(windows.folder["scripts/settings.json"])["radius_ca"] == ca
    assert windows.tools[-2][0] == "umount" and windows.tools[-1][0] == "distrobuilder"


def test_edition_that_the_iso_lacks_is_refused_and_the_iso_unmounted(windows, tmp_path):
    windows.settings["images"]["windows"]["edition"] = "Windows 11 Enterprise"
    (tmp_path / "work").mkdir()
    with pytest.raises(LabError, match="no edition named Windows 11 Enterprise"):
        images._repack(windows.settings, windows.base, tmp_path / "work")
    assert windows.tools[-1][0] == "umount"


def test_iso_without_windows_is_refused(tmp_path):
    with pytest.raises(LabError, match="has no Windows installer"):
        images._language(tmp_path, "Windows 11 Pro")


def test_windows_starts_from_its_disk_once_installed(windows, builder, tmp_path):
    """covers: 0005 AC-1. Otherwise every restart would begin Setup again."""
    images._build_windows(windows.settings, windows.base, "win11-golden-1")
    (disk,) = [c for c in names(builder.commands, "config", "device", "set") if "root" in c]
    (installer,) = [c for c in names(builder.commands, "config", "device", "add") if "install" in c]
    priority = [int(command[-1].partition("=")[2]) for command in (disk, installer)]
    assert priority[0] > priority[1]
    assert len(names(builder.commands, "publish")) == 1


@pytest.mark.skipif(not shutil.which("false"), reason="needs a program that fails")
def test_missing_and_failing_programs_are_named():
    with pytest.raises(LabError, match="no-such-program is not installed"):
        images._tool("no-such-program")
    with pytest.raises(LabError, match="false failed"):
        images._tool("false")
