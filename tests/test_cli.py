import subprocess
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from lab import certs, cli, cloudflare, golden, hook, images, incus, locks, opnsense, selftest, tofu, usb
from lab.cli import EXIT_FAILED, EXIT_NO_TIME, build_parser, main, usb_check
from lab.errors import LabError

ROOT = Path(__file__).parent.parent


def vm(actions, name="win-wifi-1", kind="incus_instance"):
    before = None if actions == ["create"] else {"name": name, "project": "pod2", "password": "hunter2"}
    return {"address": f"{kind}.{name}", "type": kind, "change": {"actions": actions, "before": before}}


@pytest.fixture
def lab(settings, write, server, monkeypatch, tmp_path):
    """Runs labctl on a good config, with OpenTofu replaced by a list of planned changes."""

    class Lab:
        changes = []
        applied = 0
        config = write(settings)
        missing = []
        built = []

        def run(self, *argv):
            return main([*argv, "-c", str(self.config)])

    lab = Lab()
    monkeypatch.setattr(locks, "LOCK_DIR", tmp_path / "locks")
    everything = [
        images.Image("linux-golden-1", print, kind="linux"),
        images.Image("opnsense-golden-2", print, kind="opnsense"),
    ]
    monkeypatch.setattr(certs, "problems", lambda *_: [])
    monkeypatch.setattr(certs, "ensure", lambda *_: lab.built.append("certificates"))
    monkeypatch.setattr(images, "wanted", lambda *_: everything)
    monkeypatch.setattr(images, "missing", lambda _: lab.missing)
    monkeypatch.setattr(images, "build", lambda wanted: lab.built.extend(image.alias for image in wanted))
    lab.missing, lab.built, lab.firewalls = [], [], []
    monkeypatch.setattr(golden, "UNFINISHED", tmp_path / "refresh")
    monkeypatch.setattr(golden, "resume", lambda _: [])
    monkeypatch.setattr(golden, "client", lambda *_: False)
    monkeypatch.setattr(golden, "firewall", lambda _, pod, base: lab.firewalls.append((pod["id"], False)) or [])
    monkeypatch.setattr(
        opnsense, "configure", lambda _, pod, *rest, dry_run: lab.firewalls.append((pod["id"], dry_run)) or []
    )
    lab.clouds = []
    monkeypatch.setattr(hook, "switch", lambda *_: None)
    monkeypatch.setattr(cloudflare, "check", lambda *_: None)
    monkeypatch.setattr(cloudflare, "links", lambda _: [(1, "opnsense", "https://dev-pod1-fw.example.com")])
    monkeypatch.setattr(
        cloudflare, "apply", lambda _, only, dry_run: lab.clouds.append((only, dry_run, list(lab.firewalls)))
    )
    monkeypatch.setattr(tofu, "plan", lambda *_: lab.changes)
    monkeypatch.setattr(tofu, "apply", lambda *_: setattr(lab, "applied", lab.applied + 1))
    return lab


def test_help_lists_every_command():
    # Runs the real executable from another folder, as it will be on mgmt.
    result = subprocess.run([ROOT / "labctl", "--help"], capture_output=True, text=True, cwd="/")
    assert result.returncode == 0
    for name in ("apply", "reset", "status", "validate", "usb list"):
        assert name in result.stdout


@pytest.mark.parametrize(
    "argv",
    [
        [],
        ["usb"],
        ["nonsense"],
        ["reset"],
        ["reset", "--all", "--pod", "pod1"],
        ["reset", "--all", "--by", "2027-01-04T18:25:00"],
        ["apply", "--full-rebuild"],
    ],
)
def test_bad_usage_is_rejected(argv):
    with pytest.raises(SystemExit) as error:
        main(argv)
    assert error.value.code == 2


def test_validate(lab, capsys):
    assert lab.run("validate") == 0
    assert "is valid" in capsys.readouterr().out


def test_bad_config_stops_apply_before_opentofu(lab, capsys):
    lab.config.write_text(lab.config.read_text().replace("- 101", "- 201"))
    assert lab.run("apply") == EXIT_FAILED
    assert "VLAN 201 is used twice" in capsys.readouterr().err
    assert lab.applied == 0


def test_dry_run_applies_nothing(lab, capsys):
    lab.changes = [vm(["create"], "new"), vm(["delete"])]
    lab.run("apply", "--dry-run")
    out = capsys.readouterr().out
    assert "incus_instance.new will be created" in out and "nothing was changed" in out
    assert lab.applied == 0


@pytest.mark.parametrize("actions", [["delete"], ["delete", "create"], ["create", "delete"]])
def test_losing_a_vm_needs_confirm(actions, lab, capsys):
    lab.changes = [vm(actions)]
    assert lab.run("apply") == EXIT_FAILED
    result = capsys.readouterr()
    assert "pod2/win-wifi-1" in result.out and "--confirm" in result.err
    assert "hunter2" not in result.out + result.err
    assert lab.applied == 0
    lab.run("apply", "--confirm")
    assert lab.applied == 1


STUCK = "Failed to remove '/pool/virtual-machines/pod2_opnsense': remove /pool: directory not empty"


@pytest.fixture
def stuck(lab, monkeypatch):
    """OpenTofu fails with each of `errors` in turn, and each plan is the next one of `plans`."""

    class Stuck:
        errors, plans, planned, applied, made = [STUCK], [], [], 0, []

    def plan(*args):
        stuck.planned.append(args)
        return stuck.plans[min(len(stuck.planned), len(stuck.plans)) - 1]

    def apply(*_):
        stuck.applied += 1
        if stuck.errors:
            raise LabError(stuck.errors.pop(0))

    stuck = Stuck()
    monkeypatch.setattr(cli.time, "sleep", lambda _: None)
    monkeypatch.setattr(cli, "_made", lambda: stuck.made.pop(0))
    monkeypatch.setattr(tofu, "plan", plan)
    monkeypatch.setattr(tofu, "apply", apply)
    return stuck


def test_stuck_delete_is_planned_and_tried_again(lab, stuck, capsys):
    stuck.plans = [[vm(["delete"]), vm(["delete"], "opnsense")], [vm(["delete"], "opnsense")]]
    assert lab.run("apply", "--confirm") == 0
    assert (len(stuck.planned), stuck.applied) == (2, 2)
    assert "Trying again" in capsys.readouterr().out
    assert lab.clouds  # And the rest of `apply` still runs


def test_stuck_delete_is_not_tried_for_ever(lab, stuck, capsys):
    stuck.plans, stuck.errors = [[vm(["delete"])]], [STUCK] * 9
    assert lab.run("apply", "--confirm") == EXIT_FAILED
    assert stuck.applied == cli.DELETE_TRIES
    assert "directory not empty" in capsys.readouterr().err


def test_other_failures_are_not_tried_again(lab, stuck):
    stuck.plans, stuck.errors = [[vm(["delete"])]], ["Instance is busy"]
    assert lab.run("apply", "--confirm") == EXIT_FAILED
    assert (len(stuck.planned), stuck.applied) == (1, 1)


def test_trying_again_never_deletes_a_vm_that_was_not_confirmed(lab, stuck, capsys):
    stuck.plans = [[vm(["delete"])], [vm(["delete"]), vm(["delete"], "win-wired-1")]]
    assert lab.run("apply", "--confirm") == EXIT_FAILED
    assert stuck.applied == 1
    assert "would also delete pod2/win-wired-1" in capsys.readouterr().err


def test_full_rebuild_does_not_replace_a_new_vm_once_more(lab, stuck):
    firewall, done, waiting = (
        f'module.pod["2"].incus_instance.{name}'
        for name in ("firewall", 'client["win-wifi-1"]', 'client["win-wired-1"]')
    )
    changes = [
        vm(["delete", "create"], name) | {"address": address}
        for name, address in (("opnsense", firewall), ("win-wifi-1", done), ("win-wired-1", waiting))
    ]
    stuck.plans = [changes, changes[::2]]
    old = {"pod2/opnsense": "1", "pod2/win-wifi-1": "1", "pod2/win-wired-1": "1"}
    stuck.made = [old, old | {"pod2/win-wifi-1": "2"}]
    assert lab.run("apply", "--pod", "pod2", "--full-rebuild", "--confirm") == 0
    assert set(stuck.planned[1][-1]) == {firewall, waiting}


def test_other_changes_need_no_confirm(lab):
    lab.changes = [vm(["update"]), vm(["create"]), vm(["delete"], kind="incus_profile")]
    lab.run("apply")
    assert lab.applied == 1


def test_pod_and_full_rebuild_reach_opentofu(lab, monkeypatch):
    calls = []
    monkeypatch.setattr(tofu, "plan", lambda *args: calls.append(args) or [])
    lab.run("apply", "--pod", "pod2", "--full-rebuild", "--confirm")
    *_, names, only, replace = calls[0]
    assert names == {"linux": "linux-golden-1", "opnsense": "opnsense-golden-2"} and only == "2"
    assert replace[0] == 'module.pod["2"].incus_instance.firewall'
    assert 'module.pod["2"].incus_instance.client["win-wired-1"]' in replace and len(replace) == 4


def test_apply_builds_only_missing_images_after_the_certificates(lab):
    lab.missing = [images.Image("opnsense-golden-2", print)]
    lab.run("apply")
    assert lab.built == ["certificates", "opnsense-golden-2"]


def test_rebuild_images_builds_all(lab):
    lab.run("apply", "--rebuild-images")
    assert lab.built == ["certificates", "linux-golden-1", "opnsense-golden-2"]


def test_dry_run_names_new_images_and_builds_nothing(lab, capsys):
    lab.missing = [images.Image("opnsense-golden-2", print)]
    lab.run("apply", "--dry-run")
    assert "opnsense-golden-2 will be built" in capsys.readouterr().out
    assert lab.built == []


def test_apply_configures_only_firewalls_that_exist(lab, capsys):
    # The made up server has a firewall in pod1 only.
    assert lab.run("apply") == 0
    assert lab.firewalls == [(1, False)]
    lab.run("apply", "--dry-run")
    assert lab.firewalls[1:] == [(1, True)]
    assert "pod2: the new firewall will be configured" in capsys.readouterr().out


def test_dry_run_does_not_wait_for_a_firewall_that_is_off(lab, server, capsys, monkeypatch):
    vms = [{"project": "pod1", "name": "opnsense", "status": "Stopped"}]
    real = incus.get
    monkeypatch.setattr(incus, "get", lambda path: vms if path.startswith("/1.0/instances?") else real(path))
    assert lab.run("apply", "--dry-run", "--pod", "pod1") == 0
    assert lab.firewalls == []
    assert "pod1: the firewall is off" in capsys.readouterr().out


def test_one_failing_firewall_does_not_stop_the_others(lab, server, capsys, monkeypatch):
    server["/1.0/instances?recursion=1&all-projects=true"] += [
        {"project": "pod2", "name": "opnsense", "status": "Running"}
    ]
    done = []

    def configure(_, pod, *rest):
        if pod["id"] == 1:
            raise LabError("no answer")
        done.append(pod["id"])
        return ["RADIUS user guest: added"]

    monkeypatch.setattr(golden, "firewall", configure)
    assert lab.run("apply") == EXIT_FAILED
    result = capsys.readouterr()
    assert done == [2] and "pod2: firewall RADIUS user guest: added" in result.out
    assert "pod1: no answer" in result.err


def test_remote_access_comes_after_the_pods_even_if_one_failed(lab, capsys, monkeypatch):
    def fail(*_):
        lab.firewalls.append("failed")
        raise LabError("no answer")

    monkeypatch.setattr(golden, "firewall", fail)
    assert lab.run("apply") == EXIT_FAILED
    assert lab.clouds == [(None, False, ["failed"])]
    lab.run("apply", "--dry-run", "--pod", "pod2")
    assert lab.clouds[1][:2] == (2, True)


def test_wrong_cloudflare_setting_stops_before_anything_is_changed(lab, capsys, monkeypatch):
    def fail(error):
        def check(*_):
            raise error

        monkeypatch.setattr(cloudflare, "check", check)

    fail(LabError("the token sees no zone"))
    assert lab.run("apply") == EXIT_FAILED
    assert lab.applied == 0 and lab.built == [] and lab.clouds == []
    # An outage is no reason to leave the pods as they are.
    fail(cloudflare.Unreachable("Cloudflare zones: answered 503"))
    assert lab.run("apply") == 0
    assert lab.applied == 1 and len(lab.clouds) == 1
    assert "Warning: Cloudflare zones: answered 503" in capsys.readouterr().err


def test_pod_option_configures_only_that_firewall(lab, server):
    server["/1.0/instances?recursion=1&all-projects=true"] += [
        {"project": "pod2", "name": "opnsense", "status": "Running"}
    ]
    lab.run("apply", "--pod", "pod2")
    assert lab.firewalls == [(2, False)]


def test_bad_certificates_stop_apply_before_anything_is_built(lab, capsys, monkeypatch):
    monkeypatch.setattr(certs, "problems", lambda *_: ["ca_cert is missing"])
    assert lab.run("apply") == EXIT_FAILED
    assert "ca_cert is missing" in capsys.readouterr().err
    assert lab.built == [] and lab.applied == 0


def test_unknown_pod_is_refused(lab, capsys):
    assert lab.run("reset", "--pod", "pod9") == EXIT_FAILED
    assert "Known pods: pod1, pod2" in capsys.readouterr().err


@pytest.mark.parametrize(("minutes", "code"), [(5, EXIT_NO_TIME), (7, 0)])
def test_reset_needs_six_minutes(minutes, code, lab, monkeypatch):
    done = []
    monkeypatch.setattr(golden, "reset", lambda _, pod: done.append(pod) or [])
    monkeypatch.setattr(golden, "wait_until_ready", lambda *_: None)
    by = datetime.now(UTC) + timedelta(minutes=minutes)
    assert lab.run("reset", "--pod", "pod1", "--by", by.isoformat()) == code
    assert done == ([] if code else ["pod1"])


def test_reset_frees_the_pod_for_the_watchdog_before_it_waits(lab, monkeypatch, capsys):
    """The watchdog skips a locked pod, and the pod is not ready before it gave the dongles back."""
    free = []

    def look(*_):
        with locks.free_pod("pod1") as got_it:
            free.append(got_it)
        return []

    monkeypatch.setattr(golden, "reset", look)
    monkeypatch.setattr(golden, "wait_until_ready", look)
    assert lab.run("reset", "--pod", "pod1") == 0
    assert free == [False, True]
    assert "pod1: ready after" in capsys.readouterr().out


def test_one_failing_reset_does_not_stop_the_others(lab, monkeypatch, capsys):
    def reset(_, pod):
        if pod == "pod1":
            raise LabError("no clean state")
        return []

    monkeypatch.setattr(golden, "reset", reset)
    monkeypatch.setattr(golden, "wait_until_ready", lambda *_: None)
    assert lab.run("reset", "--all") == EXIT_FAILED
    result = capsys.readouterr()
    assert "pod2: ready" in result.out and "no clean state" in result.err


def test_usb_check_uses_the_config_and_the_dry_run_switch(lab, monkeypatch):
    calls = []
    monkeypatch.setattr(usb.Watchdog, "run", lambda self: calls.append((self.config["usb_ids"], self.dry_run)))
    assert lab.run("usb", "check", "--dry-run") == 0 and lab.run("usb", "check") == 0
    assert [dry_run for _, dry_run in calls] == [True, False]


def test_usb_list_shows_one_line_per_client(lab, monkeypatch, capsys):
    monkeypatch.setattr(usb, "table", lambda _: ["pod1 win-wifi-1 healthy", "pod1 win-wired-1 missing"])
    assert lab.run("usb", "list") == 0
    assert capsys.readouterr().out.splitlines() == ["pod1 win-wifi-1 healthy", "pod1 win-wired-1 missing"]


def test_watchdog_service_runs_a_command_that_exists_and_really_repairs():
    unit = (ROOT / "bootstrap/systemd/usb-watchdog.service").read_text()
    command = next(line for line in unit.splitlines() if line.startswith("ExecStart=")).split()
    assert command[0] == "ExecStart=/opt/lab/labctl"
    args = build_parser().parse_args(command[1:])
    assert args.run is usb_check and args.dry_run is False


def test_status_shows_only_pod_vms(lab, capsys, monkeypatch):
    monkeypatch.setattr(usb, "table", lambda _: ["pod1 win-wifi-1 missing"])
    assert lab.run("status") == 0
    lines = [line.split(maxsplit=2) for line in capsys.readouterr().out.splitlines()]
    assert ["pod1", "opnsense", "Running"] in lines
    assert ["pod1", "win-wifi-1", "not created"] in lines
    assert ["dongle", "pod1", "win-wifi-1 missing"] in lines
    assert ["link", "pod1", "opnsense             https://dev-pod1-fw.example.com"] in lines


# The automatic tests of a fresh install (spec 0012)


@pytest.fixture
def fresh(lab, server, settings, write, monkeypatch, tmp_path):
    monkeypatch.setattr(selftest, "FOLDER", tmp_path / "selftest")
    monkeypatch.setattr(selftest, "PENDING", tmp_path / "selftest" / "pending")
    settings["self_test"] = {"after_fresh_install": True}
    lab.config = write(settings)
    server["/1.0/instances?recursion=1&all-projects=true"] = []
    lab.tested = []
    monkeypatch.setattr(selftest, "run", lambda *_: lab.tested.append(list(lab.clouds)) or 0)
    return lab


def test_a_fresh_install_is_tested_after_everything_else(fresh):
    assert fresh.run("apply") == 0
    assert len(fresh.tested) == 1
    assert fresh.tested[0]  # Remote access was already done
    assert not selftest.PENDING.exists()


def test_a_dry_run_only_announces_the_tests(fresh, capsys):
    assert fresh.run("apply", "--dry-run") == 0
    assert not fresh.tested
    assert "automatic tests would run" in capsys.readouterr().out


def test_a_failed_install_is_tested_the_next_time(fresh, server, monkeypatch, capsys):
    working = tofu.apply

    def fails(*_):
        raise LabError("no space")

    monkeypatch.setattr(tofu, "apply", fails)
    assert fresh.run("apply") == EXIT_FAILED
    assert not fresh.tested
    assert "Let nobody use a pod" in capsys.readouterr().err
    monkeypatch.setattr(tofu, "apply", working)
    server["/1.0/instances?recursion=1&all-projects=true"] = [
        {"project": "pod1", "name": "opnsense", "status": "Running", "created_at": "1"}
    ]
    assert fresh.run("apply") == 0
    assert fresh.run("apply") == 0
    assert len(fresh.tested) == 1
