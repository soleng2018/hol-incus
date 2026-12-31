"""Real processes and real file locks."""

import fcntl
import subprocess
import sys
from pathlib import Path

import pytest

from lab import locks
from lab.errors import LabError

ROOT = Path(__file__).parent.parent
HOLD = """
import sys
from pathlib import Path
from lab import locks
locks.LOCK_DIR = Path(sys.argv[1])
with eval("locks." + sys.argv[2]):
    print("held", flush=True)
    sys.stdin.read()
"""


@pytest.fixture
def hold(tmp_path):
    running = []

    def hold(lock):
        process = subprocess.Popen(
            [sys.executable, "-c", HOLD, tmp_path, lock],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            text=True,
            cwd=ROOT,
        )
        running.append(process)
        return process, process.stdout.readline()

    yield hold
    for process in running:
        process.kill()
        process.wait()


@pytest.mark.parametrize(
    ("first", "second"),
    [
        ("whole_lab()", "whole_lab()"),
        ("whole_lab()", "one_pod('pod1')"),
        ("whole_lab()", "reading()"),
        ("one_pod('pod1')", "whole_lab()"),
        ("one_pod('pod1')", "one_pod('pod1')"),
    ],
)
def test_second_waits_and_says_so(first, second, hold):
    holder, _ = hold(first)
    waiter, line = hold(second)
    assert line.startswith("Waiting for another labctl command")
    holder.communicate("")
    assert waiter.stdout.readline() == "held\n"


@pytest.mark.parametrize("second", ["one_pod('pod2')", "reading()"])
def test_runs_beside_a_reset(second, hold):
    hold("one_pod('pod1')")
    assert hold(second)[1] == "held\n"


def test_vm_starts_wait_for_stops_but_stops_run_together(hold, tmp_path, monkeypatch):
    monkeypatch.setattr(locks, "LOCK_DIR", tmp_path)
    stop, _ = hold("disks(starting=False)")
    assert hold("disks(starting=False)")[1] == "held\n"
    # A start does not get it. Asked without waiting, because a start says nothing while it waits.
    with (locks.LOCK_DIR / "disks.lock").open() as file, pytest.raises(BlockingIOError):
        fcntl.flock(file, fcntl.LOCK_EX | fcntl.LOCK_NB)
    assert stop.poll() is None


def test_lock_is_free_after_a_crash(hold):
    holder, _ = hold("whole_lab()")
    holder.kill()
    holder.wait()
    assert hold("whole_lab()")[1] == "held\n"


def test_lock_that_cannot_be_opened_says_what_to_do(tmp_path, monkeypatch):
    (tmp_path / "file").touch()
    monkeypatch.setattr(locks, "LOCK_DIR", tmp_path / "file/labctl")
    with pytest.raises(LabError, match="Run labctl as root on mgmt"), locks.free_pod("pod1"):
        pass
