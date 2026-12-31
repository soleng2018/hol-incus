"""The service that resets a pod when a lab ends in the reservations app (spec 0011).

Cloudflare lets in only the app's service token. This service checks the signature itself all the same, before it reads
anything from a message. It saves each message as a job, answers at once, and runs `labctl reset` for it.
"""

import hashlib
import hmac
import json
import os
import queue
import re
import socket
import subprocess
import sys
import threading
import time
import uuid
from collections.abc import Callable
from dataclasses import asdict, dataclass, replace
from datetime import UTC, datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

from lab import cloudflare, config
from lab.errors import LabError

ADDRESS = ("127.0.0.1", 8011)
JOBS = Path("/var/lib/labctl/reset-jobs")
SERVICE = "reset-hook.service"
UNIT_FILE = Path("/etc/systemd/system") / SERVICE

MAX_BODY = 16 * 1024
MAX_AGE = 300  # Seconds that a message's time may be off, in both directions
KEEP_SECONDS = 7 * 86400
TRIES = 2
LONGEST = timedelta(minutes=20)  # From the message to a ready pod. Later, somebody who booked since may be let in
EVENTS = ("booking.ended", "booking.ended_early", "booking.moved")

WAITING, RUNNING, DONE, FAILED, SKIPPED = "waiting", "running", "done", "failed", "skipped"
NOT_READY, NO_TIME, ERROR = "not_ready", "no_time", "error"
FINAL = (DONE, FAILED, SKIPPED)

# What `labctl reset` prints when it has the pod for itself, and its exit codes.
STARTED = "reset started"
EXIT_NOT_READY = 3
EXIT_NO_TIME = 4


class BadMessage(Exception):
    """Signed by the app, but not what was agreed. The text never quotes the message."""


def now() -> str:
    return datetime.now(UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def log(text: str) -> None:
    print(text, flush=True)


# The message


def sign(secret: str, timestamp: str, content: bytes) -> str:
    """`content` is the raw body of a POST, or the path of a GET."""
    return "sha256=" + hmac.new(secret.encode(), timestamp.encode() + b"." + content, hashlib.sha256).hexdigest()


def genuine(secret: str, timestamp: str, signature: str, content: bytes, clock: float) -> bool:
    if not re.fullmatch(r"[0-9]{1,12}", timestamp):
        return False
    right = hmac.compare_digest(sign(secret, timestamp, content).encode(), signature.encode())
    return right and abs(clock - int(timestamp)) <= MAX_AGE


@dataclass(frozen=True)
class Message:
    delivery: str
    domain: str
    reset_by: str | None


def read_message(body: bytes) -> Message:
    try:
        content = json.loads(body)
        delivery, event = content["deliveryId"], content["event"]
        domain, reset_by = content["testbed"]["domain"], content["resetBy"]
    except (ValueError, KeyError, TypeError, RecursionError) as error:
        raise BadMessage("it is not JSON with the agreed fields") from error
    # The ID becomes a file name.
    if not isinstance(delivery, str) or not is_id(delivery):
        raise BadMessage("deliveryId is not a UUID")
    if event not in EVENTS:
        raise BadMessage("the event is unknown")
    if reset_by is not None:
        try:
            if datetime.fromisoformat(reset_by).tzinfo is None:
                raise BadMessage("resetBy has no time zone")
        except (ValueError, TypeError) as error:
            raise BadMessage("resetBy is not a time") from error
    return Message(delivery, domain.lower() if isinstance(domain, str) else "", reset_by)


def is_id(text: str) -> bool:
    try:
        return str(uuid.UUID(text)) == text
    except ValueError:
        return False


# The jobs


@dataclass
class Job:
    deliveryId: str  # noqa: N815 (the names of the answer)
    pod: str
    resetBy: str  # noqa: N815
    receivedAt: str  # noqa: N815
    state: str = WAITING
    reason: str | None = None
    startedAt: str | None = None  # noqa: N815
    finishedAt: str | None = None  # noqa: N815
    attempts: int = 0  # Finished ones

    def answer(self) -> dict[str, Any]:
        shown = {name: getattr(self, name) for name in ("deliveryId", "state", "reason", "startedAt", "finishedAt")}
        # Between two tries the reason of the first is known, but it is not the result yet.
        return shown if self.state in FINAL else shown | {"reason": None}


class Jobs:
    """One file per delivery, written before anything is answered or started."""

    def __init__(self, folder: Path):
        self.folder, self.lock = folder, threading.Lock()
        folder.mkdir(mode=0o700, parents=True, exist_ok=True)

    def _file(self, delivery: str) -> Path:
        return self.folder / f"{delivery}.json"

    def get(self, delivery: str) -> Job | None:
        try:
            return Job(**json.loads(self._file(delivery).read_text()))
        except FileNotFoundError:
            return None

    def save(self, job: Job) -> None:
        draft = self._file(job.deliveryId).with_suffix(".new")
        with os.fdopen(os.open(draft, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w") as file:
            json.dump(asdict(job), file)
            file.flush()
            os.fsync(file.fileno())
        draft.replace(self._file(job.deliveryId))
        folder = os.open(self.folder, os.O_RDONLY)
        try:
            os.fsync(folder)
        finally:
            os.close(folder)

    def all(self) -> list[Job]:
        """Oldest first. A damaged file is reported and left where it is."""
        found = []
        for file in self.folder.glob("*.json"):
            try:
                found.append(Job(**json.loads(file.read_text())))
            except ValueError, TypeError:
                log(f"Error: {file} is damaged and was ignored")
        return sorted(found, key=lambda job: job.receivedAt)

    def forget_old(self) -> None:
        for job in self.all():
            age = datetime.now(UTC) - datetime.fromisoformat(job.receivedAt)
            if job.state in FINAL and age.total_seconds() > KEEP_SECONDS:
                self._file(job.deliveryId).unlink(missing_ok=True)


# The resets


def run_labctl(config_path: Path, job: Job, started: Callable[[], None]) -> int:
    """Runs one reset in a process of its own, and passes on what it says. Returns its exit code."""
    command = [sys.executable, str(Path(__file__).parent.parent / "labctl"), "reset"]
    command += ["-c", str(config_path), "--pod", job.pod, "--by", job.resetBy]
    # Fixed program, no shell. The time was checked, and the pod's name comes from our own config.
    with subprocess.Popen(  # noqa: S603
        command,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        errors="replace",
        env={name: value for name, value in os.environ.items() if name != "NOTIFY_SOCKET"} | {"PYTHONUNBUFFERED": "1"},
    ) as process:
        for line in process.stdout or ():
            log(f"{job.deliveryId}: {line.rstrip()}")
            if line.rstrip() == f"{job.pod}: {STARTED}":
                started()
    return process.returncode


class Resets:
    """One worker per pod, so that a pod is never reset twice at once and pods do not wait for each other."""

    def __init__(self, jobs: Jobs, run: Callable[[Job, Callable[[], None]], int]):
        self.jobs, self.run = jobs, run
        self.queues: dict[str, queue.Queue[Job]] = {}
        self.lock = threading.Lock()
        # Copies of the jobs that are not finished, or whose end could not be saved. Newer than the files.
        self.live: dict[str, Job] = {}

    def find(self, delivery: str) -> Job | None:
        return self.live.get(delivery) or self.jobs.get(delivery)

    def _save(self, job: Job) -> None:
        """A disk error must neither cut off a reset nor hide how it ended."""
        self.live[job.deliveryId] = replace(job)
        try:
            self.jobs.save(job)
        except OSError as error:
            log(f"Error: cannot save that {job.deliveryId} is {job.state}: {error.strerror}")
            return
        if job.state in FINAL:
            del self.live[job.deliveryId]

    def resume(self) -> None:
        """Goes on where the last process stopped. A reset that was cut off starts again from the beginning."""
        for job in self.jobs.all():
            if job.state not in FINAL:
                log(f"{job.deliveryId}: {job.pod} was {job.state} when the service stopped, so its reset starts again")
                job.state = WAITING
                self._save(job)
                self.add(job)

    def add(self, job: Job) -> None:
        with self.lock:
            self.live[job.deliveryId] = replace(job)
            if job.pod not in self.queues:
                self.queues[job.pod] = queue.Queue()
                threading.Thread(target=self._work, args=(self.queues[job.pod],), daemon=True).start()
            self.queues[job.pod].put(job)

    def _work(self, waiting: queue.Queue[Job]) -> None:
        while True:
            job = waiting.get()
            try:
                self.reset(job)
            except Exception as error:  # Whatever it is, the next lab must still be reset
                log(f"Error: {job.deliveryId}: {type(error).__name__}: {error}")
                self._finish(job, FAILED, ERROR)
            finally:
                waiting.task_done()

    def _finish(self, job: Job, state: str, reason: str | None) -> None:
        job.state, job.reason, job.finishedAt = state, reason, now()
        self._save(job)
        log(f"{job.deliveryId}: {job.pod} {state}{f' ({reason})' if reason else ''}")

    def reset(self, job: Job) -> None:
        def started() -> None:
            job.state, job.startedAt = RUNNING, job.startedAt or now()
            self._save(job)

        reason = job.reason  # Of a first try, also if the service stopped after it
        while job.attempts < TRIES:
            code = self.run(job, started)
            if code == EXIT_NO_TIME:
                # Skipped means that nothing was touched. A try that failed or was cut off may have left the pod off.
                if reason or job.startedAt:
                    self._finish(job, FAILED, reason or ERROR)
                else:
                    self._finish(job, SKIPPED, NO_TIME)
                return
            job.attempts += 1
            if code == 0:
                self._finish(job, DONE, None)
                return
            reason = NOT_READY if code == EXIT_NOT_READY else ERROR
            job.reason = reason
            self._save(job)
        self._finish(job, FAILED, reason or ERROR)


# The web service


class Settings:
    """The secret and the domains, read again when the config file changes."""

    def __init__(self, path: Path):
        self.path, self.lock = path, threading.Lock()
        self.changed = path.stat().st_mtime_ns
        self._read()

    def _read(self) -> None:
        settings = config.load(self.path)
        if "reset_hook" not in settings:
            raise LabError("the reset_hook section is missing in the config")
        prefix = settings["lab"]["project_prefix"]
        self.secret: str = settings["reset_hook"]["signing_secret"]
        self.pods = {pod["testbed_domain"].lower(): f"{prefix}{pod['id']}" for pod in settings["pods"]}

    def current(self) -> tuple[str, dict[str, str]]:
        with self.lock:
            try:
                changed = self.path.stat().st_mtime_ns
                if changed != self.changed:
                    self.changed = changed
                    self._read()
                    log("The config changed and was read again")
            except (LabError, OSError) as error:
                # Half a file while it is being copied, or a mistake. The last good one still counts.
                log(f"Error: the config changed, but cannot be used: {error}")
            return self.secret, self.pods


class Handler(BaseHTTPRequestHandler):
    server: Service
    server_version, sys_version = "reset-hook", ""
    timeout = 10  # For a sender that stops half way

    def log_message(self, *_: Any) -> None:
        """Nothing by itself: a line of a request is written by whoever sent it."""

    def _answer(self, code: int, content: dict[str, Any]) -> None:
        body = json.dumps(content).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _refuse(self, code: int, error: str) -> None:
        log(f"Refused with {code}: {error}")
        self._answer(code, {"error": error})

    def _genuine(self, secret: str, content: bytes) -> bool:
        timestamp, signature = (self.headers.get(f"X-HOL-{name}", "") for name in ("Timestamp", "Signature"))
        if genuine(secret, timestamp, signature, content, time.time()):
            return True
        # Does not say which of the two is wrong.
        self._refuse(401, "bad signature or time")
        return False

    def do_GET(self) -> None:
        delivery = re.fullmatch(r"/resets/([0-9a-f-]{36})", self.path)
        if self.path != "/health" and not delivery:
            self._refuse(404, "unknown address")
            return
        secret, _ = self.server.settings.current()
        if not self._genuine(secret, self.path.encode()):
            return
        if not delivery:
            self._answer(200, {"ok": True})
            return
        job = self.server.resets.find(delivery[1]) if is_id(delivery[1]) else None
        if job:
            self._answer(200, job.answer())
        else:
            self._refuse(404, "unknown delivery")

    def do_POST(self) -> None:
        if self.path != "/resets":
            self._refuse(404, "unknown address")
            return
        length = self.headers.get("Content-Length", "")
        if not re.fullmatch(r"[0-9]{1,9}", length):
            self._refuse(411, "Content-Length is missing")
            return
        if int(length) > MAX_BODY:
            self._refuse(413, "the message is too long")
            return
        body = self.rfile.read(int(length))
        secret, pods = self.server.settings.current()
        if not self._genuine(secret, body):
            return
        try:
            message = read_message(body)
        except BadMessage as error:
            self._refuse(400, str(error))
            return
        try:
            code, job = self.server.accept(message, pods)
        except OSError as error:
            # Not saved, so not accepted. The app tries again.
            log(f"Error: cannot save {message.delivery}: {error.strerror}")
            self._answer(500, {"error": "cannot save the message"})
            return
        if job:
            self._answer(code, job.answer())
        else:
            self._refuse(code, "no pod has this domain")

    def _unknown(self) -> None:
        self._refuse(404, "unknown address")

    do_PUT = do_PATCH = do_DELETE = _unknown


class Service(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, address: tuple[str, int], settings: Settings, jobs: Jobs, resets: Resets):
        super().__init__(address, Handler)
        self.settings, self.jobs, self.resets = settings, jobs, resets

    def handle_error(self, *_: Any) -> None:
        log(f"Error: a request ended early: {type(sys.exception()).__name__}")

    def accept(self, message: Message, pods: dict[str, str]) -> tuple[int, Job | None]:
        with self.jobs.lock:
            if job := self.resets.find(message.delivery):
                if job.state not in FINAL and message.delivery not in self.resets.live:
                    # Its file was written, but then the disk failed, so the app was told to try again.
                    self.resets.add(replace(job))
                return 200, job
            pod = pods.get(message.domain)
            if not pod:
                return 404, None
            self.jobs.forget_old()
            by, latest = message.reset_by, datetime.now(UTC) + LONGEST
            if not by or datetime.fromisoformat(by) > latest:
                by = latest.isoformat(timespec="seconds")
            job = Job(message.delivery, pod, by, now())
            self.jobs.save(job)
            log(f"{job.deliveryId}: {pod} will be reset, by {by}")
            # A copy to answer with, because the worker changes the job from now on.
            answer = replace(job)
            self.resets.add(job)
        return 202, answer


def serve(config_path: Path) -> None:
    settings, jobs = Settings(config_path), Jobs(JOBS)
    resets = Resets(jobs, lambda job, started: run_labctl(config_path, job, started))
    # The address first: a second copy of the service must fail before it starts a reset.
    try:
        service = Service(ADDRESS, settings, jobs, resets)
    except OSError as error:
        raise LabError(f"cannot listen on {ADDRESS[0]}:{ADDRESS[1]}: {error.strerror}") from error
    with service:
        jobs.forget_old()
        resets.resume()
        log(f"Listening on {ADDRESS[0]}:{ADDRESS[1]} for {len(settings.pods)} pods")
        _tell_systemd()
        service.serve_forever()


def _tell_systemd() -> None:
    """`systemctl start` waits for this, so it fails if the service does."""
    if address := os.environ.get("NOTIFY_SOCKET"):
        with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as system:
            system.sendto(b"READY=1", "\0" + address[1:] if address.startswith("@") else address)


# What labctl apply calls


def switch(settings: config.Config, dry_run: bool) -> None:
    """Runs the service while the config has the section, and stops it otherwise. push.sh installs the unit."""
    wanted = "reset_hook" in settings
    # Enabled counts as on too: without its section the service stops at once, and systemd starts it again and again.
    checks = ("is-active",) if wanted else ("is-active", "is-enabled")
    on = (wanted or UNIT_FILE.exists()) and any(cloudflare.systemctl(check, "--quiet", SERVICE) for check in checks)
    if wanted == on:
        return
    if not dry_run:
        if wanted and not UNIT_FILE.exists():
            raise LabError(f"{UNIT_FILE} is missing. Run bootstrap/push.sh")
        if not cloudflare.systemctl("enable" if wanted else "disable", "--now", SERVICE):
            raise LabError(f"the reset service does not {'start' if wanted else 'stop'}. See: journalctl -u {SERVICE}")
    print(f"Reset service: {'will be ' if dry_run else ''}{'started' if wanted else 'stopped'}")
