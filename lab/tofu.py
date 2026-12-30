"""Runs OpenTofu, and stops a plan that would delete a VM without --confirm."""

import json
import os
import re
import subprocess
from pathlib import Path
from typing import Any

from lab.errors import LabError

MODULE = Path(__file__).parent.parent / "tofu"
STATE_DIR = Path("/var/lib/labctl/tofu")
VM_TYPE = "incus_instance"
SHARED = ["incus_network_acl.client", "incus_network_acl.firewall"]


def _run(config_path: Path, *args: str, images: dict[str, str] | None = None) -> str:
    # Reach the module as var.config_file and var.images.
    values = {"TF_VAR_config_file": str(config_path), "TF_VAR_images": json.dumps(images or {})}
    env = {**os.environ, **values, "TF_IN_AUTOMATION": "1"}
    try:
        # Fixed program, no shell.
        result = subprocess.run(  # noqa: S603
            ["tofu", f"-chdir={MODULE}", *args],  # noqa: S607
            env=env,
            capture_output=True,
            text=True,
        )
    except FileNotFoundError as error:
        raise LabError("OpenTofu is not installed. Run labctl on mgmt") from error
    if result.returncode:
        raise LabError(f"tofu {args[0]} failed:\n{result.stderr.strip()}")
    return result.stdout


def plan(
    config_path: Path,
    plan_file: Path,
    dry_run: bool,
    images: dict[str, str],
    only: str | None = None,
    replace: list[str] | None = None,
) -> list[dict[str, Any]]:
    """Writes the plan to plan_file, which holds secrets, and returns the changes in it.

    `only` is one pod's ID. `replace` lists VMs, as resource addresses, to create again even if nothing changed.
    """
    _run(config_path, "init", "-input=false", "-lockfile=readonly")
    lock = ["-lock=false"] if dry_run else []
    # Without naming the shared parts, OpenTofu plans their changes, then leaves them out of the apply without an error.
    scope = [f"-target={address}" for address in (f'module.pod["{only}"]', *SHARED)] if only else []
    again = [f"-replace={address}" for address in replace or []]
    _run(config_path, "plan", "-input=false", *lock, *scope, *again, f"-out={plan_file}", images=images)
    shown = json.loads(_run(config_path, "show", "-json", str(plan_file)))
    changes = shown.get("resource_changes", [])
    return [change for change in changes if set(change["change"]["actions"]) - {"no-op", "read"}]


def apply(config_path: Path, plan_file: Path, images: dict[str, str]) -> None:
    """Applies exactly the plan that was inspected. OpenTofu insists on the same variables again."""
    _run(config_path, "apply", "-input=false", str(plan_file), images=images)


def stuck_delete(error: LabError) -> bool:
    """Whether the server failed to remove a VM's folder because something asked for its state at that moment.

    A fault in Incus 7.8 (lxc/incus#3678). The disk is gone by then, and deleting the VM again works.
    OpenTofu asks for the state itself just before it deletes, so this is common for a running firewall.
    """
    # OpenTofu colours its errors, frames them and breaks the lines anywhere.
    text = " ".join(re.sub(r"\x1b\[[0-9;]*m|[│╷╵]", " ", str(error)).split())
    return re.search(r"Failed to remove '[^']*/virtual-machines/[^']*': .*?directory not empty", text) is not None


def vm_addresses(config: dict[str, Any], pods: list[str]) -> list[str]:
    """Resource addresses of every VM in these pods, given by ID."""
    names = ["firewall", *(f'client["{client["name"]}"]' for client in config["pod_template"]["clients"])]
    return [f'module.pod["{pod}"].{VM_TYPE}.{name}' for pod in pods for name in names]


def summary(changes: list[dict[str, Any]]) -> list[str]:
    """One line per change. Never the values, which include passwords."""
    words = {"create": "will be created", "update": "will be changed", "delete": "will be deleted"}
    lines = []
    for change in changes:
        actions = change["change"]["actions"]
        word = "will be replaced" if len(actions) > 1 else words.get(actions[0], actions[0])
        lines.append(f"{change['address']} {word}")
    return lines


def lost_vms(changes: list[dict[str, Any]]) -> list[str]:
    """VMs that the plan deletes or replaces, as pod/name."""
    return [
        f"{change['change']['before'].get('project') or 'default'}/{change['change']['before']['name']}"
        for change in changes
        if change["type"] == VM_TYPE and "delete" in change["change"]["actions"]
    ]


def changed_vms(changes: list[dict[str, Any]]) -> list[tuple[str, str]]:
    """(pod, name) of the VMs that get other settings. Being switched off is not a setting."""
    result = []
    for change in changes:
        before, after = change["change"]["before"], change["change"].get("after") or {}
        unknown = change["change"].get("after_unknown") or {}
        if change["type"] != VM_TYPE or change["change"]["actions"] != ["update"]:
            continue
        # An unknown value is only reported back by the server.
        settings = {key for key, value in after.items() if value != before.get(key) and unknown.get(key) is not True}
        if settings - {"running"}:
            result.append((before.get("project") or "default", before["name"]))
    return result
