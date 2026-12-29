#!/usr/bin/env python3
"""Makes pod firewall web pages reachable on this machine, through mgmt. Pod 1 is port 8441, pod 2 is 8442, and so on.

Usage: LAB_REMOTE=<remote> bootstrap/open-firewall.py [pod ...]
Listens on 127.0.0.1 only and changes nothing on the server. Stop it with Ctrl+C.
"""

import asyncio
import os
import sys

REMOTE = os.environ.get("LAB_REMOTE", "").rstrip(":")


async def copy(reader, writer):
    try:
        while data := await reader.read(65536):
            writer.write(data)
            await writer.drain()
    except ConnectionError:
        pass
    finally:
        writer.close()


def handler(pod):
    async def handle(reader, writer):
        relay = await asyncio.create_subprocess_exec(
            "incus", "exec", f"{REMOTE}:mgmt", "-T", "--", "nc", "-N", f"10.250.{pod}.1", "443",
            stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL,
        )  # fmt: skip
        await asyncio.gather(copy(reader, relay.stdin), copy(relay.stdout, writer))
        await relay.wait()

    return handle


async def main():
    if not REMOTE:
        sys.exit("Set LAB_REMOTE to the name of your Incus remote")
    pods = [int(text) for text in sys.argv[1:]] or [1]
    servers = [await asyncio.start_server(handler(pod), "127.0.0.1", 8440 + pod) for pod in pods]
    for pod in pods:
        print(f"Pod {pod}: https://localhost:{8440 + pod}", flush=True)
    await asyncio.gather(*(server.serve_forever() for server in servers))


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        pass
