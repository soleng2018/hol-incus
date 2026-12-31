"""The reset service: real HTTP on this computer, with `labctl reset` replaced (spec 0011)."""

import http.client
import json
import os
import socket
import sys
import threading
import time
from datetime import UTC, datetime, timedelta

import pytest

from lab import cli, cloudflare, golden, hook, labtests, locks, selftest
from lab.errors import LabError
from lab.hook import DONE, FAILED, RUNNING, SKIPPED, WAITING, Job, Jobs, Resets, Settings, sign

SECRET = "example-signing-secret"  # noqa: S105
VECTOR_TIME = 1799085600
DELIVERY = "11111111-1111-4111-8111-111111111111"
VECTOR = (
    b'{"event":"booking.ended","deliveryId":"11111111-1111-4111-8111-111111111111",'
    b'"occurredAt":"2027-01-04T18:00:00.000Z","booking":{"id":"22222222-2222-4222-8222-222222222222",'
    b'"startsAt":"2027-01-04T16:00:00.000Z","endsAt":"2027-01-04T18:00:00.000Z"},'
    b'"testbed":{"id":"33333333-3333-4333-8333-333333333333","name":"Workshop 1","domain":"nileworkshop-1.com"},'
    b'"resetBy":"2027-01-04T18:25:00.000Z"}'
)
VECTOR_SIGNATURE = "sha256=ebfb2d064017fb4c6e75eb8a5fc93215b031b639141cacc9122ac007d148a25e"


def delivery(number):
    return f"{number:08d}-1111-4111-8111-111111111111"


def message(number=1, domain="nileworkshop-1.com", **changes):
    content = json.loads(VECTOR) | {"deliveryId": delivery(number)} | changes
    content["testbed"]["domain"] = domain
    return json.dumps(content).encode()


class Lab:
    """The service on a free port. `codes` holds the exit codes of the coming resets, `gate` can hold them back."""

    def __init__(self, path, folder):
        self.path, self.folder = path, folder
        self.codes, self.ran, self.gate, self.lock = [], [], threading.Event(), threading.Event()
        self.gate.set()
        self.lock.set()
        self.start()

    def start(self):
        self.jobs = Jobs(self.folder)
        self.resets = Resets(self.jobs, self.run)
        self.service = hook.Service(("127.0.0.1", 0), Settings(self.path), self.jobs, self.resets)
        threading.Thread(target=self.service.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True).start()

    def stop(self):
        self.service.shutdown()
        self.service.server_close()

    def run(self, job, started):
        self.lock.wait(5)
        code = self.codes.pop(0) if self.codes else 0
        if code != hook.EXIT_NO_TIME:
            started()
            self.ran.append((job.pod, job.deliveryId))
        self.gate.wait(5)
        return code

    def ask(self, method, path, body=None, secret=SECRET, clock=None, **headers):
        stamp = str(int(clock if clock is not None else time.time()))
        signed = {"X-HOL-Timestamp": stamp, "X-HOL-Signature": sign(secret, stamp, body or path.encode())}
        signed = {name: value for name, value in {**signed, **headers}.items() if value is not None}
        connection = http.client.HTTPConnection(*self.service.server_address, timeout=5)
        connection.request(method, path, body, signed)
        answer = connection.getresponse()
        return answer.status, json.loads(answer.read())

    def state(self, number=1):
        return self.ask("GET", f"/resets/{delivery(number)}")[1]

    def wait(self, number=1, states=hook.FINAL):
        end = time.monotonic() + 5
        while (found := self.state(number))["state"] not in states:
            assert time.monotonic() < end, found
            time.sleep(0.01)
        return found


@pytest.fixture
def path(settings, write):
    settings["reset_hook"]["signing_secret"] = SECRET
    settings["pods"][0]["testbed_domain"], settings["pods"][1]["testbed_domain"] = "NileWorkshop-1.com", "two.example"
    return write(settings)


@pytest.fixture
def lab(path, tmp_path):
    lab = Lab(path, tmp_path / "jobs")
    yield lab
    lab.gate.set()
    lab.lock.set()
    lab.stop()


# Signature (AC-1)


def test_agreed_test_vectors():
    assert sign(SECRET, str(VECTOR_TIME), VECTOR) == VECTOR_SIGNATURE
    for path, right in (
        (f"/resets/{DELIVERY}", "d2808171f7cf1b8fbbae0f62fbae1f655bfe64a83b35d7251f6964423b84977f"),
        ("/health", "51ab849f618e2c144223fb880317823567212fdca159dceda1ffdf3ae10a8bc7"),
    ):
        assert sign(SECRET, str(VECTOR_TIME), path.encode()) == f"sha256={right}"


@pytest.mark.parametrize(
    ("stamp", "signature", "body", "clock", "right"),
    [
        (str(VECTOR_TIME), VECTOR_SIGNATURE, VECTOR, VECTOR_TIME, True),
        (str(VECTOR_TIME), VECTOR_SIGNATURE, VECTOR, VECTOR_TIME + 299, True),
        (str(VECTOR_TIME), VECTOR_SIGNATURE, VECTOR, VECTOR_TIME + 301, False),
        (str(VECTOR_TIME), VECTOR_SIGNATURE, VECTOR, VECTOR_TIME - 301, False),
        (str(VECTOR_TIME + 1), VECTOR_SIGNATURE, VECTOR, VECTOR_TIME, False),
        (str(VECTOR_TIME), VECTOR_SIGNATURE, VECTOR.replace(b"18:25", b"18:26"), VECTOR_TIME, False),
        (str(VECTOR_TIME), VECTOR_SIGNATURE.removeprefix("sha256="), VECTOR, VECTOR_TIME, False),
        (str(VECTOR_TIME), "", VECTOR, VECTOR_TIME, False),
        (str(VECTOR_TIME), "sha256=\u00e9", VECTOR, VECTOR_TIME, False),
        ("", VECTOR_SIGNATURE, VECTOR, VECTOR_TIME, False),
        ("1e9", VECTOR_SIGNATURE, VECTOR, VECTOR_TIME, False),
    ],
)
def test_signature_and_time(stamp, signature, body, clock, right):
    assert hook.genuine(SECRET, stamp, signature, body, clock) is right


@pytest.mark.parametrize(
    "wrong",
    [
        {"X-HOL-Signature": None},
        {"X-HOL-Timestamp": None},
        {"X-HOL-Signature": "sha256=00"},
        {"secret": "another-signing-secret"},
        {"clock": 1},
    ],
)
def test_nothing_happens_without_a_good_signature(lab, wrong, capsys):
    for method, where, body in (("POST", "/resets", message()), ("GET", "/health", None), ("GET", "/resets/x", None)):
        if where != "/resets/x":
            assert lab.ask(method, where, body, **wrong)[0] == 401
    assert lab.ask("GET", f"/resets/{DELIVERY}", **wrong)[0] == 401
    assert lab.ran == [] and lab.jobs.all() == []
    assert SECRET not in capsys.readouterr().out


def test_health_and_unknown_addresses(lab):
    assert lab.ask("GET", "/health") == (200, {"ok": True})
    for method, where in (("GET", "/"), ("GET", "/health?x"), ("GET", "/resets/../x"), ("POST", "/health")):
        assert lab.ask(method, where, b"x" if method == "POST" else None)[0] == 404


# The message (AC-3, AC-4)


def test_a_repeated_message_causes_one_reset(lab):
    lab.gate.clear()
    code, first = lab.ask("POST", "/resets", message())
    assert code == 202 and first["state"] == WAITING and first["deliveryId"] == delivery(1)
    again = [lab.ask("POST", "/resets", message())[0] for _ in range(3)]
    lab.gate.set()
    assert lab.wait()["state"] == DONE
    assert lab.ask("POST", "/resets", message())[1]["state"] == DONE
    assert again == [200] * 3 and lab.ran == [("pod1", delivery(1))]


def test_the_same_message_at_the_same_moment_causes_one_reset(lab):
    codes = []
    threads = [
        threading.Thread(target=lambda: codes.append(lab.ask("POST", "/resets", message())[0])) for _ in range(8)
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    lab.wait()
    assert sorted(codes) == [200] * 7 + [202] and len(lab.ran) == 1


def test_other_methods_are_unknown(lab):
    for method in ("PUT", "PATCH", "DELETE"):
        assert lab.ask(method, "/resets")[0] == 404


def test_unknown_domain_and_delivery(lab):
    for domain in ("nileworkshop-9.com", None, 5):
        assert lab.ask("POST", "/resets", message(domain=domain))[0] == 404
    assert lab.ask("GET", f"/resets/{delivery(1)}")[0] == 404
    assert lab.ran == [] and lab.jobs.all() == []


def test_domain_is_compared_without_case(lab):
    assert lab.ask("POST", "/resets", message(domain="NILEWORKSHOP-1.COM"))[0] == 202


@pytest.mark.parametrize(
    "body",
    [
        b"{",
        b"[]",
        b"[" * 5000,
        message(event="booking.created"),
        message(deliveryId="../../etc/passwd"),
        message(deliveryId=5),
        message(resetBy="soon"),
        message(resetBy=5),
        message(resetBy="2027-01-04T18:25:00"),
        # Missing is not the same as null: it could hide a waiting student.
        json.dumps({key: value for key, value in json.loads(message()).items() if key != "resetBy"}).encode(),
    ],
)
def test_signed_nonsense_is_refused(lab, body):
    assert lab.ask("POST", "/resets", body)[0] == 400
    assert lab.ran == [] and lab.jobs.all() == []


def test_long_message_is_not_read(lab):
    assert lab.ask("POST", "/resets", b"x" * (hook.MAX_BODY + 1))[0] == 413


def test_message_that_cannot_be_saved_is_not_accepted(lab, monkeypatch):
    def full(_):
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(lab.jobs, "save", full)
    assert lab.ask("POST", "/resets", message())[0] == 500
    monkeypatch.undo()
    assert lab.ask("POST", "/resets", message())[0] == 202


# The resets (AC-5, AC-6, AC-8, AC-10)


def test_state_while_it_waits_runs_and_ends(lab):
    lab.lock.clear()  # For example while labctl apply is running
    lab.gate.clear()
    lab.ask("POST", "/resets", message())
    waiting = lab.state()
    assert (waiting["state"], waiting["startedAt"], waiting["finishedAt"]) == (WAITING, None, None)
    lab.lock.set()
    running = lab.wait(states=(RUNNING,))
    assert running["startedAt"].endswith("Z") and running["finishedAt"] is None
    lab.gate.set()
    done = lab.wait()
    assert (done["state"], done["reason"], done["startedAt"]) == (DONE, None, running["startedAt"])
    assert done["finishedAt"] >= done["startedAt"]


@pytest.mark.parametrize(
    ("codes", "state", "reason", "tries"),
    [
        ([0], DONE, None, 1),
        ([hook.EXIT_NO_TIME], SKIPPED, "no_time", 0),
        ([hook.EXIT_NOT_READY, 0], DONE, None, 2),
        ([hook.EXIT_NOT_READY, hook.EXIT_NOT_READY], FAILED, "not_ready", 2),
        ([1, 1], FAILED, "error", 2),
        ([-9, 1], FAILED, "error", 2),
        ([1, hook.EXIT_NOT_READY], FAILED, "not_ready", 2),
        # Too late for a second try: it is the first that failed, not a skipped reset.
        ([hook.EXIT_NOT_READY, hook.EXIT_NO_TIME], FAILED, "not_ready", 1),
    ],
)
def test_results(lab, codes, state, reason, tries):
    lab.codes += codes
    lab.ask("POST", "/resets", message())
    found = lab.wait()
    assert (found["state"], found["reason"], len(lab.ran)) == (state, reason, tries)
    assert (found["startedAt"] is None) == (state == SKIPPED)


def test_the_limit_is_the_next_student_but_never_over_20_minutes(lab):
    clock = datetime.now(UTC)
    soon, tomorrow = (clock + timedelta(minutes=10)).isoformat(), (clock + timedelta(days=1)).isoformat()
    for number, by in ((1, soon), (2, tomorrow), (3, None)):
        lab.ask("POST", "/resets", message(number, resetBy=by))
        lab.wait(number)
    assert lab.jobs.get(delivery(1)).resetBy == soon
    for number in (2, 3):
        allowed = datetime.fromisoformat(lab.jobs.get(delivery(number)).resetBy) - clock
        assert abs(allowed - timedelta(minutes=20)) < timedelta(seconds=5)


def test_a_disk_error_neither_loses_a_message_nor_hides_the_result(lab, monkeypatch):
    real = lab.jobs.save

    def broken(job):
        """The file is there, but the disk failed right after."""
        real(job)
        raise OSError(5, "Input/output error")

    monkeypatch.setattr(lab.jobs, "save", broken)
    assert lab.ask("POST", "/resets", message())[0] == 500
    assert lab.ran == []
    monkeypatch.setattr(lab.jobs, "save", real)
    assert lab.ask("POST", "/resets", message())[0] == 200
    assert lab.wait()["state"] == DONE

    lab.gate.clear()
    lab.ask("POST", "/resets", message(2))
    lab.wait(2, (RUNNING,))

    def full(_):
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(lab.jobs, "save", full)
    lab.gate.set()
    assert lab.wait(2)["state"] == DONE
    assert lab.jobs.get(delivery(2)).state == RUNNING  # What the file says
    monkeypatch.undo()
    assert lab.ask("POST", "/resets", message(2))[1]["state"] == DONE
    assert len(lab.ran) == 2


def test_pods_do_not_wait_for_each_other_but_one_pod_does(lab):
    lab.gate.clear()
    for number, domain in ((1, "nileworkshop-1.com"), (2, "nileworkshop-1.com"), (3, "two.example")):
        assert lab.ask("POST", "/resets", message(number, domain))[0] == 202
    lab.wait(1, (RUNNING,))
    lab.wait(3, (RUNNING,))
    assert lab.state(2)["state"] == WAITING
    lab.gate.set()
    assert lab.wait(2)["state"] == DONE


def test_a_crash_in_one_reset_does_not_stop_the_next(lab, monkeypatch):
    monkeypatch.setattr(lab.resets, "run", lambda *_: 1 / 0)
    lab.ask("POST", "/resets", message(1))
    assert lab.wait(1)["reason"] == "error"
    monkeypatch.setattr(lab.resets, "run", lab.run)
    lab.ask("POST", "/resets", message(2))
    assert lab.wait(2)["state"] == DONE


# Restart (AC-7)


def test_unfinished_jobs_go_on_after_a_restart(path, tmp_path):
    jobs = Jobs(tmp_path / "jobs")
    for number, state, attempts, reason in (
        (1, WAITING, 0, None),
        (2, RUNNING, 0, None),
        (3, DONE, 1, None),
        (4, RUNNING, 1, "not_ready"),
    ):
        received = f"2027-01-0{number}T00:00:00.000Z"
        jobs.save(Job(delivery(number), "pod1", received, received, state, reason, None, None))
        job = jobs.get(delivery(number))
        job.attempts = attempts
        jobs.save(job)
    (tmp_path / "jobs/damaged.json").write_text("{")
    lab = Lab(path, tmp_path / "jobs")
    lab.codes = [0, 0, hook.EXIT_NO_TIME]
    lab.resets.resume()
    assert [lab.wait(number)["state"] for number in (1, 2, 4)] == [DONE, DONE, FAILED]
    assert lab.state(4)["reason"] == "not_ready"
    assert [one for _, one in lab.ran] == [delivery(1), delivery(2)]
    assert (tmp_path / "jobs/damaged.json").exists()
    lab.stop()


@pytest.mark.parametrize(
    ("started", "state", "reason"), [("2027-01-01T00:01:00.000Z", FAILED, "error"), (None, SKIPPED, "no_time")]
)
def test_a_reset_that_was_cut_off_is_never_called_skipped(path, tmp_path, started, state, reason):
    received = "2027-01-01T00:00:00.000Z"
    was = RUNNING if started else WAITING
    Jobs(tmp_path / "jobs").save(Job(delivery(1), "pod1", received, received, was, None, started))
    lab = Lab(path, tmp_path / "jobs")
    lab.codes = [hook.EXIT_NO_TIME]
    lab.resets.resume()
    found = lab.wait()
    assert (found["state"], found["reason"]) == (state, reason)
    lab.stop()


def test_only_old_finished_jobs_are_forgotten(tmp_path):
    jobs = Jobs(tmp_path / "jobs")
    old = (datetime.now(UTC) - timedelta(days=8)).isoformat()
    for number, received, state in ((1, old, DONE), (2, old, WAITING), (3, hook.now(), DONE)):
        jobs.save(Job(delivery(number), "pod1", received, received, state))
    jobs.forget_old()
    assert [job.deliveryId for job in jobs.all()] == [delivery(2), delivery(3)]


# The config


def test_changed_config_is_used_and_a_broken_one_is_not(lab, settings, write):
    settings["pods"][0]["testbed_domain"] = "new.example"
    write(settings)
    os.utime(lab.path, ns=(1, 1))
    assert lab.ask("POST", "/resets", message(domain="new.example"))[0] == 202
    lab.path.write_text("lab: [")
    os.utime(lab.path, ns=(2, 2))
    assert lab.ask("POST", "/resets", message(2, domain="new.example"))[0] == 202


# The real command


def test_the_real_labctl_is_called_with_the_time_limit(monkeypatch, path, tmp_path, capsys):
    monkeypatch.setattr(hook, "__file__", str(tmp_path / "lab/hook.py"))
    (tmp_path / "labctl").write_text("import sys; print(sys.argv[1:]); print('pod1: reset started'); sys.exit(3)")
    started = []
    job = Job(DELIVERY, "pod1", "2027-01-04T18:25:00.000Z", hook.now())
    assert hook.run_labctl(path, job, lambda: started.append(1)) == hook.EXIT_NOT_READY
    said = capsys.readouterr().out
    assert f"['reset', '-c', '{path}', '--pod', 'pod1', '--by', '2027-01-04T18:25:00.000Z']" in said
    assert started == [1] and sys.executable


def test_labctl_reset_says_when_it_starts_and_whether_the_pod_came_back(path, monkeypatch, tmp_path, capsys):
    def fail(*_):
        raise LabError("no answer")

    monkeypatch.setattr(locks, "LOCK_DIR", tmp_path / "locks")
    monkeypatch.setattr(golden, "reset", lambda *_: [])
    monkeypatch.setattr(golden, "wait_until_ready", fail)
    command = ["reset", "--pod", "pod1", "-c", str(path)]
    assert cli.main(command) == hook.EXIT_NOT_READY
    assert f"pod1: {hook.STARTED}\n" in capsys.readouterr().out
    monkeypatch.setattr(golden, "reset", fail)
    assert cli.main(command) == cli.EXIT_FAILED
    soon = (datetime.now(UTC) + timedelta(minutes=3)).isoformat()
    assert cli.main([*command, "--by", soon]) == hook.EXIT_NO_TIME
    assert hook.STARTED not in capsys.readouterr().out.splitlines()[-1:]


@pytest.mark.parametrize(
    ("section", "running", "enabled", "dry_run", "calls"),
    [
        (True, False, False, False, [("enable", "--now")]),
        (True, True, True, False, []),
        (True, False, True, False, [("enable", "--now")]),
        (True, False, False, True, []),
        (False, True, True, False, [("disable", "--now")]),
        # It stops at once without its section, and systemd starts it again and again.
        (False, False, True, False, [("disable", "--now")]),
        (False, False, False, False, []),
    ],
)
def test_apply_switches_the_service(settings, monkeypatch, tmp_path, section, running, enabled, dry_run, calls):
    done = []

    def systemctl(*args):
        if args[0] == "is-active":
            return running
        if args[0] == "is-enabled":
            return enabled
        done.append(args[:2])
        return True

    monkeypatch.setattr(cloudflare, "systemctl", systemctl)
    monkeypatch.setattr(hook, "UNIT_FILE", tmp_path / "unit")
    (tmp_path / "unit").touch()
    if not section:
        del settings["reset_hook"]
    hook.switch(settings, dry_run)
    assert done == calls


def test_systemd_hears_when_the_service_is_ready(monkeypatch, tmp_path):
    monkeypatch.delenv("NOTIFY_SOCKET", raising=False)
    hook._tell_systemd()
    with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as system:
        system.bind(str(tmp_path / "notify"))
        monkeypatch.setenv("NOTIFY_SOCKET", str(tmp_path / "notify"))
        hook._tell_systemd()
        assert system.recv(100) == b"READY=1"


@pytest.mark.parametrize("section", [True, False])
def test_a_service_that_does_not_switch_is_an_error(settings, monkeypatch, tmp_path, section):
    monkeypatch.setattr(cloudflare, "systemctl", lambda *args: not section and args[0] == "is-active")
    monkeypatch.setattr(hook, "UNIT_FILE", tmp_path / "unit")
    (tmp_path / "unit").touch()
    if not section:
        del settings["reset_hook"]
    with pytest.raises(LabError, match="does not start" if section else "does not stop"):
        hook.switch(settings, dry_run=False)


def test_apply_without_the_unit_file_says_what_to_run(settings, monkeypatch, tmp_path):
    monkeypatch.setattr(cloudflare, "systemctl", lambda *_: False)
    monkeypatch.setattr(hook, "UNIT_FILE", tmp_path / "unit")
    with pytest.raises(LabError, match=r"bootstrap/push\.sh"):
        hook.switch(settings, dry_run=False)


# The service as labctl reset-hook starts it


@pytest.fixture
def real(path, monkeypatch, tmp_path):
    """Everything as on mgmt, except the port, the folder and the reset itself. Lists the resets."""
    with socket.socket() as free:
        free.bind(("127.0.0.1", 0))
        monkeypatch.setattr(hook, "ADDRESS", free.getsockname())
    ran = []
    monkeypatch.setattr(hook, "JOBS", tmp_path / "jobs")
    monkeypatch.setattr(hook, "run_labctl", lambda _, job, started: started() or ran.append(job.deliveryId) or 0)
    monkeypatch.delenv("NOTIFY_SOCKET", raising=False)
    return path, ran


def test_start_goes_on_with_waiting_jobs_and_a_second_copy_does_not(real, monkeypatch, tmp_path, capsys):
    """AC-7. The second copy must fail before it touches a pod."""
    path, ran = real
    made, start = [], hook.Service.__init__
    monkeypatch.setattr(hook.Service, "__init__", lambda self, *args: made.append(self) or start(self, *args))
    Jobs(tmp_path / "jobs").save(Job(delivery(1), "pod1", hook.now(), hook.now()))
    with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as system:
        system.bind(str(tmp_path / "notify"))
        system.settimeout(5)
        monkeypatch.setenv("NOTIFY_SOCKET", str(tmp_path / "notify"))
        thread = threading.Thread(target=cli.main, args=(["reset-hook", "-c", str(path)],), daemon=True)
        thread.start()
        assert system.recv(100) == b"READY=1"
    try:
        end = time.monotonic() + 5
        while Jobs(tmp_path / "jobs").get(delivery(1)).state != DONE:
            assert time.monotonic() < end
            time.sleep(0.01)
        Jobs(tmp_path / "jobs").save(Job(delivery(2), "pod1", hook.now(), hook.now()))
        assert cli.main(["reset-hook", "-c", str(path)]) == cli.EXIT_FAILED
        assert "cannot listen" in capsys.readouterr().err
        assert ran == [delivery(1)]
    finally:
        made[0].shutdown()
        thread.join(5)


def test_no_section_no_service(real, settings, write, capsys):
    del settings["reset_hook"]
    assert cli.main(["reset-hook", "-c", str(write(settings))]) == cli.EXIT_FAILED
    assert "reset_hook section is missing" in capsys.readouterr().err


# Senders that do odd things (AC-1)


def test_a_signature_is_only_good_for_its_own_address(lab):
    lab.ask("POST", "/resets", message())
    stamp = str(int(time.time()))
    other = sign(SECRET, stamp, b"/health")
    code, _ = lab.ask("GET", f"/resets/{delivery(1)}", **{"X-HOL-Timestamp": stamp, "X-HOL-Signature": other})
    assert code == 401


@pytest.mark.parametrize("length", ["", "Content-Length: -5\r\n", "Content-Length: ten\r\n", "Content-Length: 1_0\r\n"])
def test_a_message_without_a_usable_length_is_refused(lab, length):
    with socket.create_connection(lab.service.server_address, timeout=5) as sender:
        sender.sendall(f"POST /resets HTTP/1.1\r\nHost: x\r\n{length}\r\n".encode())
        assert b" 411 " in sender.recv(100)


def test_a_sender_that_stops_half_way_holds_up_nobody(lab, monkeypatch):
    assert hook.Handler.timeout and hook.Handler.timeout <= 30
    monkeypatch.setattr(hook.Handler, "timeout", 0.3)
    with socket.create_connection(lab.service.server_address, timeout=5) as sender:
        sender.sendall(b"POST /resets HTTP/1.1\r\nHost: x\r\nContent-Length: 100\r\n\r\nhalf")
        assert lab.ask("GET", "/health")[0] == 200
        assert sender.recv(100) == b""  # Hung up without an answer
    assert lab.ran == [] and lab.jobs.all() == []


def test_logs_never_hold_the_secret_or_a_signature(lab, monkeypatch, capsys):
    stamp = str(int(time.time()))
    lab.ask("POST", "/resets", message())
    lab.wait()
    lab.ask("POST", "/resets", message(2), secret="another-signing-secret")  # noqa: S106
    lab.ask("POST", "/resets", b"{")
    monkeypatch.setattr(lab.resets, "run", lambda *_: 1 / 0)
    lab.ask("POST", "/resets", message(3))
    lab.wait(3)
    said = "".join(capsys.readouterr())
    assert delivery(1) in said and "Refused with 401" in said and "ZeroDivisionError" in said
    assert SECRET not in said and "sha256=" not in said and sign(SECRET, stamp, message())[7:] not in said


def test_a_config_that_was_repaired_counts_again(lab, settings, write):
    lab.path.write_text("lab: [")
    os.utime(lab.path, ns=(1, 1))
    assert lab.ask("GET", "/health")[0] == 200
    settings["reset_hook"]["signing_secret"] = "a-new-signing-secret"  # noqa: S105
    write(settings)
    os.utime(lab.path, ns=(2, 2))
    assert lab.ask("GET", "/health")[0] == 401
    assert lab.ask("GET", "/health", secret="a-new-signing-secret")[0] == 200  # noqa: S106


# D3 of the automatic lab tests, against this service (spec 0012)


@pytest.fixture
def series(lab, settings, monkeypatch):
    monkeypatch.setattr(hook, "ADDRESS", lab.service.server_address)
    monkeypatch.setattr(labtests.cloudflare, "enabled", lambda _: False)
    monkeypatch.setattr(labtests.time, "sleep", lambda _: threading.Event().wait(0.01))
    return selftest.Series(settings, lab.path)


def test_d3_resets_the_first_pod_once(lab, series):
    assert "reset pod1 once" in labtests.reset_messages(series)
    assert [pod for pod, _ in lab.ran] == ["pod1"] and series.dirty == set()


def test_d3_that_fails_leaves_the_pod_to_the_clean_up(lab, series):
    lab.codes = [hook.EXIT_NOT_READY, hook.EXIT_NOT_READY]
    with pytest.raises(selftest.Failed, match="not_ready"):
        labtests.reset_messages(series)
    assert series.dirty == {"pod1"}


def test_d3_without_the_section_is_not_run(series):
    del series.config["reset_hook"]
    with pytest.raises(selftest.NotRun):
        labtests.reset_messages(series)
