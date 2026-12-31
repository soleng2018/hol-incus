"""The series itself: when it starts, what it reports and what it leaves behind (spec 0012). Made up lab."""

import json
import threading

import pytest

from lab import cli, golden, incus, labtests, locks, selftest
from lab.errors import LabError
from lab.selftest import EXIT_TESTS_FAILED, FAIL, NOT_RUN, PASS, Failed, NotRun, Series, Test

NO_PODS = [{"project": "default", "name": "mgmt", "status": "Running"}]


@pytest.fixture
def made_up(settings, monkeypatch, tmp_path):
    """Pods that are always ready. Lists every reset."""
    resets = []
    monkeypatch.setattr(selftest, "FOLDER", tmp_path / "selftest")
    monkeypatch.setattr(selftest, "PENDING", tmp_path / "selftest" / "pending")
    monkeypatch.setattr(locks, "LOCK_DIR", tmp_path / "locks")
    monkeypatch.setattr(golden, "full_uplinks", lambda *_: {"uplink1", "uplink2"})
    monkeypatch.setattr(golden, "not_ready", lambda *_: [])
    monkeypatch.setattr(golden, "reset", lambda _, pod: resets.append(pod) or [])
    monkeypatch.setattr(selftest.incus, "execute", lambda *_, **__: "ready")
    return settings, tmp_path / "lab-config.yaml", resets


def report(tmp_path, kind="md"):
    (found,) = (tmp_path / "selftest").glob(f"*.{kind}")
    return found.read_text()


# When it starts


def switch_on(settings, on=True):
    settings["self_test"] = {"after_fresh_install": on}


def test_an_empty_server_gets_the_series(made_up, monkeypatch):
    settings, _, _ = made_up
    switch_on(settings)
    monkeypatch.setattr(incus, "get", lambda _: NO_PODS)
    assert selftest.expected(settings, dry_run=False)
    assert selftest.PENDING.exists()


def test_a_dry_run_leaves_no_mark(made_up, monkeypatch):
    settings, _, _ = made_up
    switch_on(settings)
    monkeypatch.setattr(incus, "get", lambda _: NO_PODS)
    assert selftest.expected(settings, dry_run=True)
    assert not selftest.PENDING.exists()


# pod9 is a pod that is no longer in the config. Students may still use it.
@pytest.mark.parametrize("project", ["pod1", "pod9"])
def test_a_lab_with_pods_never_gets_it(made_up, monkeypatch, project):
    settings, _, _ = made_up
    switch_on(settings)
    monkeypatch.setattr(incus, "get", lambda _: [*NO_PODS, {"project": project, "name": "opnsense"}])
    assert not selftest.expected(settings, dry_run=False)


def test_an_install_that_broke_off_still_gets_it(made_up, monkeypatch):
    settings, _, _ = made_up
    switch_on(settings)
    monkeypatch.setattr(incus, "get", lambda _: NO_PODS)
    selftest.expected(settings, dry_run=False)
    monkeypatch.setattr(incus, "get", lambda _: [{"project": "pod1", "name": "opnsense"}])
    assert selftest.expected(settings, dry_run=False)


@pytest.mark.parametrize("off", [None, False])
def test_switched_off_means_never(made_up, monkeypatch, off):
    settings, _, _ = made_up
    settings.pop("self_test", None)
    if off is False:
        switch_on(settings, on=False)
    selftest.FOLDER.mkdir()
    selftest.PENDING.touch()
    monkeypatch.setattr(incus, "get", lambda _: NO_PODS)
    assert not selftest.expected(settings, dry_run=False)
    assert not selftest.PENDING.exists()


# What it does


def test_one_failure_stops_nothing_and_every_pod_ends_clean(made_up, tmp_path, capsys):
    settings, path, resets = made_up

    def bad(series, pod):
        series.dirty.add(pod.name)
        raise Failed("expected a, found b")

    def broken(series):
        raise KeyError("oops")

    def absent(series):
        raise NotRun("no cable")

    tests = [
        Test("X1", "Bad", bad, each=True),
        Test("X2", "Broken", broken),
        Test("X3", "Absent", absent),
        Test("X4", "Good", lambda _: "fine"),
        Test("X5", "Person", never="needs hands"),
    ]
    assert selftest.run(settings, path, tests) == EXIT_TESTS_FAILED
    assert sorted(resets) == ["pod1", "pod2"]
    found = [(one["test"], one["result"], one["reason"]) for one in json.loads(report(tmp_path, "json"))]
    assert ("X1", FAIL, "expected a, found b") in found
    assert ("X2", FAIL, "the test itself broke: KeyError: 'oops'") in found
    assert ("X3", NOT_RUN, "no cable") in found
    assert ("X4", PASS, "fine") in found
    assert ("X5", NOT_RUN, "needs hands") in found
    # Two pods failed X1, X2 failed, and both pods passed the clean up.
    assert "**3 passed, 3 failed, 2 did not run.**" in report(tmp_path)


def test_the_first_test_waits_for_every_agent(made_up, monkeypatch):
    """An install restarts a client at its end. Its remote desktop answered, but its agent did not yet."""
    settings, path, _ = made_up
    asked = []

    def execute(vm, *_, project, **__):
        asked.append((project, vm))
        if project == "pod2" and asked.count((project, vm)) < 3:
            raise LabError("VM agent isn't currently running")
        return "ready"

    monkeypatch.setattr(selftest.incus, "execute", execute)
    monkeypatch.setattr(selftest.time, "sleep", lambda _: None)
    seen = []
    assert selftest.run(settings, path, [Test("X1", "Good", lambda _: seen.append(len(asked)) or "fine")]) == 0
    clients = {client["name"] for client in settings["pod_template"]["clients"]}
    assert {vm for pod, vm in asked if pod == "pod2"} == clients
    assert all(asked.count(("pod2", vm)) >= 3 for vm in clients)
    assert seen == [len(asked)]


def test_a_vm_that_never_starts_does_not_stop_the_tests(made_up, monkeypatch):
    settings, path, _ = made_up

    def execute(*_, **__):
        raise LabError("VM agent isn't currently running")

    monkeypatch.setattr(selftest.incus, "execute", execute)
    monkeypatch.setattr(golden, "READY_SECONDS", 0)
    monkeypatch.setattr(selftest.time, "sleep", lambda _: None)

    def needs_it(series, pod):
        return pod.windows("win-wired-1", "'x'")

    assert selftest.run(settings, path, [Test("X1", "Agent", needs_it, each=True)]) == EXIT_TESTS_FAILED


def test_no_failure_means_exit_code_0(made_up):
    settings, path, resets = made_up
    assert selftest.run(settings, path, [Test("X1", "Good", lambda _: "fine")]) == 0
    assert resets == []


def test_an_interruption_still_cleans_up(made_up, tmp_path):
    settings, path, resets = made_up

    def stopped(series):
        series.dirty.add("pod2")
        raise KeyboardInterrupt

    with pytest.raises(KeyboardInterrupt):
        selftest.run(settings, path, [Test("X1", "Stopped", stopped)])
    assert resets == ["pod2"]
    assert report(tmp_path)


def test_too_slow_is_a_failure(made_up):
    settings, path, _ = made_up
    series = Series(settings, path)
    series.run(Test("X1", "Slow", lambda _: "fine", limit=-1))
    assert series.results[0].result == FAIL


def test_a_failed_reset_leaves_the_pod_marked(made_up, monkeypatch):
    settings, path, _ = made_up
    monkeypatch.setattr(golden, "not_ready", lambda *_: ["OSPF is not Full on uplink1"])
    monkeypatch.setattr(golden, "READY_SECONDS", -1)
    series = Series(settings, path)
    series.pods[0].online = True
    with pytest.raises(Failed):
        series.reset(series.pods[0])
    assert series.dirty == {"pod1"}


def test_without_nile_switches_a_reset_does_not_wait_for_ospf(made_up, monkeypatch):
    settings, path, _ = made_up
    monkeypatch.setattr(golden, "not_ready", lambda *_: ["OSPF is not Full on uplink1", "win: no dongle"])
    series = Series(settings, path)
    assert series.not_ready(series.pods[0]) == ["win: no dongle"]
    series.pods[0].online = True
    assert len(series.not_ready(series.pods[0])) == 2


def test_the_watchdog_cannot_repair_before_the_reset_is_done(made_up, monkeypatch):
    settings, path, _ = made_up
    steps = []

    def note(step):
        with locks.free_pod("pod1") as free:
            steps.append((step, free))

    monkeypatch.setattr(golden, "reset", lambda *_: note("reset"))
    monkeypatch.setattr(golden, "not_ready", lambda *_: note("wait") or [])
    series = Series(settings, path)
    series.reset(series.pods[0], first=lambda: note("detach"))
    assert steps == [("detach", False), ("reset", False), ("wait", True)]


# Secrets


def test_the_report_hides_secrets(made_up, tmp_path, capsys):
    settings, path, _ = made_up
    settings["images"]["windows"]["password"] = "Sesame-77"  # noqa: S105

    def talks(series):
        raise Failed("it said Sesame-77 and U2VzYW1lLTc3")

    selftest.run(settings, path, [Test("X1", "Talks", talks)])
    for text in (report(tmp_path), report(tmp_path, "json"), capsys.readouterr().out):
        assert "Sesame-77" not in text
        assert "U2VzYW1lLTc3" not in text
        assert "images.windows.password" in text


def test_a_lab_password_inside_another_word_is_no_leak(made_up):
    settings, path, _ = made_up
    series = Series(settings, path)
    assert ("pod_template.opnsense.radius.users.0.password", "hello") in series.secrets
    assert not series.exposed("ospf hello_interval 10, say-hello")
    assert series.exposed("--password hello") == {"pod_template.opnsense.radius.users.0.password"}


def test_a_secret_on_a_command_line_is_noticed(made_up, monkeypatch):
    settings, path, _ = made_up
    monkeypatch.setattr(selftest, "_command_lines", lambda: ["tool --password nilesecure"])
    series, stop = Series(settings, path), threading.Event()
    watcher = threading.Thread(target=series.watch, args=(stop,))
    watcher.start()
    while not series.leaks:
        pass
    stop.set()
    watcher.join()
    monkeypatch.setattr(labtests.shutil, "which", lambda _: "/usr/bin/true")
    with pytest.raises(Failed, match="in a command line"):
        labtests.no_secrets(series)


# The tests


def test_every_test_of_the_spec_is_there():
    wanted = {"A": 15, "B": 8, "C": 4, "D": 3, "P": 8}
    ids = [test.id for test in labtests.TESTS]
    assert sorted(ids) == sorted(f"{group}{number}" for group, last in wanted.items() for number in range(1, last + 1))
    assert all(bool(test.run) != bool(test.never) for test in labtests.TESTS)


@pytest.mark.parametrize(
    ("counts", "seconds"), [([100, 100], 0), ([100, 94, 100], 1), ([100, 0, 50, 99, 60, 100], 2), ([0, 0, 0], 3)]
)
def test_the_longest_outage(counts, seconds):
    assert labtests.longest_outage(counts) == seconds


def test_a_blocked_target_without_a_control_fails(made_up, monkeypatch):
    settings, path, _ = made_up
    series = Series(settings, path)
    monkeypatch.setattr(golden, "answers_rdp", lambda _: False)
    monkeypatch.setattr(labtests, "_opens_from", lambda *_: False)
    with pytest.raises(Failed, match="control"):
        labtests.between_pods(series, series.pods[0])


def test_one_slow_pod_fails_the_reset_of_all(made_up, monkeypatch):
    settings, path, _ = made_up
    monkeypatch.setattr(labtests, "_load", lambda *_: None)
    series = Series(settings, path)
    series.alone = 85
    ready = {"pod1": 100, "pod2": labtests.RESET_LIMIT + 1}
    monkeypatch.setattr(series, "reset", lambda pod: (5, ready[pod.name]))
    with pytest.raises(Failed, match="round 3: pod2 361 s"):
        labtests.all_resets(series)
    ready["pod2"] = 130
    assert labtests.all_resets(series).endswith("The slowest took 130 s, one pod alone 85 s")
    assert "All 2 pods at once, round 1: pod1 100 s, pod2 130 s" in series.times


# Packet loss


def counted(requests_in, requests_out, replies_in, replies_out):
    """What the firewall prints. The replies come back through the other uplink."""
    lines = ["lab-pings.vtnet1.txt:1 IP a > b: ICMP echo request, id 1"] * requests_in
    lines += ["lab-pings.vtnet0.txt:1 IP a > b: ICMP echo request, id 1"] * requests_out
    lines += ["lab-pings.vtnet0.txt:1 IP b > a: ICMP echo reply, id 1"] * replies_in
    lines += ["lab-pings.vtnet2.txt:1 IP b > a: ICMP echo reply, id 1"] * replies_out
    return "\n".join(lines)


@pytest.mark.parametrize(
    ("client_lost", "seen", "problem"),
    [
        (0, (500, 500, 500, 500), None),
        (6, (497, 497, 497, 497), None),
        (1, (500, 499, 499, 499), "1 requests and 0 replies"),
        (1, (500, 500, 500, 499), "0 requests and 1 replies"),
        (500, (0, 0, 0, 0), "at least 475"),
        (40, (460, 460, 460, 460), "at least 475"),
    ],
)
def test_only_pings_lost_in_the_firewall_fail(made_up, monkeypatch, client_lost, seen, problem):
    settings, path, _ = made_up
    series = Series(settings, path)
    pod, lost = series.pods[0], iter([50, client_lost])
    monkeypatch.setattr(labtests, "_online_client", lambda _: None)
    monkeypatch.setattr(labtests, "_set_pipe", lambda *_, **__: None)
    monkeypatch.setattr(labtests, "_pings", lambda *_: (next(lost), 7.0, 6.0))
    monkeypatch.setattr(pod, "firewall", lambda script: counted(*seen) if "grep" in script else "")
    if problem:
        with pytest.raises(Failed, match=problem):
            labtests.packet_loss(series, pod)
    else:
        said = labtests.packet_loss(series, pod)
        assert ("6 of 500 were lost outside" in said) == (client_lost == 6)


# Wi-Fi


class Rules:
    """The firewall's list of rules, as far as the tests change it."""

    def __init__(self):
        self.rules, self.applied = {}, 0

    def post(self, path, body=None):
        if path.endswith("add_rule"):
            self.rules["1"] = body["rule"]
            return {"result": "saved", "uuid": "1"}
        if "/del_rule/" in path:
            del self.rules[path.rpartition("/")[2]]
        self.applied += path.endswith("/apply")
        return {}


@pytest.fixture
def pod(made_up, monkeypatch):
    settings, path, _ = made_up
    settings["pods"][0]["wifi_ssid"] = "Lab"
    series = Series(settings, path)
    pod = series.pods[0]
    pod.online, rules = True, Rules()
    monkeypatch.setattr(pod, "api", lambda: rules)
    monkeypatch.setattr(pod, "firewall", lambda *_: "")
    monkeypatch.setattr(labtests, "_wired", lambda _: None)
    monkeypatch.setattr(labtests.time, "sleep", lambda _: None)
    return series, pod, rules


def test_without_a_network_name_wifi_is_not_run(pod):
    series, pod, _ = pod
    del pod.settings["wifi_ssid"]
    with pytest.raises(NotRun, match="no wifi_ssid"):
        labtests.wifi_sign_ins(series, pod)


@pytest.mark.parametrize(
    ("answer", "error"),
    [
        ("Failed: no answer from the Wi-Fi network 'Lab'.", NotRun),
        ("Failed: the network refused 'employee'. ", Failed),
        ("Connected as 'employee'. Address: 10.9.9.9", Failed),
    ],
)
def test_no_wifi_is_not_a_failure_but_a_refusal_is(pod, monkeypatch, answer, error):
    series, pod, _ = pod
    monkeypatch.setattr(pod, "windows", lambda *_, **__: answer)
    with pytest.raises(error):
        labtests.wifi_sign_ins(series, pod)


def test_a_login_without_an_end_is_tried_once_more_and_reported(pod, monkeypatch):
    series, pod, _ = pod
    answers = iter(["Failed: the login of 'x' did not finish.", "Connected as 'x'. Address: 192.168.19.12"])
    monkeypatch.setattr(pod, "windows", lambda *_, **__: next(answers))
    labtests._sign_in(series, pod, "x", "y", wifi=True)
    assert pod.on_wifi == "192.168.19.12"
    assert "1 logins did not finish" in labtests._unfinished(pod)
    assert labtests._unfinished(pod) == ""


def test_a_wifi_sign_in_does_not_touch_the_wired_one(pod, monkeypatch):
    series, pod, _ = pod
    asked = []
    pod.signed_in = "192.168.19.11"

    def windows(client, script, timeout):
        asked.append(client)
        assert "Connect-Wifi $ssid" in script and "function Connect-Wifi" in script and "se'cret" not in script
        return "Connected as 'employee'. Address: 192.168.19.12"

    monkeypatch.setattr(pod, "windows", windows)
    labtests._sign_in(series, pod, "employee", "se'cret", wifi=True)
    assert (asked, pod.on_wifi, pod.signed_in) == ([pod.wifi], "192.168.19.12", "192.168.19.11")
    assert pod.name in series.dirty


def test_the_allow_rule_is_removed_also_after_a_failure(pod):
    series, pod, rules = pod
    with pytest.raises(Failed), labtests._allowed(series, pod, "192.168.19.12"):
        assert rules.rules["1"]["source_net"] == rules.rules["1"]["destination_net"] == "NET_SEG19"
        raise Failed("x")
    assert (rules.rules, rules.applied) == ({}, 2)


@pytest.mark.parametrize(
    ("states", "problem"),
    [
        ([False, True, False], None),
        ([True, True, False], "without a rule"),
        ([False, False, False], "with the rule"),
        ([False, True, True], "after the reset"),
    ],
)
def test_two_clients_are_judged_in_all_three_states(pod, monkeypatch, states, problem):
    series, pod, rules = pod
    left = iter(states)
    pod.on_wifi = "192.168.19.12"
    monkeypatch.setattr(labtests, "_two_clients", lambda *_: {"a": "192.168.19.12", "b": "192.168.19.13"})
    monkeypatch.setattr(labtests, "_reach", lambda *_: {"a to b": (state := next(left), state)})
    monkeypatch.setattr(labtests, "_other_subnet_blocked", lambda *_: "192.168.20.254")
    monkeypatch.setattr(series, "reset", lambda _: rules.rules.pop("1") and (3, 90))  # Something was there to remove
    if problem:
        with pytest.raises(Failed, match=problem):
            labtests.two_clients(series, pod)
    else:
        assert "blocked after a reset" in labtests.two_clients(series, pod)


@pytest.mark.parametrize(("during", "right"), [(196.0, True), (4.0, False), (104.0, False)])
def test_the_delay_is_judged_by_the_fastest_ping(pod, monkeypatch, during, right):
    series, pod, _ = pod
    pod.on_wifi = "192.168.19.12"
    # The usual time jumps with the Wi-Fi: 72 ms before, as seen on the real lab.
    found = iter([(0, 72.0, 5.0), (0, 216.0, during)])
    monkeypatch.setattr(labtests, "_two_clients", lambda *_: {pod.wifi: "192.168.19.12", pod.wired: "192.168.19.13"})
    monkeypatch.setattr(labtests, "_set_pipe", lambda *_, **__: None)
    monkeypatch.setattr(labtests, "_pings", lambda *_: next(found))
    if right:
        assert labtests.delay_between(series, pod) == "5 ms, then 196 ms"
    else:
        with pytest.raises(Failed, match="about 200 ms more"):
            labtests.delay_between(series, pod)


def test_the_scope_with_one_address(pod, monkeypatch):
    series, pod, _ = pod
    with pytest.raises(NotRun, match="no user of the lab ends in 192.168.18.0/24"):
        labtests.one_address(series, pod)
    pod.users["192.168.18.0/24"] = {"username": "guest", "password": "x"}
    second = "The login of 'guest' was accepted, but the network gave no address."

    def windows(client, *_, **__):
        return "Connected as 'guest'. Address: 192.168.18.11" if client == pod.wifi else second

    monkeypatch.setattr(pod, "windows", windows)
    assert labtests.one_address(series, pod).endswith("the second got no address")
    second = "Connected as 'guest'. Address: 192.168.18.12"
    with pytest.raises(Failed, match="no address for the second client"):
        labtests.one_address(series, pod)


# The command


def test_without_confirm_nothing_runs(settings, write, monkeypatch, capsys):
    monkeypatch.setattr(selftest, "run", lambda *_: pytest.fail("it ran"))
    assert cli.main(["selftest", "-c", str(write(settings))]) == cli.EXIT_FAILED
    assert "pod1, pod2" in capsys.readouterr().err


def test_with_confirm_it_runs(settings, write, monkeypatch):
    monkeypatch.setattr(selftest, "run", lambda *_: EXIT_TESTS_FAILED)
    assert cli.main(["selftest", "--confirm", "-c", str(write(settings))]) == EXIT_TESTS_FAILED


def test_the_list_needs_no_config(capsys):
    assert cli.main(["selftest", "--list"]) == 0
    assert "A13  Reset all pods at once" in capsys.readouterr().out


def test_a_command_in_a_vm_gets_its_script_over_stdin(made_up, monkeypatch):
    settings, path, _ = made_up
    calls = []
    monkeypatch.setattr(incus, "execute", lambda *command, **options: calls.append((command, options)) or "ok\n")
    assert Series(settings, path).pods[0].windows("win-wifi-1", "a secret") == "ok"
    ((command, options),) = calls
    assert options["stdin"] == "a secret"
    assert not any("secret" in part for part in command)


def test_errors_of_the_lab_are_failures(made_up):
    settings, path, _ = made_up

    def lost(series):
        raise LabError("no answer")

    series = Series(settings, path)
    series.run(Test("X1", "Lost", lost))
    assert (series.results[0].result, series.results[0].reason) == (FAIL, "no answer")
