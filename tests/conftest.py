import copy
from pathlib import Path

import pytest
import yaml

from lab import incus

ROOT = Path(__file__).parent.parent
MANAGEMENT_MAC = "02:00:00:00:00:01"


def fill(value, key=""):
    """Replaces every placeholder, as the user would."""
    if isinstance(value, dict):
        return {name: fill(item, name) for name, item in value.items()}
    if isinstance(value, list):
        return [fill(item, key) for item in value]
    if isinstance(value, str) and ("REPLACE" in value or "CHANGE_ME" in value):
        return {
            "trunk_mac": "02:00:00:00:00:02",
            "usb_ids": "0bda:8153",
            "nile_infra_subnets": "172.20.0.0/24",
        }.get(key, "filled-in-secret-value")
    return value


@pytest.fixture(params=["lab-config.yaml.example", "lab-config.dev.yaml.example"])
def example(request):
    return fill(yaml.safe_load((ROOT / request.param).read_text()))


@pytest.fixture
def settings():
    return fill(yaml.safe_load((ROOT / "lab-config.yaml.example").read_text()))


@pytest.fixture
def write(tmp_path):
    """Writes a config, with the files it refers to beside it."""
    for name in (
        "isos/Win11_24H2_x64.iso",
        "isos/virtio-win.iso",
        "certs/ca.pem",
        "certs/server.crt",
        "certs/server.key",
    ):
        (tmp_path / name).parent.mkdir(exist_ok=True)
        (tmp_path / name).touch()
    (tmp_path / "windows-assets").mkdir()

    def write(config):
        path = tmp_path / "lab-config.yaml"
        path.write_text(config if isinstance(config, str) else yaml.safe_dump(copy.deepcopy(config)))
        path.chmod(0o600)
        return path

    return write


@pytest.fixture
def server(monkeypatch):
    """A made up server. Any path that is not listed fails the test."""
    answers = {
        "/os/1.0/system/network": {
            "state": {
                "interfaces": {
                    "eno1": {"hwaddr": MANAGEMENT_MAC, "addresses": ["192.168.1.10"]},
                    "trunk": {"hwaddr": "02:00:00:00:00:02", "addresses": None},
                }
            }
        },
        "/1.0/resources": {"memory": {"total": 128 * 1024**3}, "cpu": {"total": 32}},
        "/1.0/instances?recursion=1&all-projects=true": [
            {"project": "pod1", "name": "opnsense", "status": "Running"},
            {"project": "default", "name": "win-wifi-1", "status": "Running"},
        ],
    }
    monkeypatch.setattr(incus, "get", answers.__getitem__)
    return answers
