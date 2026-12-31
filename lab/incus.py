"""Read access to the Incus API, through the client and certificate that the bootstrap set up on mgmt."""

import json
import subprocess
from typing import Any

from lab.errors import LabError

# Added by bootstrap/host-setup.sh. Named here so that no other default remote is ever used by accident.
REMOTE = "lab"


def get(path: str) -> Any:
    try:
        # Fixed program, no shell. A GET never changes the server.
        result = subprocess.run(  # noqa: S603
            ["incus", "query", "--request", "GET", f"{REMOTE}:{path}"],  # noqa: S607
            capture_output=True,
            text=True,
            timeout=60,
        )
    except (FileNotFoundError, subprocess.TimeoutExpired) as error:
        raise LabError(f"cannot ask the server for {path}: {type(error).__name__}. Run labctl on mgmt") from error
    if result.returncode:
        raise LabError(f"cannot ask the server for {path}: {result.stderr.strip()}")
    return json.loads(result.stdout)


def run(*args: str, project: str = "default", stdin: str = "", timeout: int = 600) -> str:
    """Runs an incus command that may change the server, and returns what it printed."""
    command = ["incus", *args, "--project", project]
    try:
        # Fixed program, no shell. Input is always given: some commands read YAML from it and would wait for ever.
        result = subprocess.run(  # noqa: S603
            command, input=stdin, capture_output=True, text=True, timeout=timeout
        )
    except FileNotFoundError as error:
        raise LabError("the incus client is not installed. Run labctl on mgmt") from error
    except subprocess.TimeoutExpired as error:
        raise LabError(f"incus {args[0]} did not finish within {timeout} seconds") from error
    if result.returncode:
        raise LabError(f"incus {args[0]} failed: {(result.stderr.strip() or result.stdout.strip())[-2000:]}")
    return result.stdout


def execute(vm: str, *command: str, project: str, timeout: int = 600, stdin: str | None = None) -> str:
    """Runs a command inside a VM. Secrets belong in stdin, because everybody can read a command line."""
    given = {"stdin": subprocess.DEVNULL} if stdin is None else {"input": stdin}
    try:
        # Fixed program, no shell. "--" ends the options, so --project must come before it.
        result = subprocess.run(  # noqa: S603
            ["incus", "exec", f"{REMOTE}:{vm}", "--project", project, "--", *command],  # noqa: S607
            **given,
            capture_output=True,
            text=True,
            errors="replace",
            timeout=timeout,
        )
    except (FileNotFoundError, subprocess.TimeoutExpired) as error:
        raise LabError(f"{command[0]} in {vm}: {type(error).__name__}") from error
    if result.returncode:
        raise LabError(f"{command[0]} in {vm} failed:\n{(result.stdout + result.stderr).strip()[-2000:]}")
    return result.stdout
