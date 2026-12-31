"""The saved clean state of every pod VM, and the reset to it (spec 0009).

`golden` is a snapshot of a stopped VM. `golden-new` exists only while `golden` is being replaced.
"""

import base64
import socket
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from ipaddress import ip_interface, ip_network
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from lab import incus, locks, opnsense, usb
from lab.errors import LabError

Config = dict[str, Any]

GOLDEN, NEW = "golden", "golden-new"
FIREWALL = "opnsense"
# One empty file per VM whose change is not in its `golden` yet. Only about unfinished work, never about settings.
UNFINISHED = Path("/var/lib/labctl/refresh")

FIRST_START_SECONDS = 900  # A new Windows clone needs about 4 minutes
CHECK_SECONDS = 180
STOP_SECONDS = 540
READY_SECONDS = 600
NO_OSPF = "OSPF is not Full on"

# Kea first, because it would write the leases again.
FORGET_LEASES = """
configctl kea stop
for i in 1 2 3 4 5 6 7 8 9 10; do pgrep -q kea-dhcp4 || break; sleep 1; done
if pgrep -q kea-dhcp4; then echo "kea-dhcp4 does not stop"; exit 1; fi
rm -f /var/db/kea/kea-leases4.csv*
"""
FIRST_START = r"""
if (-not (Test-Path C:\LabTools\system\ready.txt)) { Write-Output 'the first start is not finished'; exit 1 }
"""
# The address is asked here too: an old image does not know that it must be static, and DHCP would hide that.
NETWORK_CHECK = r"""
$ip = @{ InterfaceAlias = 'Lab-Mgmt'; AddressFamily = 'IPv4' }
$now = "$((Get-NetIPInterface @ip).Dhcp) $((Get-NetIPAddress @ip).IPAddress)"
if ($now -ne 'Disabled @ADDRESS@') { Write-Output "DHCP and address are '$now', not 'Disabled @ADDRESS@'"; exit 1 }
& C:\LabTools\system\Test-LabNetwork.ps1
exit $LASTEXITCODE
"""
# The first message of every remote desktop connection.
RDP_HELLO = bytes.fromhex("030000130ee000000000000100080003000000")


@dataclass(frozen=True)
class Vm:
    pod: str
    name: str

    def __str__(self) -> str:
        return f"{self.pod}/{self.name}"

    @property
    def marker(self) -> Path:
        return UNFINISHED / f"{self.pod}.{self.name}"

    def run(self, *args: str, timeout: int = 600) -> None:
        """An incus command whose last words can follow the VM's name, for example snapshot create NAME golden."""
        split = 2 if args[0] == "snapshot" else 1
        incus.run(*args[:split], f"{incus.REMOTE}:{self.name}", *args[split:], project=self.pod, timeout=timeout)

    def status(self) -> str:
        return incus.get(f"/1.0/instances/{self.name}?project={self.pod}")["status"]

    def snapshots(self) -> set[str]:
        paths = incus.get(f"/1.0/instances/{self.name}/snapshots?project={self.pod}")
        return {urlsplit(path).path.rpartition("/")[2] for path in paths}

    def start(self) -> None:
        if self.status() != "Running":
            with locks.disks(starting=True):
                self.run("start")

    def kill(self) -> None:
        if self.status() != "Stopped":
            try:
                with locks.disks(starting=False):
                    self.run("stop", "--force")
            except LabError:
                # Incus can report a disk that stays busy although the VM has stopped. The restore needs only that.
                if self.status() != "Stopped":
                    raise


def in_pods(pods: list[str]) -> list[Vm]:
    found = incus.get("/1.0/instances?recursion=1&all-projects=true")
    return [Vm(vm["project"], vm["name"]) for vm in found if vm["project"] in pods]


# Replacing `golden`


def recover(vm: Vm) -> bool:
    """Tidies up after a run that stopped half way. Says whether the VM has a `golden`."""
    found = vm.snapshots()
    if NEW in found and GOLDEN in found:
        vm.run("snapshot", "delete", NEW)
    elif NEW in found:
        # The old one was already deleted, which happens only after the new one was checked.
        vm.run("snapshot", "rename", NEW, GOLDEN)
        vm.marker.unlink(missing_ok=True)
    return bool(found & {GOLDEN, NEW})


def restore(vm: Vm) -> None:
    """Leaves the VM stopped, in its clean state."""
    vm.kill()
    with locks.disks(starting=False):
        vm.run("snapshot", "restore", GOLDEN)


def begin(vm: Vm) -> None:
    """Before any change to a VM: back to the clean state, so that nothing of a student is saved."""
    if recover(vm):
        vm.marker.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        vm.marker.touch()
        restore(vm)


def resume(pods: list[str]) -> list[Vm]:
    """Takes back every change that never reached `golden`, so that this run makes it again. Returns those VMs."""
    vms = in_pods(pods)
    found = [vm for vm in vms if recover(vm) and vm.marker.exists()]
    for vm in found:
        restore(vm)
        vm.start()  # The plan may still be refused, and that must not leave the pod off
    return found


def save(vm: Vm) -> None:
    """Takes the snapshot. At every moment, one of the two is complete."""
    vm.run("stop", "--timeout", str(STOP_SECONDS), timeout=STOP_SECONDS + 60)
    recover(vm)
    vm.run("snapshot", "create", NEW)
    if NEW not in vm.snapshots() or vm.status() != "Stopped":
        raise LabError(f"{vm}: the new clean state was not saved. The old one is still there")
    if GOLDEN in vm.snapshots():
        vm.run("snapshot", "delete", GOLDEN)
    vm.run("snapshot", "rename", NEW, GOLDEN)
    vm.marker.unlink(missing_ok=True)
    vm.start()


def firewall(config: Config, pod: dict[str, Any], base: Path) -> list[str]:
    """Configures one firewall and keeps its `golden` up to date. Returns what changed."""
    vm = Vm(f"{config['lab']['project_prefix']}{pod['id']}", FIREWALL)
    has_golden, unfinished = recover(vm), vm.marker.exists()
    vm.start()
    if has_golden and not unfinished:
        if not opnsense.configure(config, pod, base, dry_run=True):
            return []
        # Either the config file changed or a student did. Only the clean state can tell.
        begin(vm)
        vm.start()
    changes = opnsense.configure(config, pod, base)
    if has_golden and not unfinished and not changes:
        vm.marker.unlink(missing_ok=True)
        return ["returned to its clean state, because only a student's changes were different"]
    left = opnsense.configure(config, pod, base, dry_run=True)
    if left:
        raise LabError(f"{vm}: still different after it was configured: {', '.join(left)}")
    incus.execute(FIREWALL, "sh", "-c", FORGET_LEASES, project=vm.pod, timeout=60)
    save(vm)
    return [*changes, "clean state saved"]


def client(config: Config, pod: dict[str, Any], client: dict[str, Any]) -> bool:
    """Saves the clean state of a client that is new or was changed. Says whether it did."""
    vm = Vm(f"{config['lab']['project_prefix']}{pod['id']}", client["name"])
    if vm not in in_pods([vm.pod]) or (recover(vm) and not vm.marker.exists()):
        return False
    vm.start()
    _check_client(config, pod, vm, client)
    save(vm)
    return True


def _check_client(config: Config, pod: dict[str, Any], vm: Vm, client: dict[str, Any]) -> None:
    where = address(config, pod, client)
    _wait_for(vm, FIRST_START, FIRST_START_SECONDS)
    try:
        _wait_for(vm, NETWORK_CHECK.replace("@ADDRESS@", where), CHECK_SECONDS, where)
    except LabError:
        # The network is set up at every start, so a second one may cure it.
        vm.run("restart", timeout=STOP_SECONDS)
        _wait_for(vm, NETWORK_CHECK.replace("@ADDRESS@", where), CHECK_SECONDS, where)


def _wait_for(vm: Vm, script: str, seconds: int, address: str = "") -> None:
    """Runs a check inside Windows until it passes. With an address, remote desktop must answer there too."""
    # Encoded, so that no quotes or line ends get lost on the way.
    encoded = base64.b64encode(script.encode("utf-16-le")).decode()
    command = ("powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-EncodedCommand", encoded)
    end = time.monotonic() + seconds
    while True:
        try:
            incus.execute(vm.name, *command, project=vm.pod, timeout=60)
            if not address or answers_rdp(address):
                return
            problem = f"remote desktop does not answer at {address}"
        except LabError as error:
            problem = str(error)
        if time.monotonic() > end:
            raise LabError(f"{vm}: no clean state saved, because it is not ready: {problem}")
        time.sleep(5)


# Reset


def reset(config: Config, pod: str) -> list[Vm]:
    """Returns every VM of a pod to `golden` and starts it. The caller holds the pod's lock.

    The result lists the VMs whose last change is not in `golden`, because an apply did not finish.
    """
    vms = in_pods([pod])
    if not vms:
        raise LabError(f"{pod} is not created yet. Run labctl apply")
    missing = [str(vm) for vm in vms if not recover(vm)]
    if missing:
        raise LabError(f"{pod} was not touched: no clean state of {', '.join(missing)}. Run labctl apply")
    with ThreadPoolExecutor(len(vms)) as pool:
        # Nothing starts unless every VM is clean.
        _all(pool, restore, vms)
        _all(pool, Vm.start, [vm for vm in vms if vm.name == FIREWALL])
        _all(pool, Vm.start, [vm for vm in vms if vm.name != FIREWALL])
    return [vm for vm in vms if vm.marker.exists()]


def _all(pool: ThreadPoolExecutor, action: Callable[[Vm], None], vms: list[Vm]) -> None:
    problems = []
    for vm, job in [(vm, pool.submit(action, vm)) for vm in vms]:
        try:
            job.result()
        except LabError as error:
            problems.append(f"{vm}: {error}")
    if problems:
        raise LabError(*problems)


def wait_until_ready(config: Config, pod: str) -> None:
    """Ready means usable. Only reads, and must run without the pod's lock: the watchdog brings the dongles back."""
    end = time.monotonic() + READY_SECONDS
    while problems := not_ready(config, pod):
        if time.monotonic() > end:
            raise LabError(*(f"{pod}: clean, but not ready: {problem}" for problem in problems))
        time.sleep(3)


def not_ready(config: Config, pod: str) -> list[str]:
    settings = next(entry for entry in config["pods"] if f"{config['lab']['project_prefix']}{entry['id']}" == pod)
    problems = []
    try:
        full = full_uplinks(config, settings)
        for uplink in config["pod_template"]["opnsense"]["uplinks"]:
            if uplink["name"] not in full:
                problems.append(f"{NO_OSPF} {uplink['name']}")
    except LabError as error:
        problems.append(str(error))
    for client in config["pod_template"]["clients"]:
        if not answers_rdp(address(config, settings, client)):
            problems.append(f"{client['name']}: remote desktop does not answer")
    try:
        for client in usb.read(config).clients:
            if client.pod == pod and client.mac not in (client.seen or ()):
                problems.append(f"{client.name}: does not have its own dongle")
    except LabError as error:
        problems.append(str(error))
    return problems


def full_uplinks(config: Config, pod: dict[str, Any]) -> set[str]:
    """Names of the uplinks on which a Nile switch is a complete OSPF neighbour."""
    rows = opnsense.connect(config, pod).post("quagga/diagnostics/search_ospfneighbor")["rows"]
    # For example "vtnet1:172.16.0.1" and "Full/DR".
    full = {row["ifaceName"].partition(":")[2] for row in rows if row["nbrState"].startswith("Full")}
    uplinks = config["pod_template"]["opnsense"]["uplinks"]
    return {uplink["name"] for uplink in uplinks if str(ip_interface(uplink["ip"]).ip) in full}


def address(config: Config, pod: dict[str, Any], client: dict[str, Any]) -> str:
    return str(ip_network(config["incus"]["mgmt_network"]["subnet"])[pod["id"] * 256 + client["mgmt_host_octet"]])


def answers_rdp(address: str) -> bool:
    try:
        with socket.create_connection((address, 3389), timeout=3) as connection:
            connection.sendall(RDP_HELLO)
            return connection.recv(1) == b"\x03"
    except OSError:
        return False
