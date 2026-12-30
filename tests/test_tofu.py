import json
from types import SimpleNamespace

import pytest

from lab import tofu
from lab.errors import LabError


def test_plan_and_apply_get_the_same_variables(monkeypatch, tmp_path):
    seen = {}

    def run(command, env, **_):
        seen[command[2]] = {name: value for name, value in env.items() if name.startswith("TF_VAR_")}
        return SimpleNamespace(returncode=0, stdout="{}", stderr="")

    monkeypatch.setattr(tofu.subprocess, "run", run)
    images = {"windows": "win11-golden-0123456789ab"}
    tofu.plan(tmp_path / "config", tmp_path / "plan", False, images)
    tofu.apply(tmp_path / "config", tmp_path / "plan", images)
    assert "win11-golden-0123456789ab" in seen["plan"]["TF_VAR_images"]
    assert seen["apply"] == seen["plan"]


def test_one_pod_includes_everything_that_pods_share(monkeypatch, tmp_path):
    calls = []
    monkeypatch.setattr(tofu, "_run", lambda _, *args, **__: calls.append(args) or "{}")
    tofu.plan(tmp_path / "config", tmp_path / "plan", False, {}, only="1")
    targets = {arg.removeprefix("-target=") for arg in calls[1] if arg.startswith("-target=")}
    module = (tofu.MODULE / "main.tf").read_text()
    shared = {".".join(line.split('"')[1::2]) for line in module.splitlines() if line.startswith("resource ")}
    assert targets == {'module.pod["1"]', *shared}


@pytest.mark.parametrize(
    ("result", "message"),
    [
        (SimpleNamespace(returncode=1, stdout="", stderr="state is locked\n"), "tofu plan failed:\nstate is locked"),
        (FileNotFoundError("tofu"), "not installed"),
    ],
)
def test_failures_are_explained(result, message, monkeypatch, tmp_path):
    def run(command, **_):
        if isinstance(result, Exception):
            raise result
        return result if command[2] == "plan" else SimpleNamespace(returncode=0, stdout="", stderr="")

    monkeypatch.setattr(tofu.subprocess, "run", run)
    with pytest.raises(LabError, match=message):
        tofu.plan(tmp_path / "config", tmp_path / "plan", False, {})


def test_plan_leaves_out_what_stays_the_same(monkeypatch, tmp_path):
    """covers: 0006 AC-5"""
    changes = [{"address": action, "change": {"actions": [action]}} for action in ("no-op", "read", "update")]
    monkeypatch.setattr(tofu, "_run", lambda _, *args, **__: json.dumps({"resource_changes": changes}))
    assert [change["address"] for change in tofu.plan(tmp_path, tmp_path, False, {})] == ["update"]


def test_dry_run_takes_no_lock(monkeypatch, tmp_path):
    calls = []
    monkeypatch.setattr(tofu, "_run", lambda _, *args, **__: calls.append(args) or "{}")
    tofu.plan(tmp_path, tmp_path, True, {})
    assert "-lock=false" in calls[1]


STUCK = """tofu apply failed:
\x1b[31m│\x1b[0m \x1b[0m\x1b[0mError deleting storage volume: Failed to remove
\x1b[31m│\x1b[0m \x1b[0m'/var/lib/incus/storage-pools/local/virtual-machines/pod2_opnsense': remove
\x1b[31m│\x1b[0m \x1b[0m/var/lib/incus/storage-pools/local/virtual-machines/pod2_opnsense:
\x1b[31m│\x1b[0m \x1b[0mdirectory not
\x1b[31m│\x1b[0m \x1b[0mempty
\x1b[31m╵\x1b[0m\x1b[0m"""


@pytest.mark.parametrize(
    ("text", "stuck"),
    [
        (STUCK, True),
        (STUCK.replace("virtual-machines", "custom"), False),
        ("tofu apply failed:\nError: Failed to remove '/etc/x': directory not empty", False),
        ("tofu apply failed:\nError: Instance is running", False),
    ],
)
def test_only_the_known_delete_fault_is_recognised(text, stuck):
    assert tofu.stuck_delete(LabError(text)) is stuck
