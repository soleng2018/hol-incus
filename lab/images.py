"""Builds the golden images, each named after a hash of everything that goes into it (spec 0005).

A changed input gives a new name, so an image in use is never replaced behind a running VM.
"""

import hashlib
import json
import re
import secrets
import shutil
import subprocess
import tempfile
import time
from collections.abc import Callable, Iterator
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from xml.sax.saxutils import escape

from lab import certs, incus
from lab.errors import LabError

Config = dict[str, Any]

GOLDEN = Path(__file__).parent.parent / "golden"
SECRETS = Path("/etc/labctl/secrets")
CACHE = Path("/var/cache/labctl")
PROJECT = "labbuild"  # Only this file's temporary VMs live here
NETWORK = "incusbr0"  # Internet access for the firewall build
DISTROBUILDER = Path("/opt/distrobuilder")

WINDOWS_MINUTES = 90
# Microsoft's published setup keys. They pick the edition and do not activate Windows.
SETUP_KEYS = {
    "Windows 11 Pro": "W269N-WFGWX-YVC9B-4J6C9-T83GX",
    "Windows 11 Enterprise": "NPPR9-FWDCX-D2C8J-H872K-2YT43",
}


@dataclass(frozen=True)
class Image:
    alias: str
    build: Callable[[str], None]
    ready: Callable[[], bool] = lambda: True  # Anything besides the image that must exist
    kind: str = ""  # linux, opnsense or windows, as under `images` in lab-config.yaml


def wanted(config: Config, base: Path) -> list[Image]:
    """Every image this config needs. Reads files only."""
    problems = certs.problems(config, base)
    if problems:
        raise LabError(*problems)
    images = config["images"]
    linux, opnsense = images["linux"], images["opnsense"]
    firewall = _alias(
        opnsense["name"],
        {key: opnsense[key] for key in ("freebsd_image", "release", "root_disk", "admin_password")},
        _tree(GOLDEN / "opnsense"),
    )
    result = [
        Image(_alias(linux["name"], linux["source_image"]), lambda alias: _build_linux(linux, alias), kind="linux"),
        Image(firewall, lambda alias: _build_opnsense(config, alias), key_file(firewall).is_file, "opnsense"),
    ]
    if any(client["os"] == "windows" for client in config["pod_template"]["clients"]):
        inputs = _windows_inputs(config, base)
        alias = _alias(images["windows"]["name"], inputs)
        result.append(Image(alias, lambda alias: _build_windows(config, base, alias), kind="windows"))
    return result


def existing() -> set[str]:
    return {alias["name"] for alias in incus.get("/1.0/images/aliases?recursion=1")}


def missing(images: list[Image]) -> list[Image]:
    have = existing()
    return [image for image in images if image.alias not in have or not image.ready()]


def build(images: list[Image]) -> None:
    """Builds side by side. One failure does not stop the others, and all are reported."""
    if not images:
        return
    _prepare_project()
    with ThreadPoolExecutor(len(images)) as pool:
        jobs = {image.alias: pool.submit(_build_one, image) for image in images}
    problems = []
    for alias, job in jobs.items():
        error = job.exception()
        if isinstance(error, LabError):
            problems += [f"{alias}: {problem}" for problem in error.problems]
        elif error:
            raise error
    if problems:
        raise LabError(*problems)


def key_file(alias: str) -> Path:
    """Where the firewall API key of an image is kept."""
    return SECRETS / f"opnsense-{alias.rpartition('-')[2]}.json"


def _build_one(image: Image) -> None:
    started = time.monotonic()
    _say(image.alias, "building")
    try:
        image.build(image.alias)
    except LabError:
        _say(image.alias, "FAILED. The reason follows when the other images are done")
        raise
    _say(image.alias, f"built in {(time.monotonic() - started) / 60:.0f} minutes")


def _say(alias: str, what: str) -> None:
    print(f"Image {alias}: {what}\n", end="", flush=True)  # One write, as builds run side by side


# Names


def _alias(name: str, *inputs: Any) -> str:
    text = json.dumps(inputs, sort_keys=True)
    return f"{name}-{hashlib.sha256(text.encode()).hexdigest()[:12]}"


def _checksum(path: Path) -> str:
    with path.open("rb") as file:
        return hashlib.file_digest(file, "sha256").hexdigest()


def _tree(folder: Path, skip: str = "") -> dict[str, str]:
    """Checksum of every file under a folder, except in the subfolder `skip`."""
    names = {str(path.relative_to(folder)): path for path in folder.rglob("*") if path.is_file()}
    return {name: _checksum(path) for name, path in names.items() if not (skip and name.startswith(f"{skip}/"))}


def _windows_inputs(config: Config, base: Path) -> dict[str, Any]:
    windows = config["images"]["windows"]
    assets = _tree(base / windows["files_dir"], "" if certs.supplied(config) else "client-certs")
    # Generated files are hashed at their source: a .pfx differs each time it is written, and files_dir is filled later.
    assets.pop(f"certs/{certs.CA_NAME}", None)
    public = {path.name: _checksum(path) if path.is_file() else "not made yet" for path in certs.files(config, base)}
    settings = {key: windows[key] for key in ("edition", "root_disk", "username", "password", "autologon")}
    isos = {key: _checksum(base / windows[key]) for key in ("iso_path", "virtio_iso_path")}
    return {
        **settings,
        **isos,
        "files_dir": assets,
        "certificates": public,
        "scripts": _tree(GOLDEN / "windows"),
        "mgmt_host": config["incus"]["mgmt_network"]["mgmt_vm_ip"],
        "distrobuilder": _distrobuilder_commit(),
    }


def _distrobuilder_commit() -> str:
    try:
        # Fixed program, no shell.
        result = subprocess.run(  # noqa: S603
            ["git", "-C", str(DISTROBUILDER), "rev-parse", "HEAD"],  # noqa: S607
            capture_output=True,
            text=True,
        )
    except FileNotFoundError as error:
        raise LabError("git is not installed. Run labctl on mgmt") from error
    if result.returncode:
        raise LabError(f"{DISTROBUILDER} is missing. Run labctl on mgmt")
    return result.stdout.strip()


# Build VMs


def _prepare_project() -> None:
    if PROJECT not in {project["name"] for project in incus.get("/1.0/projects?recursion=1")}:
        # Own profiles, so nothing is inherited. Images are shared, so the result lands where the pods look.
        features = ["features.images=false", "features.networks=false", "features.profiles=true"]
        options = [word for feature in features for word in ("-c", feature)]
        incus.run("project", "create", f"{incus.REMOTE}:{PROJECT}", *options)


def _remove(vm: str) -> None:
    if vm in {found["name"] for found in incus.get(f"/1.0/instances?recursion=1&project={PROJECT}")}:
        incus.run("delete", "-f", f"{incus.REMOTE}:{vm}", project=PROJECT)


@contextmanager
def _temporary_vm(name: str) -> Iterator[str]:
    """Removes the VM before, in case a crash left one, and after."""
    _remove(name)
    try:
        yield f"{incus.REMOTE}:{name}"
    finally:
        _remove(name)


def _wait(what: str, test: Callable[[], bool], seconds: int, pause: int = 3) -> None:
    end = time.monotonic() + seconds
    while not test():
        if time.monotonic() > end:
            raise LabError(f"waited {seconds // 60} minutes for {what}")
        time.sleep(pause)


def _answers(vm: str, *command: str) -> bool:
    try:
        incus.execute(vm, *command, project=PROJECT, timeout=30)
    except LabError:
        return False
    return True


def _is_stopped(vm: str) -> bool:
    return incus.get(f"/1.0/instances/{vm}?project={PROJECT}")["status"] == "Stopped"


def _publish(vm: str, alias: str, *properties: str) -> None:
    # --reuse: with --rebuild-images the name can exist already. Running VMs keep their own disk.
    target = f"{incus.REMOTE}:"
    incus.run("publish", vm, target, *properties, "--alias", alias, "--reuse", project=PROJECT, timeout=3600)


# Linux


def _build_linux(linux: dict[str, str], alias: str) -> None:
    if alias in existing():
        incus.run("image", "alias", "delete", f"{incus.REMOTE}:{alias}")
    copy = ("image", "copy", linux["source_image"], f"{incus.REMOTE}:", "--vm", "--alias", alias)
    incus.run(*copy, timeout=1800)
    image = incus.get(f"/1.0/images/aliases/{alias}")["target"]
    if incus.get(f"/1.0/images/{image}")["cached"]:
        # Launching a VM from the same source had left it in the cache, which Incus empties after 10 days without use.
        incus.run("image", "delete", f"{incus.REMOTE}:{image}")
        incus.run(*copy, timeout=1800)


# OPNsense


def _build_opnsense(config: Config, alias: str) -> None:
    settings = config["images"]["opnsense"]
    name, folder = "build-opnsense", "/root/lab-build"
    with _temporary_vm(name) as vm:
        incus.run(
            "launch", settings["freebsd_image"], vm, "--vm", "--no-profiles",
            "-s", config["incus"]["storage_pool"], "-n", NETWORK, "-d", f"root,size={settings['root_disk']}",
            "-c", "security.secureboot=false", "-c", "limits.cpu=2", "-c", "limits.memory=2GiB",
            project=PROJECT, timeout=1800,
        )  # fmt: skip
        # The agent answers before the network is up.
        online = ("fetch", "-q", "-T", "10", "-o", "/dev/null", "https://pkg.opnsense.org/")
        _wait("FreeBSD to start and reach the Internet", lambda: _answers(name, *online), 300)
        incus.execute(name, "mkdir", "-m", "700", folder, project=PROJECT)
        for path in sorted((GOLDEN / "opnsense").iterdir()):
            incus.run("file", "push", str(path), f"{vm}{folder}/", project=PROJECT)
        key = _api_key(alias)
        with tempfile.NamedTemporaryFile("w", suffix=".json") as file:  # Created with mode 0600
            json.dump({**key, "admin_password": settings["admin_password"]}, file)
            file.flush()
            incus.run("file", "push", file.name, f"{vm}{folder}/secrets.json", "--mode", "0600", project=PROJECT)
        incus.execute(name, "sh", f"{folder}/install.sh", settings["release"], project=PROJECT, timeout=3600)
        _say(alias, "converted to OPNsense, now the plugins and the patch")
        incus.run("restart", vm, project=PROJECT, timeout=300)
        # The web page is up before name resolution works, which the plugins need.
        ready = ("curl", "-ksf", "-o", "/dev/null", "https://127.0.0.1/")
        _wait("OPNsense to start", lambda: _answers(name, *ready) and _answers(name, *online), 300)
        incus.execute(name, "sh", f"{folder}/finish.sh", project=PROJECT, timeout=1800)
        incus.run("stop", vm, project=PROJECT, timeout=300)
        _publish(
            vm, alias, "os=OPNsense", f"name={alias}", f"release={settings['release']}", "requirements.secureboot=false"
        )


def _api_key(alias: str) -> dict[str, str]:
    """Kept when the same image is built again, because running firewalls still use it."""
    path = key_file(alias)
    if path.is_file():
        return json.loads(path.read_text())
    key = {"key": secrets.token_hex(40), "secret": secrets.token_hex(40)}
    SECRETS.mkdir(mode=0o700, parents=True, exist_ok=True)
    path.touch(mode=0o600)
    path.write_text(json.dumps(key))
    return key


# Windows


def _build_windows(config: Config, base: Path, alias: str) -> None:
    windows = config["images"]["windows"]
    name, pool = "build-windows", config["incus"]["storage_pool"]
    CACHE.mkdir(mode=0o700, parents=True, exist_ok=True)
    source = base / windows["iso_path"]
    # The new ISO, plus the changed copies of its largest files.
    if shutil.disk_usage(CACHE).free < 2.5 * source.stat().st_size:
        raise LabError(f"{CACHE} needs {2.5 * source.stat().st_size / 1024**3:.0f} GiB free to repack the Windows ISO")
    with _temporary_vm(name) as vm, _temporary_volume(pool, name) as volume:
        with tempfile.TemporaryDirectory(dir=CACHE) as folder:
            iso = _repack(config, base, Path(folder))
            _say(alias, "ISO repacked, now installing Windows")
            volume_target = f"{incus.REMOTE}:{pool}"
            incus.run(
                "storage",
                "volume",
                "import",
                volume_target,
                str(iso),
                volume,
                "--type=iso",
                project=PROJECT,
                timeout=3600,
            )
        incus.run(
            "init", vm, "--empty", "--vm", "--no-profiles", "-s", pool,
            "-d", f"root,size={windows['root_disk']}", "-c", "image.os=Windows",
            "-c", "limits.cpu=4", "-c", "limits.memory=4GiB", project=PROJECT,
        )  # fmt: skip
        # The disk first: it is empty on the first boot, and later boots must not start Setup again.
        incus.run("config", "device", "set", vm, "root", "boot.priority=10", project=PROJECT)
        for device in (
            ["install", "disk", f"pool={pool}", f"source={volume}", "boot.priority=5"],
            ["agent", "disk", "source=agent:config"],
            ["vtpm", "tpm"],
        ):
            incus.run("config", "device", "add", vm, *device, project=PROJECT)
        incus.run("start", vm, project=PROJECT)
        _wait("Windows to install", lambda: _windows_done(name), WINDOWS_MINUTES * 60, pause=15)
        _say(alias, "installed, now publishing")
        _publish(vm, alias, "os=Windows", f"release={windows['edition']}")


def _windows_done(vm: str) -> bool:
    if _is_stopped(vm):
        return True
    try:
        reason = incus.execute(vm, "cmd", "/c", r"type C:\LabTools\logs\failed.txt", project=PROJECT, timeout=30)
    except LabError:
        return False  # No agent yet, or no failure
    raise LabError(f"Windows setup failed: {reason.strip()}")


@contextmanager
def _temporary_volume(pool: str, name: str) -> Iterator[str]:
    def remove() -> None:
        path = f"/1.0/storage-pools/{pool}/volumes/custom?recursion=1&project={PROJECT}"
        if name in {volume["name"] for volume in incus.get(path)}:
            incus.run("storage", "volume", "delete", f"{incus.REMOTE}:{pool}", name, project=PROJECT)

    remove()
    try:
        yield name
    finally:
        # Runs before the VM is removed, so let go of the volume first.
        _remove(name)
        remove()


def _repack(config: Config, base: Path, folder: Path) -> Path:
    """Makes an ISO that installs by itself, with the drivers, scripts and files_dir on it."""
    windows = config["images"]["windows"]
    source = base / windows["iso_path"]
    boot, scripts = folder / "overlay/efi/microsoft/boot", folder / "scripts"
    boot.mkdir(parents=True)
    with _mounted(source, folder / "source") as iso:
        # The standard loader waits for "press any key".
        shutil.copyfile(iso / "efi/microsoft/boot/efisys_noprompt.bin", boot / "efisys.bin")
        language = _language(iso, windows["edition"])
    values = {
        "LANGUAGE": language,
        "EDITION": windows["edition"],
        "PRODUCT_KEY": SETUP_KEYS.get(windows["edition"], ""),
        "USERNAME": windows["username"],
        "PASSWORD": windows["password"],
        # Even without autologon the first sign in is automatic, because it finishes the setup.
        "LOGON_COUNT": "9999999" if windows["autologon"] else "1",
    }
    shutil.copytree(GOLDEN / "windows", scripts)
    for name in ("Autounattend.xml", "clone-unattend.xml"):
        (scripts / name).write_text(fill((scripts / name).read_text(), values))
    answers = (scripts / "Autounattend.xml").rename(folder / "Autounattend.xml")
    settings = {
        "mgmt_host": config["incus"]["mgmt_network"]["mgmt_vm_ip"],
        "pfx_password": windows["password"],
        "radius_ca": certs.fingerprint(certs.server_files(config, base)[0]),
    }
    (scripts / "settings.json").write_text(json.dumps(settings))
    target = folder / "win11-repacked.iso"
    _tool(
        "distrobuilder", "repack-windows", "--cache-dir", str(folder / "cache"), "--windows-version", "w11",
        "--windows-arch", "amd64", "--drivers", str(base / windows["virtio_iso_path"]), "--unattend", str(answers),
        "--add-dir", f"{base / windows['files_dir']}:LabAssets", "--add-dir", f"{scripts}:LabScripts",
        "--add-dir", f"{folder / 'overlay'}", str(source), str(target),
    )  # fmt: skip
    return target


def fill(template: str, values: dict[str, str]) -> str:
    """Puts values into @NAME@ marks in XML."""
    return re.sub(r"@([A-Z_]+)@", lambda mark: escape(values[mark[1]]), template)


def _language(iso: Path, edition: str) -> str:
    """The language of the wanted edition, which also proves that the ISO has it."""
    for name in ("install.wim", "install.esd"):
        if (iso / "sources" / name).is_file():
            shown = _tool("wiminfo", str(iso / "sources" / name))
            for block in shown.split("\n\n"):
                facts = dict(re.findall(r"^([A-Z][\w ]*):\s+(.*?)\s*$", block, re.MULTILINE))
                if facts.get("Name") == edition:
                    return facts["Default Language"]
            raise LabError(f"images.windows.edition: the ISO has no edition named {edition}")
    raise LabError("images.windows.iso_path: this ISO has no Windows installer")


@contextmanager
def _mounted(iso: Path, folder: Path) -> Iterator[Path]:
    folder.mkdir()
    _tool("mount", "-o", "ro,loop", str(iso), str(folder))
    try:
        yield folder
    finally:
        _tool("umount", str(folder))


def _tool(*command: str) -> str:
    try:
        # Fixed programs, no shell.
        result = subprocess.run(command, capture_output=True, text=True, errors="replace")  # noqa: S603
    except FileNotFoundError as error:
        raise LabError(f"{command[0]} is not installed. Run labctl on mgmt") from error
    if result.returncode:
        raise LabError(f"{command[0]} failed:\n{result.stderr.strip()[-2000:]}")
    return result.stdout
