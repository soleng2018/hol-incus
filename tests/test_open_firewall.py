"""The relay to a firewall web page, with a stand in for the incus program."""

import asyncio
import importlib.util
import os
import subprocess
import sys
from pathlib import Path

import pytest

SCRIPT = Path(__file__).parent.parent / "bootstrap/open-firewall.py"


@pytest.fixture
def relay(monkeypatch, tmp_path):
    """Loads the script. The stand in writes its arguments down, then sends everything back."""
    program = tmp_path / "incus"
    program.write_text(f'#!/bin/sh\necho "$@" > {tmp_path}/arguments\nexec cat\n')
    program.chmod(0o755)
    monkeypatch.setenv("PATH", f"{tmp_path}:{os.environ['PATH']}")
    monkeypatch.setenv("LAB_REMOTE", "server:")
    spec = importlib.util.spec_from_file_location("open_firewall", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


async def talk(handle, *messages):
    """Opens one connection per message, all at once, and returns the answers."""
    server = await asyncio.start_server(handle, "127.0.0.1", 0)

    async def one(message):
        reader, writer = await asyncio.open_connection(*server.sockets[0].getsockname())
        writer.write(message)
        writer.write_eof()
        answer = await reader.read()
        writer.close()
        return answer

    async with asyncio.timeout(20):
        answers = await asyncio.gather(*(one(message) for message in messages))
    server.close()
    return answers


def test_passes_everything_both_ways(relay):
    big = os.urandom(300_000)
    assert asyncio.run(talk(relay.handler(1), big)) == [big]


def test_several_connections_stay_apart(relay):
    # A browser opens many at once.
    messages = [bytes([number]) * 1000 for number in range(6)]
    assert asyncio.run(talk(relay.handler(1), *messages)) == messages


def test_reaches_the_right_pod_through_mgmt(relay, tmp_path):
    asyncio.run(talk(relay.handler(2), b"x"))
    assert (tmp_path / "arguments").read_text().split() == "exec server:mgmt -T -- nc -N 10.250.2.1 443".split()


def test_listens_on_this_machine_only(relay, monkeypatch, capsys):
    opened = []

    class Server:
        async def serve_forever(self):
            pass

    async def start(_, address, port):
        opened.append((address, port))
        return Server()

    monkeypatch.setattr(relay.asyncio, "start_server", start)
    monkeypatch.setattr(sys, "argv", ["open-firewall.py", "1", "2"])
    asyncio.run(relay.main())
    assert opened == [("127.0.0.1", 8441), ("127.0.0.1", 8442)]
    assert "https://localhost:8442" in capsys.readouterr().out


def test_says_when_the_remote_is_not_set():
    result = subprocess.run([sys.executable, SCRIPT], env={}, capture_output=True, text=True, timeout=20)
    assert result.returncode == 1 and "LAB_REMOTE" in result.stderr
