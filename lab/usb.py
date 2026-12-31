"""Gives every USB dongle back to its own client VM (spec 0008). Runs every 15 seconds on mgmt.

A bus and device number is only an address. What a dongle is, is told by its MAC: from the server if it has a driver
for it, otherwise from inside the VM that holds it.
"""

import json
import time
from collections.abc import Iterator
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from lab import incus, locks
from lab.errors import LabError

Config = dict[str, Any]

STATE = Path("/var/lib/labctl/usb.json")
BOOT_ID = Path("/proc/sys/kernel/random/boot_id")
DEVICE = "lab-usb"  # Its name in every usb-<client> profile

BAD_READINGS = 2  # One could be a hub that is still starting
ATTACH_SECONDS = 25  # Windows needs a few to load the driver
LEFTOVER_SECONDS = 45  # Windows took 29 to forget a dongle that was detached
RESTART_SECONDS = 60
RETRY_SECONDS = 300  # Before trying the same unknown dongles again


@dataclass
class Client:
    pod: str
    name: str
    mac: str  # The dongle it should have
    status: str = "not created"
    seen: set[str] | None = None  # MACs inside the VM. None while the agent does not answer
    address: str = ""  # Where its profile points, as bus:device

    @property
    def key(self) -> str:
        return f"{self.pod}/{self.name}"


@dataclass
class Reading:
    """The server and every client at one moment."""

    clients: list[Client]
    dongles: dict[str, str]  # Address -> model, only the models under usb_ids
    present: set[str]  # Address of every USB device
    macs: dict[str, str]  # Address -> MAC, where it is known for certain
    trunk: str | None  # Its address, "" if it is not a USB device, None if it is not visible

    def find(self, mac: str) -> str:
        """Where a dongle is. Nowhere while the trunk is not visible, because then nothing may be attached."""
        if self.trunk is None:
            return ""
        return next((address for address in self.dongles if self.macs.get(address) == mac), "")

    def unknown(self) -> list[str]:
        """Dongles that nobody uses and whose MAC the server cannot see. None at all while the trunk is not visible."""
        used = {client.address for client in self.clients}
        if self.trunk is None:
            return []
        return [address for address in self.dongles if address not in {*used, *self.macs, self.trunk}]


def read(config: Config) -> Reading:
    vms = {(vm["project"], vm["name"]): vm for vm in incus.get("/1.0/instances?recursion=2&all-projects=true")}
    resources = incus.get("/1.0/resources")
    clients = []
    for pod in config["pods"]:
        project = f"{config['lab']['project_prefix']}{pod['id']}"
        for name, mac in pod["usb_macs"].items():
            client = Client(project, name, mac.lower())
            if vm := vms.get((project, name)):
                # A VM that is being made or deleted has no devices yet, or no longer.
                device = (vm.get("expanded_devices") or {}).get(DEVICE, {})
                client.status, client.seen = vm["status"], _guest_macs(vm.get("state"))
                client.address = f"{device['busnum']}:{device['devnum']}" if device else ""
            clients.append(client)

    devices = {
        f"{device['bus_address']}:{device['device_address']}": f"{device['vendor_id']}:{device['product_id']}"
        for device in resources["usb"]["devices"] or []
    }
    trunk, macs = None, {}
    for card in resources["network"]["cards"] or []:
        for port in card.get("ports") or []:
            address, mac = card.get("usb_address", ""), port.get("address", "").lower()
            if mac == config["incus"]["trunk_mac"].lower():
                trunk = address
            if address:
                macs[address] = mac
    ours = {client.mac for client in clients}
    for client in clients:
        inside = ours & (client.seen or set())
        # The server lost sight of it when the VM took it.
        if client.address in devices and client.address not in macs and len(inside) == 1:
            macs[client.address] = inside.pop()
    dongles = {address: model for address, model in devices.items() if model in config["usb_ids"] and address != trunk}
    return Reading(clients, dongles, set(devices), macs, trunk)


def _guest_macs(state: dict[str, Any] | None) -> set[str] | None:
    # Without the agent, Incus reports -1 processes and only the network card that it made itself.
    if not state or state["processes"] < 0:
        return None
    return {port["hwaddr"].lower() for port in (state["network"] or {}).values() if port["hwaddr"]}


# What is remembered between two runs


def load() -> dict[str, Any]:
    try:
        return json.loads(STATE.read_text())
    except FileNotFoundError, ValueError:
        return {}


def save(state: dict[str, Any]) -> None:
    STATE.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    new = STATE.with_suffix(".new")
    new.write_text(json.dumps(state, indent=1))
    new.rename(STATE)


# One run


@dataclass
class Watchdog:
    config: Config
    dry_run: bool = False
    state: dict[str, Any] = field(default_factory=load)
    learned: dict[str, str] = field(default_factory=dict)  # Address -> MAC, found by trying
    tried_macs: set[str] = field(default_factory=set)  # Every address that a try brought into a VM

    def run(self) -> None:
        # Before it even looks: asking a VM for its state while it is being deleted can make the delete fail.
        with locks.no_apply() as quiet:
            if not quiet:
                if self.dry_run:
                    print("`apply` is running, so nothing was checked.")
                return
            self.reading = read(self.config)
        self.state.setdefault("clients", {})
        self._notice_a_restart()
        try:
            for pod in dict.fromkeys(client.pod for client in self.reading.clients):
                with locks.free_pod(pod) as free:
                    if free:
                        self._pod(pod)
        finally:
            if not self.dry_run:
                save(self.state)

    def _pod(self, pod: str) -> None:
        for key in [client.key for client in self.reading.clients if client.pod == pod]:
            try:
                self._client(key)
            except LabError as error:
                # One broken VM must not keep the others from getting their dongle back.
                self._say_once(key, f"{key}: {error}")

    def _notice_a_restart(self) -> None:
        """mgmt starts together with the server, and clients do not start by themselves."""
        boot = BOOT_ID.read_text().strip()
        if self.state.get("boot") not in (None, boot):
            self.state["to_start"] = [client.key for client in self.reading.clients]
            # Everything else that is remembered is about numbers that no longer mean anything.
            for memory in self.state["clients"].values():
                memory.pop("bound", None)
                memory.pop("tried_at", None)
        self.state["boot"] = boot

    def _get(self, key: str) -> Client:
        return next(client for client in self.reading.clients if client.key == key)

    def _client(self, key: str) -> None:
        client = self._get(key)
        memory = self.state["clients"].setdefault(key, {"state": "new", "bad": 0})
        # First of all, and without waiting for a second reading.
        trunk_mac = self.config["incus"]["trunk_mac"].lower()
        if client.address and (client.address == self.reading.trunk or trunk_mac in (client.seen or ())):
            self._say(f"{key}: held the trunk adapter, taking it away")
            self._point(client, "")
        if key in self.state.get("to_start", []):
            self._start(client)
            return
        if client.status != "Running" or client.seen is None:
            if "bound" in memory:
                memory["bound"]["at"] = time.time()  # The wait counts from when the VM answers
            return
        if client.mac in client.seen:
            self._healthy(client, memory)
            return
        memory["bad"] += 1
        if memory["bad"] >= BAD_READINGS or self.dry_run:
            self._repair(client, memory)

    def _start(self, client: Client) -> None:
        """After a server restart the numbers mean nothing any more, so the old one goes before the VM starts."""
        if client.status == "Stopped":
            self._point(client, "")
            if not self.dry_run:
                with locks.disks(starting=True):
                    incus.run("start", f"{incus.REMOTE}:{client.name}", project=client.pod)
            self._say(f"{client.key}: started after a server restart")
        if not self.dry_run:
            self.state["to_start"].remove(client.key)

    def _healthy(self, client: Client, memory: dict[str, Any]) -> None:
        if memory["state"] != "healthy":
            self._say(f"{client.key}: has its own dongle")
            memory["changed"] = _now()
        model = self.reading.dongles.get(client.address) or memory.get("model")
        self.state["clients"][client.key] = {
            "state": "healthy", "bad": 0, "changed": memory.get("changed", _now()), "model": model,
        }  # fmt: skip

    def _repair(self, client: Client, memory: dict[str, Any]) -> None:
        bound = memory.get("bound")
        if bound and bound["address"] == client.address and client.address in self.reading.present:
            # The right dongle is attached, so only the VM can be slow.
            if time.time() - bound["at"] < RESTART_SECONDS:
                return
            if not bound["restarted"]:
                self._say(f"{client.key}: does not see its dongle, restarting the VM once")
                bound.update(at=time.time(), restarted=True)
                if not self.dry_run:
                    incus.run("restart", f"{incus.REMOTE}:{client.name}", project=client.pod, timeout=120)
            elif memory["state"] != "missing":
                self._say(f"{client.key}: does not see its dongle, also not after a restart")
                self._mark(memory, "missing")
            return
        address = self.reading.find(client.mac)
        if address:
            if self._take(client, address):
                self._mark(memory, "rebinding")
                memory["bound"] = {"address": address, "at": time.time(), "restarted": False}
                if self._appears(client):
                    self._healthy(client, memory)
            return
        # Also a dongle that is not its own, or a number that some other device could get next.
        if client.address:
            self._point(client, "")
        if self._try_unknown(client, memory):
            if not self.dry_run:
                self._mark(memory, "rebinding")  # So that the recovery is logged
                self._healthy(self._get(client.key), memory)
        elif memory["state"] != "missing":
            why = ". Trying nothing while the trunk adapter is not visible" if self.reading.trunk is None else ""
            self._say(f"{client.key}: its dongle is missing{why}")
            self._mark(memory, "missing")

    def _take(self, client: Client, address: str) -> bool:
        """Moves a dongle to its client, out of the VM that holds it now."""
        holder = next((other for other in self.reading.clients if other.address == address), None)
        if holder and holder.pod != client.pod:
            with locks.free_pod(holder.pod) as free:
                if not free:
                    return False
                self._point(holder, "")
        elif holder:
            self._point(holder, "")
        self._say(f"{client.key}: attaching its dongle, now at {address}")
        self._point(client, address)
        return True

    def _try_unknown(self, client: Client, memory: dict[str, Any]) -> bool:
        """The server has no driver for these, so the only way to learn their MAC is inside the VM."""
        model = memory.get("model")
        if time.time() - memory.get("tried_at", 0) > RETRY_SECONDS:
            memory["tried"], memory["tried_at"] = [], time.time()
        if self.dry_run:
            fits = [at for at in self.reading.unknown() if model in (None, self.reading.dongles[at])]
            if fits:
                self._say(f"{client.key}: trying the unknown dongles at {', '.join(fits)} until one is its own")
            return bool(fits)
        while True:
            # Read again each time: the trunk may have moved to another number since.
            self._refresh()
            left = [address for address in self.reading.unknown() if address not in memory["tried"]]
            address = next((address for address in left if model in (None, self.reading.dongles[address])), "")
            if not address:
                return False
            memory["tried"].append(address)
            client = self._get(client.key)
            # Read anew for each try, because Windows still reports the last dongle for half a minute.
            before = set(client.seen or ())
            self._point(client, address)
            if self._appears(client, before):
                return True
            # Remember whose it is, for the clients that come next.
            ours = {other.mac for other in self.reading.clients}
            inside = ours & ((client.seen or set()) - before)
            self._point(client, "")
            if len(inside) == 1:
                self.learned[address] = inside.pop()
        return False

    def _refresh(self) -> None:
        self.reading = read(self.config)
        for address, mac in self.learned.items():
            self.reading.macs.setdefault(address, mac)

    def _appears(self, client: Client, before: set[str] | None = None) -> bool:
        """Waits for the dongle to show up in the VM. Another dongle than the wanted one ends the wait early."""
        path = f"/1.0/instances/{client.name}/state?project={client.pod}"
        others, start = 0, time.monotonic()
        deadline = start + ATTACH_SECONDS
        leftovers = {mac for mac in before or () if mac in self.tried_macs}
        for _ in _until(0 if self.dry_run else LEFTOVER_SECONDS + ATTACH_SECONDS):
            client.seen = _guest_macs(incus.get(path))
            seen = client.seen or set()
            if client.mac in seen:
                return True
            if before is not None:
                self.tried_macs |= seen - before
                # Twice, because Windows adds a Wi-Fi dongle's extra adapters one by one.
                others += bool(seen - before)
            if others > 1:
                break
            # The time counts from when the last dongle is gone.
            if leftovers & seen and time.monotonic() - start < LEFTOVER_SECONDS:
                deadline = time.monotonic() + ATTACH_SECONDS
            if time.monotonic() >= deadline:
                break
        return False

    def _point(self, client: Client, address: str) -> None:
        """Changes the client's own USB profile, never the VM."""
        if address and address == self.reading.trunk:
            raise LabError("refused to attach the trunk adapter")
        profile = f"{incus.REMOTE}:usb-{client.name}"
        if client.address and not self.dry_run:
            incus.run("profile", "device", "remove", profile, DEVICE, project=client.pod)
        if address and not self.dry_run:
            bus, device = address.split(":")
            numbers = (f"busnum={bus}", f"devnum={device}", "required=false")
            incus.run("profile", "device", "add", profile, DEVICE, "usb", *numbers, project=client.pod)
        client.address = address

    def _mark(self, memory: dict[str, Any], state: str) -> None:
        memory.update(state=state, changed=_now())

    def _say(self, text: str) -> None:
        print(f"Would do: {text}" if self.dry_run else text, flush=True)

    def _say_once(self, key: str, text: str) -> None:
        memory = self.state["clients"].setdefault(key, {"state": "new", "bad": 0})
        if memory.get("error") != text:
            memory["error"] = text
            self._say(text)


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def _until(seconds: int, pause: int = 2) -> Iterator[None]:
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        time.sleep(pause)
        yield


# For people


def table(config: Config) -> list[str]:
    """One line per client. What the VMs say now, plus what the watchdog knows."""
    reading, known = read(config), load().get("clients", {})
    lines = []
    for client in reading.clients:
        memory = known.get(client.key, {})
        if client.status != "Running":
            state = f"VM {client.status.lower()}"
        elif client.mac in (client.seen or ()):
            state = "healthy"
        elif client.seen is None:
            state = "VM not ready"
        else:
            state = memory["state"] if memory.get("state") in ("missing", "rebinding") else "not attached"
        since = f"since {memory['changed']}" if memory.get("state") == state else ""
        lines.append(f"{client.pod:<8} {client.name:<20} {client.mac:<18} {state:<13} {since}".rstrip())
    return lines
