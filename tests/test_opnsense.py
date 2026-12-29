import pytest

from lab import opnsense
from lab.errors import LabError


class FakeApi:
    """One list of rules, with choices shown the way OPNsense shows them."""

    def __init__(self, *rows):
        self.rows = {f"u{index}": row for index, row in enumerate(rows)}
        self.posts = []

    def get(self, path):
        row = dict(self.rows[path.rpartition("/")[2]])
        row["interface"] = {name: {"selected": int(name in row["interface"].split(","))} for name in ("opt1", "opt2")}
        return {"rule": row}

    def post(self, path, body=None):
        if "/search_" in path:
            return {"rows": [{"uuid": uuid, **row} for uuid, row in self.rows.items()]}
        self.posts.append(path.removeprefix("firewall/filter/"))
        return {"result": "deleted" if "/del_" in path else "saved"}


def rule(name, interface="opt1,opt2", action="pass"):
    return {"description": name, "interface": interface, "action": action}


def sync(api, wanted, dry_run=False):
    firewall = opnsense.Firewall(api, dry_run)
    names = opnsense.item_names("rule")
    changed = firewall.items(
        "firewall/filter",
        names,
        "rule",
        "description",
        wanted,
        "rule",
        lambda row: row["description"].startswith("LAB-"),
    )
    return changed, firewall.changes


def test_same_settings_change_nothing():
    api = FakeApi(rule("LAB-a"))
    assert sync(api, [rule("LAB-a", interface="opt2,opt1")]) == (False, [])
    assert api.posts == []


def test_adds_changes_and_removes_only_what_is_ours():
    api = FakeApi(rule("LAB-a"), rule("LAB-old"), rule("Block Wi-Fi to wired ping", action="block"))
    changed, names = sync(api, [rule("LAB-a", action="block"), rule("LAB-new")])
    assert changed and names == ["rule LAB-a: changed", "rule LAB-new: added", "rule LAB-old: removed"]
    assert api.posts == ["set_rule/u0", "add_rule", "del_rule/u1"]


def test_dry_run_reports_but_writes_nothing():
    api = FakeApi()
    assert sync(api, [rule("LAB-a")], dry_run=True) == (True, ["rule LAB-a: added"])
    assert api.posts == []


def test_refusal_never_shows_the_values(monkeypatch):
    api = FakeApi()
    refusal = {"result": "failed", "validations": {"user.password": "too short"}}
    monkeypatch.setattr(api, "post", lambda path, body=None: {"rows": []} if "/search_" in path else refusal)
    with pytest.raises(LabError, match="too short") as error:
        sync(api, [rule("LAB-a", action="hunter2")])
    assert "hunter2" not in str(error.value)


def test_nile_traffic_covers_uplinks_and_the_users_subnets(settings):
    assert opnsense._nile_infra(settings) == ["172.16.250.0/30", "172.16.1.0/30", "172.20.0.0/24"]
