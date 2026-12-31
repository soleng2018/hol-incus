"""Clean states against a made up server, stopped after every single command (spec 0009)."""

import base64
import fcntl

import pytest

from lab import golden, incus, locks, opnsense, tofu, usb
from lab.errors import LabError


class Crash(BaseException):
    """labctl was killed."""


class Server:
    """One pod. The content of a VM is a set of words."""

    def __init__(self, names):
        self.live = {name: {"config-1"} for name in names}
        self.saved = {name: {} for name in names}
        self.status = dict.fromkeys(names, "Running")
        self.commands = []
        self.crash_at = None

    def get(self, path):
        if path.startswith("/1.0/instances?"):
            return [{"project": "pod1", "name": name, "status": status} for name, status in self.status.items()]
        name = path.removeprefix("/1.0/instances/").split("/")[0].split("?")[0]
        if "/snapshots" in path:
            return [f"/1.0/instances/{name}/snapshots/{snapshot}?project=pod1" for snapshot in self.saved[name]]
        return {"status": self.status[name]}

    def run(self, *args, project, **_):
        self._step(args)
        if args[0] == "snapshot":
            name, saved = args[2].removeprefix("lab:"), self.saved[args[2].removeprefix("lab:")]
            assert self.status[name] == "Stopped" or args[1] in ("delete", "rename")
            if args[1] == "create":
                assert args[3] not in saved
                saved[args[3]] = set(self.live[name])
            elif args[1] == "delete":
                del saved[args[3]]
            elif args[1] == "rename":
                assert args[4] not in saved
                saved[args[4]] = saved.pop(args[3])
            else:
                self.live[name] = set(saved[args[3]])
            assert saved, "no clean state left"
            return
        name = args[1].removeprefix("lab:")
        wanted = "Running" if args[0] == "start" else "Stopped"
        assert self.status[name] != wanted
        self.status[name] = wanted

    def execute(self, name, *command, project, **_):
        self._step(command)
        assert self.status[name] == "Running"
        self.live[name] -= {"lease"}

    def _step(self, args):
        if len(self.commands) == self.crash_at:
            raise Crash
        self.commands.append(args)


@pytest.fixture
def server(settings, monkeypatch, tmp_path):
    fake = Server(["opnsense", *(client["name"] for client in settings["pod_template"]["clients"])])
    monkeypatch.setattr(incus, "get", fake.get)
    monkeypatch.setattr(incus, "run", fake.run)
    monkeypatch.setattr(incus, "execute", fake.execute)
    monkeypatch.setattr(golden, "UNFINISHED", tmp_path / "refresh")
    monkeypatch.setattr(locks, "LOCK_DIR", tmp_path / "locks")
    monkeypatch.setattr(golden, "answers_rdp", lambda _: True)
    monkeypatch.setattr(golden.time, "sleep", lambda _: None)
    fake.wanted = "config-1"

    def configure(_config, _pod, _base, dry_run=False):
        assert fake.status["opnsense"] == "Running"
        live = fake.live["opnsense"]
        changes = [] if fake.wanted in live and "broken rule" not in live else [f"set {fake.wanted}"]
        if changes and not dry_run:
            live -= {"config-1", "config-2", "broken rule"}
            live.add(fake.wanted)
            fake._step(("configure",))
        return changes

    monkeypatch.setattr(opnsense, "configure", configure)
    return fake


@pytest.fixture
def apply(settings, server, tmp_path):
    def apply():
        """What the command does after OpenTofu."""
        golden.resume(["pod1"])
        changes = golden.firewall(settings, settings["pods"][0], tmp_path)
        saved = [
            client["name"]
            for client in settings["pod_template"]["clients"]
            if golden.client(settings, settings["pods"][0], client)
        ]
        return changes, saved

    return apply


def test_first_clean_state_has_no_leases_and_a_second_apply_does_nothing(server, apply):
    """covers: AC-6"""
    server.live["opnsense"].add("lease")
    _, saved = apply()
    assert set(saved) == set(server.status) - {"opnsense"}
    assert all(set(snapshots) == {"golden"} for snapshots in server.saved.values())
    assert server.saved["opnsense"]["golden"] == {"config-1"}
    assert set(server.status.values()) == {"Running"}
    server.commands.clear()
    assert apply() == ([], []) and server.commands == []


def test_a_refresh_saves_the_change_and_nothing_of_the_student(server, apply):
    """covers: AC-5"""
    apply()
    server.live["opnsense"] |= {"student rule", "lease"}
    server.wanted = "config-2"
    assert apply()[0] == ["set config-2", "clean state saved"]
    assert server.saved["opnsense"] == {"golden": {"config-2"}} and server.live["opnsense"] == {"config-2"}


def test_only_a_students_changes_do_not_replace_the_clean_state(server, apply):
    apply()
    server.live["opnsense"].add("broken rule")
    server.commands.clear()
    assert "returned to its clean state" in apply()[0][0]
    assert server.live["opnsense"] == {"config-1"} and not any("create" in command for command in server.commands)
    assert apply() == ([], [])


def test_killed_at_any_point_the_next_apply_recovers(server, apply):
    """covers: AC-4"""
    apply()
    server.commands.clear()
    for crash_at in range(100):
        server.live["opnsense"] = set(server.saved["opnsense"]["golden"]) | {"student rule"}
        server.wanted = "config-2" if server.wanted == "config-1" else "config-1"
        server.commands.clear()
        server.crash_at = crash_at
        try:
            apply()
            break  # It got through without a crash
        except Crash:
            pass
        server.crash_at = None
        server.live["opnsense"].add("student rule")
        apply()
        assert server.saved["opnsense"] == {"golden": {server.wanted}}, f"killed at command {crash_at}"
        assert server.status["opnsense"] == "Running"
        server.commands.clear()
        assert apply() == ([], []) and server.commands == []
    assert crash_at > 8


def test_a_reset_after_a_killed_refresh_still_works_and_the_change_is_not_lost(settings, server, apply):
    apply()
    server.wanted, server.crash_at = "config-2", len(server.commands) + 5
    with pytest.raises(Crash):
        apply()
    server.crash_at = None
    assert [str(vm) for vm in golden.reset(settings, "pod1")] == ["pod1/opnsense"]
    assert server.live["opnsense"] <= {"config-1", "config-2"}
    apply()
    assert server.saved["opnsense"] == {"golden": {"config-2"}}


def test_reset_cleans_every_vm_and_starts_the_firewall_first(settings, server, apply):
    """covers: AC-1"""
    apply()
    for content in server.live.values():
        content.add("student file")
    server.status["win-wifi-1"] = "Stopped"
    server.commands.clear()
    assert golden.reset(settings, "pod1") == []
    assert all(content == {"config-1"} for content in server.live.values())
    starts = [command[1] for command in server.commands if command[0] == "start"]
    assert starts[0] == "lab:opnsense" and len(starts) == len(server.status)
    assert ("stop", "lab:opnsense", "--force") in server.commands


def test_no_vm_starts_while_another_gives_its_disk_back(settings, server, monkeypatch, apply):
    """A new VM could get the number of that disk, and Incus would wait 5 minutes for it."""
    apply()
    real, wrong = server.run, []

    def run(*args, **options):
        starting = args[0] == "start"
        if starting or args[0] == "stop" or args[:2] == ("snapshot", "restore"):
            with open(locks.LOCK_DIR / "disks.lock", "a") as file:
                try:
                    # A stop or a restore must keep starts away, a start must keep everything away.
                    fcntl.flock(file, (fcntl.LOCK_SH if starting else fcntl.LOCK_EX) | fcntl.LOCK_NB)
                    wrong.append(args)
                except BlockingIOError:
                    pass
        return real(*args, **options)

    monkeypatch.setattr(incus, "run", run)
    golden.reset(settings, "pod1")
    assert wrong == []


@pytest.mark.parametrize("stopped", [True, False])
def test_a_busy_disk_only_matters_if_the_vm_still_runs(settings, server, monkeypatch, apply, stopped):
    apply()
    real = server.run

    def run(*args, **options):
        if args[0] == "stop" and args[1] == "lab:opnsense":
            if stopped:
                real(*args, **options)
            raise LabError("Failed to deactivate zvol after 5m0s")
        return real(*args, **options)

    monkeypatch.setattr(incus, "run", run)
    if stopped:
        golden.reset(settings, "pod1")
        assert set(server.status.values()) == {"Running"}
    else:
        with pytest.raises(LabError, match="deactivate zvol"):
            golden.reset(settings, "pod1")


def test_reset_touches_nothing_if_one_clean_state_is_missing(settings, server, apply):
    apply()
    del server.saved["win-wifi-1"]["golden"]
    server.commands.clear()
    with pytest.raises(LabError, match="no clean state of pod1/win-wifi-1"):
        golden.reset(settings, "pod1")
    assert server.commands == []


def test_a_client_that_fails_its_check_is_not_saved(settings, server, monkeypatch):
    clock = iter(range(0, 10_000, 100))
    monkeypatch.setattr(golden.time, "monotonic", lambda: next(clock))

    restarts = []

    def execute(*command, **_):
        script = base64.b64decode(command[-1]).decode("utf-16-le")
        if "ready.txt" not in script:
            assert "'Disabled 10.250.1.11'" in script
            raise LabError("FAIL: management NIC has a default route")

    monkeypatch.setattr(incus, "run", lambda *args, **_: restarts.append(args[0]))

    monkeypatch.setattr(incus, "execute", execute)
    with pytest.raises(LabError, match="has a default route"):
        golden.client(settings, settings["pods"][0], settings["pod_template"]["clients"][0])
    assert not any(server.saved.values()) and restarts == ["restart"]


def test_ready_needs_every_uplink_and_every_own_dongle(settings, server, monkeypatch):
    uplinks = settings["pod_template"]["opnsense"]["uplinks"]
    rows = [
        {"ifaceName": f"vtnet{number}:{uplink['ip'].split('/')[0]}", "nbrState": "Full/DR"}
        for number, uplink in enumerate(uplinks, 1)
    ]
    api = type("Api", (), {"post": lambda *_: {"rows": rows}})()
    monkeypatch.setattr(opnsense, "connect", lambda *_: api)
    clients = [usb.Client("pod1", "win-wifi-1", "aa", seen={"aa"}), usb.Client("pod2", "win-wifi-1", "bb")]
    monkeypatch.setattr(usb, "read", lambda _: usb.Reading(clients, {}, set(), {}, None))
    assert golden.not_ready(settings, "pod1") == []
    rows[0]["nbrState"], clients[0].seen = "Init/DROther", {"cc"}
    problems = golden.not_ready(settings, "pod1")
    assert problems == [f"OSPF is not Full on {uplinks[0]['name']}", "win-wifi-1: does not have its own dongle"]


@pytest.mark.parametrize(
    ("after", "unknown", "found"),
    [
        ({"config": {"limits.cpu": "4"}, "running": True}, {}, [("pod1", "win-wifi-1")]),
        ({"config": {"limits.cpu": "2"}, "running": True}, {}, []),
        ({"config": {"limits.cpu": "2"}, "running": False, "status": None}, {"status": True}, []),
    ],
)
def test_only_other_settings_count_as_a_changed_vm(after, unknown, found):
    before = {"name": "win-wifi-1", "project": "pod1", "config": {"limits.cpu": "2"}, "running": False}
    change = {"actions": ["update"], "before": before, "after": after, "after_unknown": unknown}
    assert tofu.changed_vms([{"type": "incus_instance", "change": change}]) == found
