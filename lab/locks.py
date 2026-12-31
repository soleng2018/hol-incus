"""Two levels of locks, so that nothing touches a pod twice at once (spec 0004). A third, `disks`, is held briefly.

`apply` holds the global lock alone. `reset` shares it with other resets and holds its own pod's lock alone.
The kernel drops a lock when its process ends, so a crash never leaves one behind.
"""

import fcntl
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import TextIO

from lab.errors import LabError

LOCK_DIR = Path("/run/labctl")


def _open(name: str) -> TextIO:
    path = LOCK_DIR / f"{name}.lock"
    try:
        LOCK_DIR.mkdir(mode=0o700, parents=True, exist_ok=True)
        return path.open("a")
    except OSError as error:
        raise LabError(f"cannot open {path}: {error.strerror}. Run labctl as root on mgmt") from error


@contextmanager
def _hold(name: str, mode: int) -> Iterator[None]:
    with _open(name) as file:
        try:
            fcntl.flock(file, mode | fcntl.LOCK_NB)
        except BlockingIOError:
            print(f"Waiting for another labctl command to finish ({name} lock)...", flush=True)
            fcntl.flock(file, mode)
        yield


@contextmanager
def whole_lab() -> Iterator[None]:
    with _hold("global", fcntl.LOCK_EX):
        yield


@contextmanager
def reading() -> Iterator[None]:
    """For a dry run: waits for a running `apply`, but never for a reset."""
    with _hold("global", fcntl.LOCK_SH):
        yield


@contextmanager
def one_pod(pod: str) -> Iterator[None]:
    with _hold("global", fcntl.LOCK_SH), _hold(pod, fcntl.LOCK_EX):
        yield


@contextmanager
def no_apply() -> Iterator[bool]:
    """The same lock as `reading`, without waiting. Says whether it got it."""
    with _open("global") as everything:
        try:
            fcntl.flock(everything, fcntl.LOCK_SH | fcntl.LOCK_NB)
        except BlockingIOError:
            yield False
            return
        yield True


@contextmanager
def free_pod(pod: str) -> Iterator[bool]:
    """The same locks as `one_pod`, without waiting. Says whether it got them."""
    with _open("global") as everything, _open(pod) as own:
        try:
            fcntl.flock(everything, fcntl.LOCK_SH | fcntl.LOCK_NB)
            fcntl.flock(own, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            yield False
            return
        yield True


@contextmanager
def disks(starting: bool) -> Iterator[None]:
    """Keeps the start of a VM apart from every stop and restore, in all pods. Held only for that one command.

    After a stop, Incus waits until the path of the disk, for example /dev/zd16, is gone. A VM that starts at that
    moment can get the same number. Incus then waits 5 minutes for a disk that is in use, and the stop fails.
    Stops and restores can run together. Starts go one by one, about a second each.
    """
    with _open("disks") as file:
        fcntl.flock(file, fcntl.LOCK_EX if starting else fcntl.LOCK_SH)
        yield
