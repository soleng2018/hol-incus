"""The whole firewall setup against a made up firewall that remembers what it is given (spec 0007)."""

import json
from collections import Counter

import pytest
import requests

from lab import images, incus, opnsense
from lab.errors import LabError

# What the real firewall takes but does not give back.
UNREADABLE = {"auth/user": {"password"}} | dict.fromkeys(
    ["trust/ca", "trust/cert"], {"action", "crt_payload", "prv_payload"}
)


class FakeFirewall:
    """Answers like the OPNsense API, at the level of HTTP paths."""

    def __init__(self):
        self.lists = {}  # (area, item) -> {uuid: row}
        self.forms = {}  # area -> settings
        self.writes = []
        self.reloads = []
        self.lists["interfaces/assignment", "item"] = {"mgmt": {"if": "vtnet0", "identifier": "lan"}}
        self.web_names = ""

    def execute(self, vm, *command, project, timeout):
        """What runs inside the firewall instead of through its API."""
        assert (vm, project) == ("opnsense", "pod1")
        if command[:2] == ("configctl", "webgui"):
            self.reloads.append("webgui")
        elif command[2] == opnsense.WRITE_WEB_NAMES:
            self.web_names = command[4]
            self.writes.append("web names")
        return self.web_names

    def rows(self, area, item="", key="description"):
        return {row[key]: row for row in self.lists.get((area, item), {}).values()}

    def ask(self, method, path, json=None):
        area, call, uuid = self._split(path)
        verb, _, item = call.partition("_")
        item = item.removesuffix("s")
        if call in ("reconfigure", "apply"):
            self.reloads.append(area.split("/")[0])
            return {"status": "ok"}
        if method == "GET" and not uuid:
            return Form(self.forms.get(area, {}))
        rows = self.lists.setdefault((area, item), {})
        if verb == "search":
            return {"rows": [{"uuid": uuid, "refid": f"ref-{uuid}", **row} for uuid, row in rows.items()]}
        if method == "GET":
            return Form(rows[uuid])
        self.writes.append(path)
        if verb == "del":
            del rows[uuid]
            return {"result": "deleted"}
        ((_, body),) = json.items()
        if verb == "set" and not uuid:
            self.forms.setdefault(area, {}).update(body)
            return {"result": "saved"}
        uuid = uuid or f"{area}-{item}-{len(self.writes)}"
        row = rows.setdefault(uuid, {"identifier": f"opt{len(rows)}"} if area == "interfaces/assignment" else {})
        row.update({name: value for name, value in body.items() if name not in UNREADABLE.get(area, ())})
        return {"result": "saved"}

    @staticmethod
    def _split(path):
        parts = path.split("/")
        return "/".join(parts[:2]), parts[2], "/".join(parts[3:])


class Form(dict):
    """The one section of an answer, whatever it is called."""

    def __init__(self, values):
        super().__init__()
        self.values_ = values

    def __missing__(self, section):
        return self.values_


@pytest.fixture
def firewall(monkeypatch):
    fake = FakeFirewall()
    api = opnsense.Api("192.0.2.1", "key", "secret")
    monkeypatch.setattr(api, "_ask", fake.ask)
    monkeypatch.setattr(opnsense, "connect", lambda *_: api)
    monkeypatch.setattr(incus, "execute", fake.execute)
    return fake


@pytest.fixture
def lab(settings, tmp_path, firewall):
    (tmp_path / "certs").mkdir()
    for name in ("ca.pem", "server.crt", "server.key"):
        (tmp_path / "certs" / name).write_text(name)

    def configure(dry_run=False):
        firewall.writes.clear()
        firewall.reloads.clear()
        return opnsense.configure(settings, settings["pods"][0], tmp_path, dry_run)

    configure.settings = settings
    configure.template = settings["pod_template"]["opnsense"]
    configure.images = settings["images"]["opnsense"]
    configure.base = tmp_path
    return configure


def test_second_run_changes_and_reloads_nothing(lab, firewall):
    assert lab()
    assert lab() == []
    assert firewall.writes == [] and firewall.reloads == []


def test_dry_run_on_a_new_firewall_writes_nothing(lab, firewall):
    changes = lab(dry_run=True)
    assert changes[-1] == "everything else: will be configured"
    assert firewall.writes == [] and firewall.reloads == []


def test_dry_run_on_a_configured_firewall_names_the_change_only(lab, firewall):
    lab()
    lab.template["dhcp"]["dns"] = ["9.9.9.9"]
    scopes = [f"DHCP scope 192.168.{net}.0/24: changed" for net in (18, 19, 20)]
    assert lab(dry_run=True) == ["alias HOST_DNS: changed", *scopes]
    assert firewall.writes == [] and firewall.reloads == []


def test_web_page_accepts_exactly_the_name_for_remote_access(lab, firewall):
    """covers: 0010 AC-1"""
    lab.settings["cloudflare"]["site"] = "dev"
    lab()
    assert firewall.web_names == "dev-pod1-fw.example.com" and firewall.reloads[-1] == "webgui"
    lab.settings["cloudflare"]["enabled"] = False
    assert lab(dry_run=True) == ["web page: host name for remote access"] and firewall.writes == []
    lab()
    assert firewall.web_names == "" and firewall.writes == ["web names"]
    del lab.settings["cloudflare"]
    assert lab() == []


# Routing


def test_ospf_talks_on_uplinks_and_only_announces_the_services(lab, firewall):
    """covers: 0007 AC-1"""
    lab()
    ports = firewall.rows("quagga/ospfsettings", "interface", "interfacename")
    assert {name: row["passive"] for name, row in ports.items()} == {"opt1": "0", "opt2": "0", "opt3": "1", "opt4": "1"}
    assert firewall.rows("core/tunables", "item", "tunable")["net.route.multipath"]["value"] == "1"


def test_two_switches_use_all_four_uplinks(lab, firewall):
    """covers: 0007 AC-1"""
    lab.template["uplinks"] += [
        {"name": "uplink3", "ip": "172.16.251.1/30", "peer": "nile-sw2"},
        {"name": "uplink4", "ip": "172.16.2.1/30", "peer": "nile-sw2"},
    ]
    lab()
    ports = firewall.rows("quagga/ospfsettings", "interface", "interfacename")
    assert [name for name, row in ports.items() if row["passive"] == "0"] == ["opt1", "opt2", "opt3", "opt4"]
    assert firewall.rows("firewall/group", "item", "ifname")["SWITCH_ECMP"]["members"] == "opt1,opt2,opt3,opt4"
    assert lab() == []


def test_new_timers_reload_only_routing(lab, firewall):
    """covers: 0007 AC-12"""
    lab()
    lab.template["ospf"].update(hello_interval=5, dead_interval=20)
    assert lab() == ["OSPF interface opt1: changed", "OSPF interface opt2: changed"]
    assert firewall.reloads == ["quagga"]
    assert firewall.rows("quagga/ospfsettings", "interface", "interfacename")["opt1"]["deadinterval"] == "20"


# DHCP


def test_scopes_are_written_as_given_even_the_one_with_one_address(lab, firewall):
    """covers: 0007 AC-3, AC-11"""
    lab()
    scopes = firewall.rows("kea/dhcpv4", "subnet", "subnet")
    assert scopes["192.168.18.0/24"]["pools"] == "192.168.18.11-192.168.18.11"
    assert scopes["192.168.19.0/24"]["pools"] == "192.168.19.11-192.168.19.254"
    # A raw socket loses relayed requests (V60.3).
    assert firewall.forms["kea/dhcpv4"]["general"]["dhcp_socket_type"] == "udp"


# RADIUS


def test_each_user_gets_only_the_segment_in_the_config(lab, firewall):
    """covers: 0007 AC-4, AC-5"""
    lab()
    users = firewall.rows("freeradius/user", "user", "username")
    pairs = {uuid: row["value"] for uuid, row in firewall.lists["freeradius/avpair", "avpair"].items()}
    assert {name: pairs.get(user["linkedAVPair"]) for name, user in users.items()} == {
        "bob": None,
        "employee": '"Employee"',
        "contractor": '"Contractor"',
    }


def test_certificate_must_belong_to_the_user_name(lab, firewall):
    """covers: 0007 AC-13"""
    lab()
    eap = firewall.forms["freeradius/eap"]
    assert eap["check_tls_names"] == "1" and eap["enable_client_cert"] == "1"
    assert eap["ca"].startswith("ref-trust/ca") and eap["certificate"].startswith("ref-trust/cert")


def test_adding_a_user_reloads_only_radius(lab, firewall):
    """covers: 0007 AC-10"""
    lab()
    lab.template["radius"]["users"].append({"username": "guest", "password": "hunter2", "netseg": "Employee"})
    assert lab() == ["RADIUS user guest: added"]
    assert firewall.reloads == ["freeradius"]


def test_user_taken_out_of_the_config_can_no_longer_sign_in(lab, firewall):
    lab()
    lab.template["radius"]["users"] = [u for u in lab.template["radius"]["users"] if u["username"] != "contractor"]
    assert "RADIUS user contractor: removed" in lab()
    assert "contractor" not in firewall.rows("freeradius/user", "user", "username")


def test_new_server_certificate_is_the_one_in_use(lab, firewall):
    lab()
    before = firewall.forms["freeradius/eap"]["certificate"]
    (lab.base / "certs/server.crt").write_text("renewed")
    lab()
    assert firewall.forms["freeradius/eap"]["certificate"] != before
    assert "freeradius" in firewall.reloads


# Rules, impairment and the student


def test_students_cannot_block_what_keeps_the_pod_online(lab, firewall):
    """covers: 0007 AC-9. Floating rules on several uplinks are matched before the group that students use."""
    lab()
    rules = firewall.rows("firewall/filter", "rule")
    names = ["OSPF", "DHCP", "DNS", "RADIUS", "Nile's own traffic"]
    first = [rules[f"LAB-CORE: {name}"] for name in names]
    assert all(rule["action"] == "pass" and rule["quick"] == "1" for rule in first)
    assert all(rule["interface"] == "opt1,opt2" for rule in first)
    assert not any("SWITCH_ECMP" in rule["interface"] for rule in rules.values())


def test_clients_reach_the_internet_but_not_each_other(lab, firewall):
    """covers: 0007 AC-15"""
    lab()
    old = {"description": "LAB-CORE: allow everything else, opt1", "action": "pass", "interface": "opt1"}
    firewall.lists["firewall/filter", "rule"]["old"] = old
    assert "rule LAB-CORE: allow everything else, opt1: removed" in lab()
    rules = firewall.rows("firewall/filter", "rule")
    aliases = firewall.rows("firewall/alias", "item", "name")
    last = [rules[f"LAB-CORE: Internet, {port}"] for port in ("opt1", "opt2")]
    assert all((rule["destination_net"], rule["destination_not"]) == ("LAB_PRIVATE", "1") for rule in last)
    assert aliases["LAB_PRIVATE"]["content"].split() == ["10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16"]
    # Nothing else may let a client through to a private address.
    names = {"OSPF", "DHCP", "DNS", "RADIUS", "Nile's own traffic", "Internet, opt1", "Internet, opt2"}
    assert {name.removeprefix("LAB-CORE: ") for name in rules} == names


def test_dns_is_allowed_to_the_servers_that_clients_get(lab, firewall):
    """covers: 0007 AC-15. A private server would not count as the Internet."""
    lab.template["dhcp"]["dns"] = ["10.9.9.9", "8.8.8.8"]
    lab()
    rule = firewall.rows("firewall/filter", "rule")["LAB-CORE: DNS"]
    assert (rule["destination_net"], rule["destination_port"], rule["protocol"]) == ("HOST_DNS", "53", "TCP/UDP")
    assert firewall.rows("firewall/alias", "item", "name")["HOST_DNS"]["content"].split() == ["10.9.9.9", "8.8.8.8"]


def test_with_one_uplink_the_protecting_rules_still_float(lab, firewall):
    """covers: 0007 AC-9"""
    del lab.template["uplinks"][1]
    lab()
    rule = firewall.rows("firewall/filter", "rule")["LAB-CORE: OSPF"]
    assert (rule["interface"], rule["interfacenot"]) == ("lan", "1")


def test_rules_and_aliases_of_students_survive(lab, firewall):
    lab()
    mine = {"description": "Block Wi-Fi to wired ping", "action": "block", "interface": "SWITCH_ECMP"}
    firewall.lists["firewall/filter", "rule"]["student"] = mine
    firewall.lists["firewall/alias", "item"]["student"] = {"name": "MY_PC", "description": ""}
    assert lab() == []
    assert firewall.lists["firewall/filter", "rule"]["student"] == mine


def test_impairment_is_off_per_uplink_and_spares_nile(lab, firewall):
    """covers: 0007 AC-6, AC-7"""
    lab()
    area = "trafficshaper/settings"
    (pipe,) = firewall.lists[area, "pipe"].items()
    rules = firewall.lists[area, "rule"].values()
    assert pipe[1]["enabled"] == "0"
    # A rule on the group never matches (V60.6).
    assert [rule["interface"] for rule in rules] == ["opt1", "opt2"]
    assert {rule["target"] for rule in rules} == {pipe[0]}
    assert all(rule["source_not"] == "1" and "172.20.0.0/24" in rule["source"].split(",") for rule in rules)


def test_apply_switches_leftover_impairment_off(lab, firewall):
    lab()
    (pipe,) = firewall.lists["trafficshaper/settings", "pipe"].values()
    pipe.update(enabled="1", plr="10", delay="100")
    assert lab() == ["shaper pipe LAB_IMPAIR: changed"]
    assert (pipe["enabled"], pipe["plr"], pipe["delay"]) == ("0", "", "")


def test_student_sees_only_firewall_and_shaper_pages(lab, firewall):
    """covers: 0007 AC-8"""
    lab()
    pages = firewall.rows("auth/user", key="name")["student"]["priv"].split(",")
    assert "page-all" not in pages
    allowed = ("page-firewall-", "page-filter-", "page-diagnostics-", "page-system-login-logout")
    assert all(page.startswith(allowed) for page in pages)


def test_new_student_password_is_noticed_and_never_shown(lab, firewall):
    lab()
    lab.images["student_password"] = "hunter2"  # noqa: S105
    changes = lab()
    assert changes == ["student account student: changed"]
    assert "hunter2" not in json.dumps([changes, firewall.rows("auth/user", key="name")])


def test_no_secret_is_in_the_list_of_changes(lab):
    radius = lab.template["radius"]
    changes = " ".join(lab())
    secrets = [radius["shared_secret"], lab.images["student_password"], *(u["password"] for u in radius["users"])]
    assert Counter(secret in changes for secret in secrets) == {False: len(secrets)}


# Reaching the firewall


def answer(status=200, body=b"{}"):
    response = requests.Response()
    response.status_code, response._content = status, body
    return response


@pytest.mark.parametrize(
    ("result", "message"),
    [
        (answer(401, b"key hunter2 is wrong"), "answered 401"),
        (answer(200, b"<html>hunter2</html>"), "did not answer with JSON"),
        (requests.ConnectionError("hunter2"), "ConnectionError"),
        (requests.Timeout("hunter2"), "Timeout"),
    ],
)
def test_failed_calls_say_why_without_secrets(result, message, monkeypatch):
    def request(*_, **__):
        if isinstance(result, Exception):
            raise result
        return result

    monkeypatch.setattr(requests.Session, "request", request)
    with pytest.raises(LabError, match=message) as error:
        opnsense.Api("192.0.2.1", "hunter2", "hunter2").get("core/system/status")
    assert "hunter2" not in str(error.value)


def test_uses_the_key_of_the_image_the_vm_was_made_from(settings, tmp_path, monkeypatch):
    """covers: 0005 AC-5. A newer image has another key."""
    monkeypatch.setattr(images, "SECRETS", tmp_path)
    monkeypatch.setattr(incus, "get", lambda _: {"config": {"image.name": "opnsense-golden-old"}})
    with pytest.raises(LabError, match=r"pod2: .*opnsense-old\.json is missing"):
        opnsense.connect(settings, {"id": 2})
    (tmp_path / "opnsense-old.json").write_text('{"key": "k", "secret": "s"}')
    api = opnsense.connect(settings, {"id": 2})
    assert api.base == "https://10.250.2.1/api/" and api.session.auth == ("k", "s")


def test_waits_for_a_firewall_that_is_starting_but_not_for_ever(monkeypatch):
    clock = [0]
    monkeypatch.setattr(opnsense.time, "monotonic", lambda: clock[0])
    monkeypatch.setattr(opnsense.time, "sleep", lambda seconds: clock.__setitem__(0, clock[0] + seconds))

    class Starting:
        def get(self, _):
            if clock[0] < 30:
                raise LabError("connection refused")

    opnsense.wait(Starting(), seconds=60)
    clock[0] = 0
    with pytest.raises(LabError, match="within 0 minutes: connection refused"):
        opnsense.wait(Starting(), seconds=20)


def test_service_that_does_not_reload_is_an_error(monkeypatch):
    api = opnsense.Api("192.0.2.1", "key", "secret")
    monkeypatch.setattr(api, "_ask", lambda *_, **__: {"status": "failed"})
    with pytest.raises(LabError, match="kea/service/reconfigure: failed"):
        opnsense.Firewall(api).reload("kea/service/reconfigure")
