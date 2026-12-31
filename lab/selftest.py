"""Runs the automatic tests of the whole lab and writes the report (spec 0012). The tests are in labtests.py."""

import base64
import json
import re
import sys
import threading
import time
from collections.abc import Callable, Iterator, Sequence
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager, nullcontext
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from lab import golden, incus, locks, opnsense
from lab.errors import LabError

Config = dict[str, Any]

FOLDER = Path("/var/lib/labctl/selftest")
PENDING = FOLDER / "pending"

EXIT_TESTS_FAILED = 5
PASS, FAIL, NOT_RUN = "PASS", "FAIL", "NOT RUN"

SECRET_KEYS = {"password", "admin_password", "student_password", "shared_secret", "api_token", "signing_secret"}
NILE_SECONDS = 120  # A new firewall and its Nile switch need a moment to find each other

# The script comes in over standard input, because it can hold a password.
LOADER = (
    "$ProgressPreference = 'SilentlyContinue'; [Console]::InputEncoding = [Text.Encoding]::UTF8; "
    "& ([scriptblock]::Create([Console]::In.ReadToEnd()))"
)


class Failed(LabError):
    """The lab does not do what the test expects."""


class NotRun(Exception):
    """The test cannot run here. The text says why."""


@dataclass(frozen=True)
class Test:
    __test__ = False  # Not for pytest

    id: str
    title: str
    run: Callable[..., str] | None = None  # Gets the series, and the pod if `each`. Returns what it found
    each: bool = False  # Once per pod, in all pods at the same time
    limit: int = 300  # Seconds. Every command inside has its own limit too, so a test always ends
    own_locks: bool = False  # Needs the watchdog, or resets by itself
    never: str = ""  # Why it is never run by the series


@dataclass
class Result:
    test: str
    title: str
    pod: str
    result: str
    reason: str
    seconds: int


class Pod:
    """One pod, as the tests see it."""

    def __init__(self, config: Config, settings: dict[str, Any]):
        self.config, self.settings = config, settings
        self.name = f"{config['lab']['project_prefix']}{settings['id']}"
        self.clients: list[dict[str, Any]] = config["pod_template"]["clients"]
        self.uplinks: list[dict[str, Any]] = config["pod_template"]["opnsense"]["uplinks"]
        self.online = False  # At least one uplink has a Nile switch
        self.signed_in = ""  # Address of the wired client on the Nile network
        self.on_wifi = ""  # The same for the Wi-Fi client
        self.unfinished = 0  # Wi-Fi logins that got no end, and were tried again
        self.users: dict[str, dict[str, Any]] = {}  # By DHCP scope, a user that ended in it

    def __str__(self) -> str:
        return self.name

    @property
    def wired(self) -> str:
        """Name of the first wired client, or nothing."""
        return next((client["name"] for client in self.clients if client["connection"] == "wired"), "")

    @property
    def wifi(self) -> str:
        """Name of the first Wi-Fi client, or nothing."""
        return next((client["name"] for client in self.clients if client["connection"] == "wireless"), "")

    def address(self, client: dict[str, Any]) -> str:
        return golden.address(self.config, self.settings, client)

    def api(self) -> opnsense.Api:
        return opnsense.connect(self.config, self.settings)

    def windows(self, client: str, script: str, timeout: int = 60) -> str:
        """Runs PowerShell as the system account."""
        loader = base64.b64encode(LOADER.encode("utf-16-le")).decode()
        command = ("powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-EncodedCommand", loader)
        return incus.execute(client, *command, project=self.name, timeout=timeout, stdin=script).strip()

    def firewall(self, script: str, timeout: int = 60) -> str:
        return incus.execute(golden.FIREWALL, "sh", "-c", script, project=self.name, timeout=timeout).strip()


class Series:
    def __init__(self, config: Config, path: Path):
        self.config, self.path = config, path
        self.pods = [Pod(config, settings) for settings in config["pods"]]
        self.started = datetime.now(UTC)
        self.results: list[Result] = []
        self.times: list[str] = []  # Lines about the resets, for the report
        self.alone: int | None = None  # Seconds until one pod was ready by itself
        self.disturbed: str | None = None  # What the other pod noticed meanwhile. None: not measured
        self.dirty: set[str] = set()
        self.secrets = _secrets(config)
        self.leaks: set[str] = set()  # Names of settings that were seen on a command line

    # Running

    def run(self, test: Test) -> None:
        if test.never:
            self._note(test, "", NOT_RUN, test.never, 0)
        elif test.each:
            with ThreadPoolExecutor(len(self.pods)) as pool:
                list(pool.map(lambda pod: self._one(test, pod), self.pods))
        else:
            self._one(test, None)

    def _one(self, test: Test, pod: Pod | None) -> None:
        start = time.monotonic()
        try:
            with locks.one_pod(pod.name) if pod and not test.own_locks else nullcontext():
                result, reason = PASS, test.run(self, pod) if pod else test.run(self)
        except NotRun as error:
            result, reason = NOT_RUN, str(error)
        except LabError as error:
            result, reason = FAIL, str(error)
        except Exception as error:  # noqa: BLE001 One broken test must not stop the others
            result, reason = FAIL, f"the test itself broke: {type(error).__name__}: {error}"
        seconds = round(time.monotonic() - start)
        if result == PASS and seconds > test.limit:
            result, reason = FAIL, f"expected an end within {test.limit} s, but it took {seconds} s. {reason}"
        self._note(test, str(pod or ""), result, reason, seconds)

    def _note(self, test: Test, pod: str, result: str, reason: str, seconds: int) -> None:
        self.results.append(Result(test.id, test.title, pod, result, reason, seconds))
        if not test.never:
            print(self.hide(f"{result:<8} {test.id:<4} {pod:<6} {test.title}: {reason}"), flush=True)

    # Resetting

    def find_nile(self) -> None:
        """Which pods have their Nile switches. Waits a little, because a new pod may still be starting."""
        end = time.monotonic() + NILE_SECONDS

        def look(pod: Pod) -> None:
            while True:
                try:
                    pod.online = bool(golden.full_uplinks(self.config, pod.settings))
                except LabError:
                    pod.online = False
                if pod.online or time.monotonic() > end:
                    return
                time.sleep(5)

        with ThreadPoolExecutor(len(self.pods)) as pool:
            list(pool.map(look, self.pods))

    def wait_for_start(self) -> None:
        """An install restarts clients to save their clean state, so they may still be starting.

        Remote desktop can answer before the Incus agent does, and the tests need both. A pod that never gets there
        is still tested: its tests then say what is wrong.
        """
        end = time.monotonic() + golden.READY_SECONDS

        def look(pod: Pod) -> None:
            while self.not_ready(pod) or not self._agents_answer(pod):
                if time.monotonic() > end:
                    return
                time.sleep(3)

        with ThreadPoolExecutor(len(self.pods)) as pool:
            list(pool.map(look, self.pods))

    def _agents_answer(self, pod: Pod) -> bool:
        try:
            for client in self.config["pod_template"]["clients"]:
                pod.windows(client["name"], "'ready'")
        except LabError:
            return False
        return True

    def not_ready(self, pod: Pod) -> list[str]:
        """Like a normal reset. Without Nile switches there is no OSPF to wait for."""
        found = golden.not_ready(self.config, pod.name)
        return [problem for problem in found if pod.online or not problem.startswith(golden.NO_OSPF)]

    def reset(self, pod: Pod, first: Callable[[], None] | None = None) -> tuple[int, int]:
        """Seconds until the VMs were started again, and until the pod was ready.

        `first` runs with the pod already locked, so the watchdog can only repair it after the reset.
        """
        self.dirty.add(pod.name)
        pod.signed_in = pod.on_wifi = ""
        start = time.monotonic()
        with locks.one_pod(pod.name):
            if first:
                first()
            golden.reset(self.config, pod.name)
            restarted = round(time.monotonic() - start)
        while problems := self.not_ready(pod):
            if time.monotonic() - start > golden.READY_SECONDS:
                raise Failed(f"{pod}: clean, but not ready after {golden.READY_SECONDS} s: {'; '.join(problems)}")
            time.sleep(3)
        self.dirty.discard(pod.name)
        return restarted, round(time.monotonic() - start)

    def clean_up(self) -> None:
        """Every pod that a test touched goes back to its clean state, also after a failure."""
        left = [pod for pod in self.pods if pod.name in self.dirty]

        def back(series: Series, pod: Pod) -> str:
            return f"ready after {series.reset(pod)[1]} s"

        test = Test("END", "Return every pod to its clean state", back, limit=golden.READY_SECONDS, own_locks=True)
        with ThreadPoolExecutor(len(left) or 1) as pool:
            list(pool.map(lambda pod: self._one(test, pod), left))

    # Secrets

    def exposed(self, text: str) -> set[str]:
        """Names of the settings whose value is in the text."""
        return {name for name, value in self.secrets if _pattern(value).search(text)}

    def hide(self, text: str) -> str:
        for name, value in self.secrets:
            text = _pattern(value).sub(f"({name})", text)
            text = text.replace(base64.b64encode(value.encode()).decode(), f"({name})")
        return text

    def watch(self, stop: threading.Event) -> None:
        """Looks at the command lines on mgmt during the whole series."""
        while not stop.wait(0.5):
            self.leaks |= self.exposed("\n".join(_command_lines()))

    # The report

    def write(self) -> Path:
        FOLDER.mkdir(mode=0o700, parents=True, exist_ok=True)
        name = self.started.strftime("%Y-%m-%dT%H%M%SZ")
        report = FOLDER / f"{name}.md"
        (FOLDER / f"{name}.json").write_text(
            self.hide(json.dumps([asdict(result) for result in self.results], indent=1)) + "\n"
        )
        report.write_text(self.hide("\n".join(self._lines())) + "\n")
        return report

    def _lines(self) -> Iterator[str]:
        count = {kind: sum(one.result == kind for one in self.results) for kind in (PASS, FAIL, NOT_RUN)}
        yield "# Automatic lab tests"
        yield f"\nStarted {self.started:%Y-%m-%d %H:%M} UTC, {len(self.pods)} pods."
        yield f"\n**{count[PASS]} passed, {count[FAIL]} failed, {count[NOT_RUN]} did not run.**"
        yield "\nA result here is evidence. It does not tick a step in `verify.md` by itself."
        if count[FAIL]:
            yield from ("\n## Failed\n", *self._table(FAIL))
        if self.times:
            yield from ("\n## Reset times\n", *(f"- {line}" for line in self.times))
        for kind, title in ((PASS, "Passed"), (NOT_RUN, "Not run")):
            if count[kind]:
                yield from (f"\n## {title}\n", *self._table(kind))

    def _table(self, kind: str) -> Iterator[str]:
        yield from ("| Test | Pod | What | Found | Seconds |", "|---|---|---|---|---|")
        for one in self.results:
            if one.result == kind:
                reason = " ".join(one.reason.split()).replace("|", "/")
                yield f"| {one.test} | {one.pod or 'all'} | {one.title} | {reason} | {one.seconds or ''} |"


def _pattern(value: str) -> re.Pattern[str]:
    # Whole words only: some lab passwords are ordinary words, such as hello in hello_interval.
    return re.compile(rf"(?<![\w-]){re.escape(value)}(?![\w-])")


def _secrets(value: Any, path: str = "") -> list[tuple[str, str]]:
    """(name of the setting, value) of every secret in the config."""
    found = []
    entries = value.items() if isinstance(value, dict) else enumerate(value) if isinstance(value, list) else ()
    for key, item in entries:
        where = f"{path}.{key}".strip(".")
        if key in SECRET_KEYS and isinstance(item, str):
            found.append((where, item))
        found += _secrets(item, where)
    return found


def _command_lines() -> Iterator[str]:
    for path in Path("/proc").glob("[0-9]*/cmdline"):
        try:
            yield path.read_bytes().replace(b"\0", b" ").decode(errors="replace")
        except OSError:
            continue  # It has just ended


def expected(config: Config, dry_run: bool) -> bool:
    """Whether this apply ends with the series: a fresh install, or one that broke off before its series ended."""
    if not config.get("self_test", {}).get("after_fresh_install"):
        if not dry_run:
            PENDING.unlink(missing_ok=True)
        return False
    ours = re.compile(re.escape(config["lab"]["project_prefix"]) + r"\d+")
    found = incus.get("/1.0/instances?recursion=1&all-projects=true")
    fresh = not any(ours.fullmatch(vm["project"]) for vm in found)
    if fresh and not dry_run:
        FOLDER.mkdir(mode=0o700, parents=True, exist_ok=True)
        PENDING.touch()
    return fresh or PENDING.exists()


@contextmanager
def promise(test: bool) -> Iterator[None]:
    """After a fresh install that failed: says that the next one ends with the series, because that resets pods."""
    try:
        yield
    except LabError:
        if test:
            print(
                "This install did not finish. The next apply that does will run the automatic tests, "
                "which reset every pod. Let nobody use a pod before that",
                file=sys.stderr,
            )
        raise


def run(config: Config, path: Path, tests: Sequence[Test]) -> int:
    series, stop = Series(config, path), threading.Event()
    watcher = threading.Thread(target=series.watch, args=(stop,), daemon=True)
    # Shared with resets and the watchdog. Keeps `apply` away until the end.
    with locks.reading():
        watcher.start()
        try:
            series.find_nile()
            series.wait_for_start()
            for test in tests:
                series.run(test)
        finally:
            series.clean_up()
            stop.set()
            report = series.write()
    failed = sum(one.result == FAIL for one in series.results)
    print(f"{failed} failed. Report: {report}", file=sys.stderr if failed else sys.stdout)
    return EXIT_TESTS_FAILED if failed else 0
