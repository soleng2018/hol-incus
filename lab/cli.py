"""Command line for labctl. Each command is a stub until its feature is built."""

import argparse
import sys
from collections.abc import Sequence

# Not 1 (a command failed) and not 2 (argparse: bad usage).
EXIT_NOT_BUILT = 3


def not_built(args: argparse.Namespace) -> int:
    print(f"labctl {args.command_name}: not built yet", file=sys.stderr)
    return EXIT_NOT_BUILT


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="labctl", description="Build and run the IncusOS remote lab.")
    commands = parser.add_subparsers(title="commands", metavar="COMMAND", required=True)

    for name, summary in (
        ("apply", "make the lab match lab-config.yaml"),
        ("reset", "return a pod to its clean state"),
        ("status", "show pods, USB dongles and images"),
        ("validate", "check lab-config.yaml without changing anything"),
    ):
        command = commands.add_parser(name, help=summary, description=summary)
        command.set_defaults(run=not_built, command_name=name)

    usb = commands.add_parser("usb", help="usb list: show each client's USB dongle", description="USB dongles")
    usb_commands = usb.add_subparsers(title="commands", metavar="COMMAND", required=True)
    usb_list = usb_commands.add_parser("list", help="show each client's USB dongle")
    usb_list.set_defaults(run=not_built, command_name="usb list")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    return args.run(args)
