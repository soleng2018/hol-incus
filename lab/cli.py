"""Command line for labctl."""

import argparse
import sys
import tempfile
from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from pathlib import Path

from lab import certs, config, images, incus, locks, opnsense, tofu, usb
from lab.errors import LabError

DEFAULT_CONFIG = Path(__file__).parent.parent / "lab-config.yaml"

EXIT_FAILED = 1  # 2 is argparse: bad usage
EXIT_NOT_BUILT = 3
EXIT_NO_TIME = 4

RESET_MINUTES = 6


def not_built(what: str) -> int:
    print(f"labctl {what}: not built yet", file=sys.stderr)
    return EXIT_NOT_BUILT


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

    lock = locks.reading() if args.dry_run else locks.whole_lab()
    with lock, tempfile.TemporaryDirectory(prefix="labctl-") as folder:
        names = _images(settings, args)
        config_path, plan_file = args.config.resolve(), Path(folder) / "plan"
        changes = tofu.plan(config_path, plan_file, args.dry_run, names, only, replace)
        for line in tofu.summary(changes) or ["OpenTofu: nothing to change."]:
            print(line)
        lost = tofu.lost_vms(changes)
        if lost:
            print("These VMs, and everything on them, will be deleted or replaced:")
            print("\n".join(f"  {vm}" for vm in lost))
        if args.dry_run:
            _firewalls(settings, args)
            print("Dry run: nothing was changed.")
        elif lost and not args.confirm:
            raise LabError("stopped, nothing was changed. To go ahead, run the same command with --confirm")
        else:
            tofu.apply(config_path, plan_file, names)
            _firewalls(settings, args)
    return 0


def _firewalls(settings: config.Config, args: argparse.Namespace) -> None:
    """Configures every firewall. One that fails does not stop the others."""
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
        try:
            changes = opnsense.configure(settings, pod, args.config.resolve().parent, args.dry_run)
        except LabError as error:
            problems += [f"{name}: {problem}" for problem in error.problems]
            continue
        for change in changes or ["nothing to change"]:
            print(f"{name}: firewall {change}")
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
    result = 0
    for pod in pods:
        with locks.one_pod(pod):
            # Checked after waiting, when the reset would really start.
            if args.by and args.by - datetime.now(UTC) < timedelta(minutes=RESET_MINUTES):
                print(f"{pod}: not reset, under {RESET_MINUTES} minutes left", file=sys.stderr)
                result = result or EXIT_NO_TIME
            else:
                result = not_built(f"reset {pod}")
    return result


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
    return 0


def usb_list(args: argparse.Namespace) -> int:
    for line in usb.table(config.load(args.config)):
        print(line)
    return 0


def usb_check(args: argparse.Namespace) -> int:
    usb.Watchdog(config.load(args.config), args.dry_run).run()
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

    add(commands, "status", status, "show pods, USB dongles and images")
    add(commands, "validate", validate, "check lab-config.yaml without changing anything")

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
