"""Command line for labctl."""

import argparse
import sys
import tempfile
import time
from collections.abc import Sequence
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from lab import certs, cloudflare, config, golden, hook, images, incus, labtests, locks, opnsense, selftest, tofu, usb
from lab.errors import LabError

DEFAULT_CONFIG = Path(__file__).parent.parent / "lab-config.yaml"

EXIT_FAILED = 1  # 2 is argparse: bad usage
EXIT_NOT_READY = hook.EXIT_NOT_READY  # Clean, but it did not come back
EXIT_NO_TIME = hook.EXIT_NO_TIME

RESET_MINUTES = 6

DELETE_TRIES = 3


def validate(args: argparse.Namespace) -> int:
    _checked(args.config)
    print(f"{args.config} is valid.")
    return 0


def _checked(path: Path) -> config.Config:
    settings = config.load(path)
    for warning in config.check_surroundings(settings, path.resolve().parent):
        print(f"Warning: {warning}", file=sys.stderr)
    return settings


def apply(args: argparse.Namespace) -> int:
    settings = _checked(args.config)
    pods = [str(pod["id"]) for pod in settings["pods"]]
    only = None
    if args.pod:
        only = _known_pod(settings, args.pod).removeprefix(settings["lab"]["project_prefix"])
    replace = tofu.vm_addresses(settings, [only] if only else pods) if args.full_rebuild else []

    pod_id = int(only) if only else None

    test = selftest.expected(settings, args.dry_run)
    lock = locks.reading() if args.dry_run else locks.whole_lab()
    with lock, selftest.promise(test and not args.dry_run), tempfile.TemporaryDirectory(prefix="labctl-") as folder:
        try:
            cloudflare.check(settings, pod_id)
        except cloudflare.Unreachable as error:
            # Says so, but the pods do not depend on it. Tried again at the end.
            print(f"Warning: {error}. The pods come first", file=sys.stderr)
        names = _images(settings, args)
        if not args.dry_run:
            # Before the plan, because it compares with the VMs as they are.
            for vm in golden.resume([args.pod] if args.pod else config.pod_names(settings)):
                print(f"{vm}: the last apply did not finish, so its changes are made again")
        config_path, plan_file = args.config.resolve(), Path(folder) / "plan"
        changes = tofu.plan(config_path, plan_file, args.dry_run, names, only, replace)
        for line in tofu.summary(changes) or ["OpenTofu: nothing to change."]:
            print(line)
        lost = tofu.lost_vms(changes)
        if lost:
            print("These VMs, and everything on them, will be deleted or replaced:")
            print("\n".join(f"  {vm}" for vm in lost))
        if args.dry_run:
            _finish(settings, args, pod_id)
            if test:
                print("The automatic tests would run after this install.")
            print("Dry run: nothing was changed.")
        elif lost and not args.confirm:
            raise LabError("stopped, nothing was changed. To go ahead, run the same command with --confirm")
        else:
            changed = [golden.Vm(pod, name) for pod, name in tofu.changed_vms(changes)]
            for vm in changed:
                golden.begin(vm)
            try:
                _change(config_path, plan_file, names, only, replace, changes)
            except LabError:
                for vm in changed:
                    vm.start()  # In its clean state. The next apply makes the change again
                raise
            _finish(settings, args, pod_id)
    if test and not args.dry_run:
        print("The pods are built. Now the automatic tests of a fresh install (spec 0012).", flush=True)
        try:
            return selftest.run(settings, args.config.resolve(), labtests.TESTS)
        finally:
            selftest.PENDING.unlink(missing_ok=True)
    return 0


def self_test(args: argparse.Namespace) -> int:
    if args.list:
        for test in labtests.TESTS:
            print(f"{test.id:<4} {test.title}" + (f" (not run: {test.never})" if test.never else ""))
        return 0
    settings = config.load(args.config)
    if not args.confirm:
        pods = ", ".join(config.pod_names(settings))
        raise LabError(
            f"nothing was changed. The tests reset every pod several times ({pods}), so all student work is lost. "
            "To go ahead, run the same command with --confirm"
        )
    return selftest.run(settings, args.config.resolve(), labtests.TESTS)


def _change(
    config_path: Path,
    plan_file: Path,
    names: dict[str, str],
    only: str | None,
    replace: list[str],
    changes: list[dict[str, Any]],
) -> None:
    """Applies the plan. If the server got stuck deleting a VM, plans what is left and goes on."""
    allowed, before = set(tofu.lost_vms(changes)), _made() if replace else {}
    for left in reversed(range(DELETE_TRIES)):
        try:
            tofu.apply(config_path, plan_file, names)
            return
        except LabError as error:
            if not left or not tofu.stuck_delete(error):
                raise
            print("The server could not finish deleting a VM. Trying again...", flush=True)
            time.sleep(5)
            # A used plan cannot be applied twice. VMs that are new already must not be replaced once more.
            now = _made() if replace else {}
            old = {
                change["address"] for change in changes for vm in tofu.lost_vms([change])
                if vm in now and now[vm] == before.get(vm)
            }  # fmt: skip
            again = [address for address in replace if address in old]
            rest = tofu.plan(config_path, plan_file, False, names, only, again)
            if more := set(tofu.lost_vms(rest)) - allowed:
                raise LabError(
                    *error.problems, f"not tried again, because that would also delete {', '.join(sorted(more))}"
                ) from error


def _made() -> dict[str, str]:
    """When each VM was made, by pod/name."""
    return {
        f"{vm['project']}/{vm['name']}": vm["created_at"]
        for vm in incus.get("/1.0/instances?recursion=1&all-projects=true")
    }


def _finish(settings: config.Config, args: argparse.Namespace, pod_id: int | None) -> None:
    """The pods, then remote access. A problem in one does not stop the other."""
    problems = []
    for step in (
        lambda: _pods(settings, args),
        lambda: hook.switch(settings, args.dry_run),
        lambda: cloudflare.apply(settings, pod_id, args.dry_run),
    ):
        try:
            step()
        except LabError as error:
            problems += error.problems
    if problems:
        raise LabError(*problems)


def _pods(settings: config.Config, args: argparse.Namespace) -> None:
    """Configures every firewall, and saves the clean state of what is new or changed. One failure stops no other."""
    prefix, problems = settings["lab"]["project_prefix"], []
    vms = incus.get("/1.0/instances?recursion=1&all-projects=true")
    made = {vm["project"]: vm["status"] for vm in vms if vm["name"] == "opnsense"}
    for pod in settings["pods"]:
        name = f"{prefix}{pod['id']}"
        if args.pod and args.pod != name:
            continue
        if name not in made:
            print(f"{name}: the new firewall will be configured")
            continue
        if args.dry_run and made[name] != "Running":
            print(f"{name}: the firewall is off, so its settings were not compared")
            continue
        base = args.config.resolve().parent
        try:
            if args.dry_run:
                changes = opnsense.configure(settings, pod, base, dry_run=True)
            else:
                changes = golden.firewall(settings, pod, base)
            for change in changes or ["nothing to change"]:
                print(f"{name}: firewall {change}")
        except LabError as error:
            problems += [f"{name}: {problem}" for problem in error.problems]
        if args.dry_run:
            continue
        for client in settings["pod_template"]["clients"]:
            try:
                if golden.client(settings, pod, client):
                    print(f"{name}: {client['name']} clean state saved")
            except LabError as error:
                problems += error.problems
    if problems:
        raise LabError(*problems)


def _images(settings: config.Config, args: argparse.Namespace) -> dict[str, str]:
    """Builds what is missing, and returns the name of every image by kind."""
    base = args.config.resolve().parent
    if not args.dry_run:
        # First, because the Windows image contains them.
        problems = certs.problems(settings, base)
        if problems:
            raise LabError(*problems)
        certs.ensure(settings, base)
    everything = wanted = images.wanted(settings, base)
    if not args.rebuild_images:
        wanted = images.missing(wanted)
    for image in wanted:
        print(f"Image {image.alias} will be built")
    if not wanted:
        print("Images: nothing to build.")
    if not args.dry_run:
        images.build(wanted)
    return {image.kind: image.alias for image in everything}


def reset(args: argparse.Namespace) -> int:
    # No file or server checks: a missing ISO must not stop a pod from being cleaned.
    settings = config.load(args.config)
    pods = config.pod_names(settings) if args.all else [_known_pod(settings, args.pod)]
    with ThreadPoolExecutor(len(pods)) as pool:
        results = list(pool.map(lambda pod: _reset(settings, pod, args.by), pods))
    return EXIT_FAILED if EXIT_FAILED in results else max(results)


def _reset(settings: config.Config, pod: str, by: datetime | None) -> int:
    clean = False
    try:
        # The shared lock keeps `apply` away until the pod is ready. The pod's own ends earlier, for the watchdog.
        with locks.reading():
            with locks.one_pod(pod):
                # Checked after waiting, when the reset would really start.
                if by and by - datetime.now(UTC) < timedelta(minutes=RESET_MINUTES):
                    print(f"{pod}: not reset, under {RESET_MINUTES} minutes left", file=sys.stderr)
                    return EXIT_NO_TIME
                start = time.monotonic()
                print(f"{pod}: {hook.STARTED}", flush=True)
                unfinished = golden.reset(settings, pod)
                print(f"{pod}: clean and restarted after {time.monotonic() - start:.0f} s", flush=True)
            for vm in unfinished:
                print(f"{vm}: clean, but its last change is missing. Run labctl apply again", file=sys.stderr)
            clean = True
            golden.wait_until_ready(settings, pod)
            print(f"{pod}: ready after {time.monotonic() - start:.0f} s", flush=True)
    except LabError as error:
        for problem in error.problems:
            print(f"Error: {problem}", file=sys.stderr)
        return EXIT_NOT_READY if clean else EXIT_FAILED
    return 0


def _known_pod(settings: config.Config, pod: str) -> str:
    known = config.pod_names(settings)
    if pod not in known:
        raise LabError(f"there is no pod {pod}. Known pods: {', '.join(known)}")
    return pod


def status(args: argparse.Namespace) -> int:
    settings = config.load(args.config)
    live = {
        (vm["project"], vm["name"]): vm["status"] for vm in incus.get("/1.0/instances?recursion=1&all-projects=true")
    }
    names = ["opnsense", *(client["name"] for client in settings["pod_template"]["clients"])]
    for pod in config.pod_names(settings):
        for name in names:
            print(f"{pod:<8} {name:<20} {live.get((pod, name), 'not created')}")
    wanted = images.wanted(settings, args.config.resolve().parent)
    missing = images.missing(wanted)
    for image in wanted:
        print(f"{'image':<8} {image.alias:<32} {'not built' if image in missing else 'ready'}")
    for line in usb.table(settings):
        print(f"{'dongle':<8} {line}")
    for pod_id, name, address in cloudflare.links(settings):
        print(f"{'link':<8} {settings['lab']['project_prefix']}{pod_id:<6} {name:<20} {address}")
    return 0


def usb_list(args: argparse.Namespace) -> int:
    for line in usb.table(config.load(args.config)):
        print(line)
    return 0


def usb_check(args: argparse.Namespace) -> int:
    usb.Watchdog(config.load(args.config), args.dry_run).run()
    return 0


def reset_hook(args: argparse.Namespace) -> int:
    hook.serve(args.config.resolve())
    return 0


def _time(text: str) -> datetime:
    time = datetime.fromisoformat(text)
    if time.tzinfo is None:
        raise argparse.ArgumentTypeError("needs a time zone, for example 2027-01-04T18:25:00Z")
    return time


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="labctl", description="Build and run the IncusOS remote lab.")
    commands = parser.add_subparsers(title="commands", metavar="COMMAND", required=True)

    def add(group, name, run, summary):
        command = group.add_parser(name, help=summary, description=summary)
        command.add_argument("-c", "--config", type=Path, default=DEFAULT_CONFIG, metavar="FILE")
        command.set_defaults(run=run)
        return command

    command = add(commands, "apply", apply, "make the lab match lab-config.yaml")
    command.add_argument("--dry-run", action="store_true", help="show what would change, and change nothing")
    command.add_argument("--pod", metavar="podN", help="only this pod")
    command.add_argument("--rebuild-images", action="store_true", help="build all images again")
    command.add_argument("--full-rebuild", action="store_true", help="delete and create every pod. Needs --confirm")
    command.add_argument("--confirm", action="store_true", help="allow VMs to be deleted or replaced")

    command = add(commands, "reset", reset, "return a pod to its clean state")
    which = command.add_mutually_exclusive_group(required=True)
    which.add_argument("--pod", metavar="podN")
    which.add_argument("--all", action="store_true")
    command.add_argument(
        "--by", type=_time, metavar="TIME", help=f"do not start with under {RESET_MINUTES} minutes left until TIME"
    )

    command = add(commands, "selftest", self_test, "test the whole lab. Resets every pod. Needs --confirm")
    command.add_argument("--confirm", action="store_true", help="allow every pod to be reset several times")
    command.add_argument("--list", action="store_true", help="only show the tests")

    add(commands, "status", status, "show pods, USB dongles, images and the links for people")
    add(commands, "validate", validate, "check lab-config.yaml without changing anything")

    add(commands, "reset-hook", reset_hook, "wait for messages of the reservations app. The service runs this")

    dongles = commands.add_parser("usb", help="usb list: show each client's USB dongle", description="USB dongles")
    usb_commands = dongles.add_subparsers(title="commands", metavar="COMMAND", required=True)
    add(usb_commands, "list", usb_list, "show each client's USB dongle")
    command = add(usb_commands, "check", usb_check, "give dongles back to their clients. The watchdog runs this")
    command.add_argument("--dry-run", action="store_true", help="show what would change, and change nothing")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if getattr(args, "full_rebuild", False) and not (args.confirm or args.dry_run):
        parser.error("--full-rebuild deletes every pod, so it also needs --confirm")
    try:
        return args.run(args)
    except LabError as error:
        for problem in error.problems:
            print(f"Error: {problem}", file=sys.stderr)
        return EXIT_FAILED
