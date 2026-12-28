import subprocess
from pathlib import Path

import pytest

from lab.cli import EXIT_NOT_BUILT, main

ROOT = Path(__file__).parent.parent


def test_help_lists_every_command():
    # Runs the real executable from another folder, as it will be on mgmt.
    result = subprocess.run([ROOT / "labctl", "--help"], capture_output=True, text=True, cwd="/")
    assert result.returncode == 0
    for name in ("apply", "reset", "status", "validate", "usb list"):
        assert name in result.stdout


@pytest.mark.parametrize("command", ["apply", "reset", "status", "validate", "usb list"])
def test_unbuilt_commands_fail_clearly(command, capsys):
    assert main(command.split()) == EXIT_NOT_BUILT
    assert f"{command}: not built yet" in capsys.readouterr().err


@pytest.mark.parametrize("argv", [[], ["usb"], ["nonsense"]])
def test_bad_usage_is_rejected(argv):
    with pytest.raises(SystemExit) as error:
        main(argv)
    assert error.value.code == 2
