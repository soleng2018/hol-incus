"""The watchdog against a made up server, with dongles that can be unplugged and VMs that see what they hold."""

import fcntl

import pytest

from lab import incus, locks, usb
from lab.errors import LabError

TRUNK, MANAGEMENT = "02:00:00:00:00:02", "02:00:00:00:00:01"
WIFI, WIRED, WIFI2, WIRED2 = (f"aa:bb:cc:dd:ee:0{number}" for number in (1, 3, 4, 6))
SPARE = "aa:bb:cc:dd:ee:77"
LAN, RADIO = "0bda:8153", "2357:012d"


class Server:
    def __init__(self):
        self.now = 1_000_000.0
        self.devices = {}  # Address -> (MAC, model, whether the server has a driver)
        self.vms = {
            (pod, name): {"status": "Running", "agent": True, "blind": False}
            for pod in ("pod1", "pod2")
            for name in ("win-wifi-1", "win-wired-1")
        }
        self.profiles = {}
        self.commands = []
        self.linger = 0  # Seconds that a VM still reports a dongle after it is gone
        self.leftovers = {}  # VM -> (MAC, until when)
        self.attached = []  # Every MAC that ever reached a VM
        self.plug("3:2", TRUNK, LAN)

    def plug(self, address, mac, model=LAN, driver=True):
        self.devices[address] = (mac, model, driver)

    def unplug(self, mac):
        self.devices = {address: device for address, device in self.devices.items() if device[0] != mac}

    def give(self, pod, name, address):
        self.profiles[pod, name] = address

    def inside(self, key):
        vm = self.vms[key]
        device = self.devices.get(self.profiles.get(key))
        macs = {"Lab-Mgmt": "10:66:6a:00:00:01", "Loopback": ""}
        leftover, until = self.leftovers.get(key, ("", 0))
        if self.now < until:  # Windows shows the next one only after that
            macs["Ethernet 2"] = leftover
        elif device and vm["status"] == "Running" and not vm["blind"]:
            macs["Ethernet 2"] = device[0].upper()
            self.attached.append(device[0])
        return {
            "processes": 90 if vm["agent"] else -1,
            "network": {name: {"hwaddr": mac} for name, mac in macs.items()},
        }

    def get(self, path):
        if path == "/1.0/resources":
            held = set(self.profiles.values())
            cards = [{"driver": "igc", "ports": [{"address": MANAGEMENT}]}]
            for address, (mac, _, driver) in self.devices.items():
                if driver and address not in held:
                    cards.append({"usb_address": address, "ports": [{"address": mac}]})
            devices = [
                dict(zip(("bus_address", "device_address"), map(int, address.split(":")), strict=True))
                | dict(zip(("vendor_id", "product_id"), model.split(":"), strict=True))
                for address, (_, model, _) in self.devices.items()
            ]
            return {"usb": {"devices": devices}, "network": {"cards": cards}}
        if path.startswith("/1.0/instances?recursion=2"):
            return [self.vm(key) for key in self.vms]
        name, _, pod = path.removeprefix("/1.0/instances/").partition("/state?project=")
        return self.inside((pod, name))

    def vm(self, key):
        address = self.profiles.get(key)
        device = {"type": "usb", **dict(zip(("busnum", "devnum"), address.split(":"), strict=True))} if address else {}
        status = self.vms[key]["status"]
        return {
            "project": key[0], "name": key[1], "status": status,
            "expanded_devices": {"root": {}, **({usb.DEVICE: device} if device else {})},
            "state": self.inside(key) if status == "Running" else None,
        }  # fmt: skip

    def run(self, *args, project, **_):
        self.commands.append((project, *args))
        if args[:2] == ("profile", "device"):
            key = project, args[3].removeprefix("lab:usb-")
            if args[2] == "remove":
                shown = self.inside(key)["network"].get("Ethernet 2")
                if shown and self.now >= self.leftovers.get(key, ("", 0))[1]:
                    self.leftovers[key] = shown["hwaddr"], self.now + self.linger
                del self.profiles[key]
            else:
                values = dict(word.split("=") for word in args[6:])
                assert key not in self.profiles and values["required"] == "false"
                self.profiles[key] = f"{values['busnum']}:{values['devnum']}"
            return
        key = project, args[1].removeprefix("lab:")
        self.vms[key].update({"start": {"status": "Running"}, "restart": self.vms[key].get("cure", {})}[args[0]])


@pytest.fixture
def server(monkeypatch, tmp_path):
    fake = Server()
    monkeypatch.setattr(incus, "get", fake.get)
    monkeypatch.setattr(incus, "run", fake.run)
    monkeypatch.setattr(usb.time, "time", lambda: fake.now)
    monkeypatch.setattr(usb.time, "monotonic", lambda: fake.now)
    monkeypatch.setattr(usb.time, "sleep", lambda seconds: setattr(fake, "now", fake.now + seconds))
    monkeypatch.setattr(usb, "STATE", tmp_path / "state/usb.json")
    monkeypatch.setattr(usb, "BOOT_ID", tmp_path / "boot_id")
    monkeypatch.setattr(locks, "LOCK_DIR", tmp_path / "locks")
    usb.BOOT_ID.write_text("first\n")
    return fake


@pytest.fixture
def lab(settings, server):
    """Two pods with their four dongles in place, and `tick` for one run of the watchdog."""
    settings["pod_template"]["clients"] = [
        client for client in settings["pod_template"]["clients"] if client["name"] in ("win-wifi-1", "win-wired-1")
    ]
    settings["usb_ids"] = [LAN, RADIO]
    settings["incus"]["trunk_mac"] = TRUNK
    settings["pods"][0]["usb_macs"] = {"win-wifi-1": WIFI, "win-wired-1": WIRED}
    settings["pods"][1]["usb_macs"] = {"win-wifi-1": WIFI2, "win-wired-1": WIRED2.upper()}
    places = {
        ("pod1", "win-wifi-1"): ("2:1", WIFI, RADIO, False),
        ("pod1", "win-wired-1"): ("2:2", WIRED, LAN, True),
        ("pod2", "win-wifi-1"): ("4:1", WIFI2, RADIO, False),
        ("pod2", "win-wired-1"): ("4:2", WIRED2, LAN, True),
    }
    for key, (address, *device) in places.items():
        server.plug(address, *device)
        server.give(*key, address)

    def tick(times=1, dry_run=False):
        for _ in range(times):
            usb.Watchdog(settings, dry_run).run()
            server.now += 15

    tick.settings = settings
    tick()
    server.commands.clear()
    return tick


def held(server):
    """Which dongle each VM really has."""
    return {f"{pod}/{name}": server.devices.get(address, ("",))[0] for (pod, name), address in server.profiles.items()}


OWN = {"pod1/win-wifi-1": WIFI, "pod1/win-wired-1": WIRED, "pod2/win-wifi-1": WIFI2, "pod2/win-wired-1": WIRED2}


def state(server, key):
    return usb.load()["clients"][key]["state"]


def test_healthy_lab_is_left_alone(lab, server, capsys):
    capsys.readouterr()
    lab(3)
    assert server.commands == [] and capsys.readouterr().out == ""
    assert held(server) == OWN


def replug(server):
    """Pod 1's hub: both dongles come back under other numbers."""
    server.unplug(WIFI)
    server.unplug(WIRED)
    server.plug("2:8", WIFI, RADIO, False)
    server.plug("2:9", WIRED)


def test_replugged_hub_recovers_in_time_without_touching_others(lab, server):
    """covers: AC-1"""
    replug(server)
    before = server.now
    lab(2)
    assert held(server) == OWN
    assert server.now - before <= 90
    assert {command[0] for command in server.commands} == {"pod1"}
    assert not any(command[1] in ("restart", "start") for command in server.commands)


def test_every_recovery_is_logged_with_its_time(lab, server, capsys):
    """Also for a dongle that had to be found by trying, which never counted as missing."""
    before = {key: client["changed"] for key, client in usb.load()["clients"].items()}
    usb_now = "2030-01-01T00:00:00+00:00"
    replug(server)
    capsys.readouterr()
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(usb, "_now", lambda: usb_now)
        lab(4)
    out = capsys.readouterr().out
    assert out.count("pod1/win-wifi-1: has its own dongle") == 1
    assert out.count("pod1/win-wired-1: has its own dongle") == 1
    changed = {key: client["changed"] for key, client in usb.load()["clients"].items()}
    assert changed == {**before, "pod1/win-wifi-1": usb_now, "pod1/win-wired-1": usb_now}


def test_one_bad_reading_is_not_enough(lab, server):
    replug(server)
    lab()
    assert server.commands == []


def test_only_profiles_are_changed(lab, server):
    replug(server)
    lab(2)
    assert all(command[1:3] == ("profile", "device") for command in server.commands)
    assert all(command[4].startswith("lab:usb-win-") for command in server.commands)


@pytest.mark.parametrize("other", [("pod1", "win-wired-1"), ("pod2", "win-wifi-1")], ids=["same pod", "other pod"])
def test_swapped_dongles_return_to_their_clients(other, lab, server):
    """covers: AC-2"""
    one = "pod1", "win-wifi-1"
    profiles = server.profiles
    profiles[one], profiles[other] = profiles[other], profiles[one]
    lab(4)
    assert held(server) == OWN


def test_missing_dongle_is_logged_once_and_the_rest_goes_on(lab, server, capsys):
    """covers: AC-4"""
    server.unplug(WIRED)
    capsys.readouterr()
    lab(40)  # Ten minutes
    out = capsys.readouterr().out.splitlines()
    assert out == ["pod1/win-wired-1: its dongle is missing"]
    assert state(server, "pod1/win-wired-1") == "missing"
    # Its old number could go to any device later.
    assert ("pod1", "win-wired-1") not in server.profiles
    assert {key: mac for key, mac in held(server).items() if key != "pod1/win-wired-1"} == {
        key: mac for key, mac in OWN.items() if key != "pod1/win-wired-1"
    }
    server.plug("2:30", WIRED)
    lab()
    assert held(server) == OWN and "has its own dongle" in capsys.readouterr().out


def test_spare_dongle_of_the_same_model_is_handed_back(lab, server):
    server.plug("2:4", SPARE, RADIO, False)
    server.unplug(WIFI)
    lab(3)
    assert "2:4" not in server.profiles.values()
    tries = sum("devnum=4" in command for command in server.commands)
    lab(5)
    assert sum("devnum=4" in command for command in server.commands) == tries == 1


def test_address_left_over_from_the_last_try_is_not_the_next_dongle(lab, server):
    """Seen on the real server: Windows reported the spare for 29 more seconds, so the right one was given up."""
    server.linger = 29
    server.unplug(WIFI2)
    server.plug("2:5", SPARE, RADIO, False)
    server.plug("3:16", WIFI2, RADIO, False)
    lab(2)
    assert server.profiles["pod2", "win-wifi-1"] == "3:16"
    assert state(server, "pod2/win-wifi-1") == "healthy"


def test_wired_dongle_of_another_client_is_not_borrowed(lab, server):
    """The server shows its MAC, so there is nothing to find out by trying."""
    server.unplug(WIFI)
    server.plug("5:5", SPARE, LAN)
    lab(4)
    assert SPARE not in server.attached


def test_dongle_found_while_trying_goes_straight_to_its_client(lab, server):
    """covers: AC-1. Pod 1 finds pod 2's dongle on the way, so pod 2 does not have to try the spare as well."""
    server.unplug(WIFI)
    server.unplug(WIFI2)
    server.plug("2:7", SPARE, RADIO, False)
    server.plug("2:8", WIFI2, RADIO, False)
    server.plug("2:9", WIFI, RADIO, False)
    lab(2)
    assert held(server) == OWN
    added = [command for command in server.commands if command[0] == "pod2" and command[3] == "add"]
    assert len(added) == 1 and "devnum=8" in added[0]


def test_unknown_dongle_gets_another_chance_after_five_minutes(lab, server):
    server.unplug(WIFI)
    server.plug("2:8", WIFI, RADIO, False)
    server.vms["pod1", "win-wifi-1"]["blind"] = True
    lab(2)
    server.vms["pod1", "win-wifi-1"]["blind"] = False
    lab(3)
    assert sum("devnum=8" in command for command in server.commands) == 1
    server.now += usb.RETRY_SECONDS
    lab()
    assert held(server) == OWN and state(server, "pod1/win-wifi-1") == "healthy"


def test_usb_device_that_is_no_lab_dongle_is_never_attached(lab, server):
    """On the first run nothing is known about the client's own model, so only usb_ids can tell it apart."""
    usb.STATE.unlink()
    server.unplug(WIFI)
    server.plug("2:8", SPARE, "046d:c31c", driver=False)
    lab(25)
    assert SPARE not in server.attached
    assert not any(command[3] == "add" for command in server.commands)


# Reset and restart


def test_locked_pod_is_skipped_and_repaired_afterwards(lab, server, capsys):
    """covers: AC-5"""
    replug(server)
    with locks.one_pod("pod1"):
        lab(4)
        assert server.commands == []
    lab(2)
    assert held(server) == OWN


def test_nothing_happens_during_apply(lab, server):
    replug(server)
    with locks.whole_lab():
        lab(3)
    assert server.commands == []


def test_server_is_not_even_asked_during_apply(lab, server, monkeypatch, capsys):
    """Asking a VM for its state while OpenTofu deletes it can make the delete fail."""
    asked, get = [], incus.get
    monkeypatch.setattr(incus, "get", lambda path: asked.append(path) or get(path))
    capsys.readouterr()
    with locks.whole_lab():
        lab()
        assert not capsys.readouterr().out
        lab(dry_run=True)
        assert "`apply` is running" in capsys.readouterr().out
    assert asked == []
    lab()
    assert asked


def test_apply_waits_until_the_watchdog_has_looked(lab, monkeypatch):
    seen, read = [], usb.read

    def reading(config):
        with open(locks.LOCK_DIR / "global.lock") as file:
            with pytest.raises(BlockingIOError):
                fcntl.flock(file, fcntl.LOCK_EX | fcntl.LOCK_NB)
            seen.append(True)
        return read(config)

    monkeypatch.setattr(usb, "read", reading)
    lab()
    assert seen


def test_dongle_is_not_taken_out_of_a_locked_pod(lab, server):
    profiles = server.profiles
    one, other = ("pod1", "win-wifi-1"), ("pod2", "win-wifi-1")
    profiles[one], profiles[other] = profiles[other], profiles[one]
    with locks.one_pod("pod2"):
        lab(3)
        assert profiles[other] == "2:1"
    lab(3)
    assert held(server) == OWN


def test_server_restart_starts_every_client_with_its_own_dongle(lab, server):
    """covers: AC-3. All numbers are dealt again, so pod 1 would hold pod 2's dongles, or the trunk."""
    server.devices = {}
    server.plug("2:1", TRUNK)
    server.plug("2:2", WIRED2)
    server.plug("4:2", WIRED)
    server.plug("4:1", WIFI, RADIO, False)
    server.plug("3:2", WIFI2, RADIO, False)
    for vm in server.vms.values():
        vm["status"] = "Stopped"
    server.attached.clear()
    usb.BOOT_ID.write_text("second\n")
    lab()
    assert {vm["status"] for vm in server.vms.values()} == {"Running"}
    assert server.attached == [] and server.profiles == {}
    lab(4)
    assert held(server) == OWN and TRUNK not in server.attached


def test_restart_of_mgmt_alone_disturbs_nobody(lab, server):
    usb.BOOT_ID.write_text("second\n")
    lab(3)
    assert server.commands == [] and held(server) == OWN


def test_stopped_client_stays_off(lab, server):
    server.vms["pod1", "win-wifi-1"]["status"] = "Stopped"
    lab(3)
    assert server.commands == []


def test_vm_without_agent_is_given_time(lab, server):
    server.vms["pod1", "win-wifi-1"]["agent"] = False
    lab(5)
    assert server.commands == []


def restart_server(server):
    for vm in server.vms.values():
        vm["status"] = "Stopped"
    usb.BOOT_ID.write_text("second\n")


def test_client_that_failed_to_start_is_started_again(lab, server, monkeypatch):
    """covers: AC-3"""
    failures = [LabError("server is busy")]

    def run(*args, project, **options):
        if (project, *args) == ("pod1", "start", "lab:win-wifi-1") and failures:
            raise failures.pop()
        server.run(*args, project=project, **options)

    monkeypatch.setattr(incus, "run", run)
    restart_server(server)
    lab()
    stopped = [key for key, vm in server.vms.items() if vm["status"] == "Stopped"]
    assert stopped == [("pod1", "win-wifi-1")]
    lab(4)
    assert server.vms["pod1", "win-wifi-1"]["status"] == "Running" and held(server) == OWN


def test_locked_pod_is_started_after_a_server_restart_once_it_is_free(lab, server):
    """covers: AC-3, AC-5"""
    restart_server(server)
    with locks.one_pod("pod1"):
        lab(2)
        assert {key[0] for key, vm in server.vms.items() if vm["status"] == "Stopped"} == {"pod1"}
    lab(4)
    assert {vm["status"] for vm in server.vms.values()} == {"Running"} and held(server) == OWN


def test_dry_run_after_a_server_restart_starts_nothing(lab, server, capsys):
    restart_server(server)
    capsys.readouterr()
    lab(dry_run=True)
    out = capsys.readouterr().out.splitlines()
    assert out == [f"Would do: {key}: started after a server restart" for key in OWN]
    assert server.commands == []
    # The real run afterwards still knows that it has to start them.
    lab()
    assert {vm["status"] for vm in server.vms.values()} == {"Running"}


def test_client_that_does_not_exist_yet_is_no_problem(lab, server):
    del server.vms["pod2", "win-wifi-1"], server.profiles["pod2", "win-wifi-1"]
    replug(server)
    lab(2)
    assert held(server)["pod1/win-wifi-1"] == WIFI
    assert {command[0] for command in server.commands} == {"pod1"}
    assert usb.table(lab.settings)[2].endswith("VM not created")


# A VM that does not see its dongle


def test_vm_is_restarted_only_once(lab, server, capsys):
    replug(server)
    server.vms["pod1", "win-wired-1"]["blind"] = True
    lab(30)
    restarts = [command for command in server.commands if command[1] == "restart"]
    assert restarts == [("pod1", "restart", "lab:win-wired-1")]
    assert state(server, "pod1/win-wired-1") == "missing"
    assert held(server) == OWN  # Right dongle, so it stays


def test_restart_that_helps(lab, server):
    replug(server)
    server.vms["pod1", "win-wired-1"].update(blind=True, cure={"blind": False})
    lab(12)
    assert state(server, "pod1/win-wired-1") == "healthy"


# The trunk adapter


def test_trunk_never_reaches_a_vm(lab, server):
    """covers: AC-7. It is the same model as the wired dongles."""
    server.unplug(WIRED)
    lab(25)
    assert TRUNK not in server.attached


@pytest.mark.parametrize("driver", [False, True], ids=["not visible", "visible"])
def test_nothing_is_attached_while_the_trunk_is_away(driver, lab, server, capsys):
    """covers: AC-7"""
    server.unplug(TRUNK)
    server.unplug(WIFI)
    server.plug("2:8", WIFI, RADIO, driver)
    lab(4)
    assert not any(command[3] == "add" for command in server.commands)
    assert capsys.readouterr().out.count("trunk adapter is not visible") == 1
    server.plug("3:9", TRUNK)
    lab(2)
    assert held(server) == OWN and TRUNK not in server.attached


def test_unknown_trunk_is_not_tried_as_a_dongle(lab, server):
    """covers: AC-7. Plugged in, but the server has not loaded its driver yet."""
    server.unplug(TRUNK)
    server.plug("3:9", TRUNK, LAN, driver=False)
    server.unplug(WIRED)
    lab(5)
    assert TRUNK not in server.attached


def test_trunk_that_got_a_clients_number_is_taken_away_at_once(lab, server):
    """covers: AC-7"""
    server.unplug(TRUNK)
    server.unplug(WIRED)
    server.plug("2:2", TRUNK)
    lab()
    assert "2:2" not in server.profiles.values()


def test_built_in_trunk_does_not_get_in_the_way(lab, server, monkeypatch):
    lab.settings["incus"]["trunk_mac"] = MANAGEMENT
    replug(server)
    lab(2)
    assert held(server) == OWN


def test_attaching_the_trunk_is_refused_whatever_the_reason(lab, server):
    watchdog = usb.Watchdog(lab.settings)
    watchdog.reading = usb.read(lab.settings)
    with pytest.raises(LabError, match="trunk"):
        watchdog._point(watchdog.reading.clients[0], "3:2")
    assert server.commands == []


# For people


def test_dry_run_changes_nothing_and_says_what_it_would_do(lab, server, capsys):
    replug(server)
    lab()
    before = usb.STATE.read_text()
    lab(dry_run=True)
    assert "Would do: pod1/win-wired-1: attaching its dongle, now at 2:9" in capsys.readouterr().out
    assert server.commands == [] and usb.STATE.read_text() == before


def test_dry_run_names_the_dongles_it_would_try(lab, server, capsys):
    server.unplug(WIFI)
    server.plug("2:8", WIFI, RADIO, False)
    capsys.readouterr()
    lab(dry_run=True)
    assert capsys.readouterr().out == (
        "Would do: pod1/win-wifi-1: trying the unknown dongles at 2:8 until one is its own\n"
    )
    assert server.commands == []


def test_one_broken_vm_does_not_stop_the_others(lab, server, monkeypatch, capsys):
    replug(server)

    def run(*args, project, **options):
        if args[3].endswith("win-wifi-1"):
            raise LabError("profile is broken")
        server.run(*args, project=project, **options)

    monkeypatch.setattr(incus, "run", run)
    lab(4)
    assert held(server)["pod1/win-wired-1"] == WIRED
    assert capsys.readouterr().out.count("profile is broken") == 1


def test_damaged_memory_is_started_again(lab, server):
    usb.STATE.write_text("{half")
    lab()
    assert state(server, "pod1/win-wifi-1") == "healthy"


def test_table_tells_the_live_state(lab, server):
    server.unplug(WIRED)
    server.vms["pod2", "win-wifi-1"]["status"] = "Stopped"
    server.vms["pod2", "win-wired-1"]["agent"] = False
    lab(3)
    states = [line.split(maxsplit=3)[3].split(" since")[0].strip() for line in usb.table(lab.settings)]
    assert states == ["healthy", "missing", "VM stopped", "VM not ready"]


def test_table_tells_since_when_a_dongle_is_missing(lab, server, monkeypatch):
    """covers: AC-4"""
    monkeypatch.setattr(usb, "_now", lambda: "2030-01-01T00:00:00+00:00")
    server.unplug(WIRED)
    lab(3)
    assert usb.table(lab.settings)[1].split()[-3:] == ["missing", "since", "2030-01-01T00:00:00+00:00"]


def test_vm_that_is_being_made_or_deleted_does_not_stop_the_watchdog(lab, server, monkeypatch):
    """The server then lists it without its devices."""
    whole = server.vm

    def partly(key):
        vm = whole(key)
        return {name: vm[name] for name in ("project", "name", "status")} if key[1] == "win-wired-1" else vm

    monkeypatch.setattr(server, "vm", partly)
    clients = {client.key: client for client in usb.read(lab.settings).clients}
    assert clients["pod1/win-wired-1"].address == ""
    assert clients["pod1/win-wifi-1"].address
