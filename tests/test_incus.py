import subprocess
from types import SimpleNamespace

import pytest

from lab import incus
from lab.errors import LabError


@pytest.fixture
def client(monkeypatch):
    """Replaces the incus program. Set `result` to an answer or an exception."""
    fake = SimpleNamespace(result=SimpleNamespace(returncode=0, stdout="[]", stderr=""), command=None, options=None)

    def run(command, **options):
        fake.command, fake.options = command, options
        if isinstance(fake.result, Exception):
            raise fake.result
        return fake.result

    monkeypatch.setattr(incus.subprocess, "run", run)
    return fake


def failed(message):
    return SimpleNamespace(returncode=1, stdout="", stderr=message)


CALLS = {
    "get": lambda: incus.get("/1.0"),
    "run": lambda: incus.run("start", "lab:vm"),
    "execute": lambda: incus.execute("vm", "true", project="pod1"),
}


@pytest.mark.parametrize("call", CALLS.values(), ids=CALLS)
@pytest.mark.parametrize(
    ("result", "message"),
    [
        (failed("not authorized\n"), "not authorized"),
        (FileNotFoundError("incus"), "mgmt|FileNotFoundError"),
        (subprocess.TimeoutExpired("incus", 5), "not finish|TimeoutExpired"),
    ],
)
def test_every_failure_is_explained(call, result, message, client):
    client.result = result
    with pytest.raises(LabError, match=message):
        call()


def test_get_only_reads_from_the_lab_server(client):
    client.result.stdout = '[{"name": "pod1"}]'
    assert incus.get("/1.0/projects") == [{"name": "pod1"}]
    assert client.command == ["incus", "query", "--request", "GET", "lab:/1.0/projects"]


def test_run_never_waits_for_input(client):
    incus.run("launch", "image", "lab:vm", project="labbuild")
    assert client.options["input"] == ""
    assert client.command[-2:] == ["--project", "labbuild"]


def test_execute_keeps_its_own_options_out_of_the_command(client):
    incus.execute("vm", "ls", "--project", project="pod1")
    assert client.command == ["incus", "exec", "lab:vm", "--project", "pod1", "--", "ls", "--project"]
    assert client.options["stdin"] == subprocess.DEVNULL
