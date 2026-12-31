"""Remote access against a made up Cloudflare account that remembers what it is given (spec 0010)."""

import copy
import json

import pytest
import requests

from lab import cloudflare, images
from lab.cloudflare import APP, POLICY, RECORD, ROUTE, TARGET
from lab.errors import LabError

TOKEN = "tunnel-token-hunter2"  # noqa: S105
KINDS = [cloudflare.TUNNEL, cloudflare.NETWORK, POLICY, APP, ROUTE, TARGET, RECORD]
IDS = {"zone": "zone1", "account": "acc1"}


class FakeCloudflare:
    """Answers at the level of HTTP paths. `fail_after` cuts the connection after that many changes."""

    def __init__(self):
        self.lists = {kind.path.format(**IDS): {} for kind in KINDS}
        self.providers = [
            {"id": "pin", "type": "onetimepin", "name": "", "config": {}},
            {"id": "idp1", "type": "oidc", "name": "Authentik", "config": {"claims": ["groups"]}},
        ]
        self.ingress = {}
        self.changes = []
        self.fail_after = None
        self.count = 0
        self.after_change = lambda: None

    def rows(self, kind):
        return {row[kind.key]: row for row in self.lists[kind.path.format(**IDS)].values()}

    def add(self, kind, **row):
        self.count += 1
        row = {"id": f"id{self.count}", **row}
        self.lists[kind.path.format(**IDS)][row["id"]] = row
        return row

    def ask(self, _, method, path, params=None, json=None):
        if method != "GET":
            if self.fail_after is not None and len(self.changes) >= self.fail_after:
                raise cloudflare.Unreachable("cut off")
            self.changes.append((method, path))
        result = self.answer(method, path, params or {}, copy.deepcopy(json))
        if method != "GET":
            self.after_change()
        total = len(result) if isinstance(result, list) else 0
        if isinstance(result, list) and "page" in (params or {}):
            start = (params["page"] - 1) * params["per_page"]
            result = result[start : start + params["per_page"]]
        return {"success": True, "result": copy.deepcopy(result), "result_info": {"total_count": total}}

    def answer(self, method, path, query, body):
        if path == "/zones":
            return [{"id": "zone1", "name": name, "account": {"id": "acc1"}} for name in ("example.com", "example.org")]
        if path.endswith("/access/organizations"):
            return {"auth_domain": "myteam.cloudflareaccess.com"}
        if path.endswith("/identity_providers"):
            return self.providers
        base, _, last = path.rpartition("/")
        if last == "token":
            return TOKEN
        if last == "configurations":
            if method == "PUT":
                self.ingress[base] = body["config"]["ingress"]
            return {"config": {"ingress": self.ingress[base]} if base in self.ingress else None}
        if last == "connections":
            return None
        if path in self.lists:
            if method == "GET":
                return list(self.lists[path].values())
            kind = next(kind for kind in KINDS if kind.path.format(**IDS) == path)
            self.check_target(kind, body)
            extra = {"aud": f"aud-{body.get('name')}"} if kind is APP else {}
            return self.add(kind, **body, **extra)
        rows = self.lists[base]
        if method == "DELETE":
            del rows[last]
            return None
        rows[last].update(body)
        return rows[last]

    def check_target(self, kind, body):
        if kind is TARGET:
            assert body["ip"] not in [row["ip"] for row in self.rows(TARGET).values()], "two targets with one address"

    @property
    def rules(self):
        return next(iter(self.ingress.values()), [])


@pytest.fixture
def cloud(monkeypatch, tmp_path):
    fake = FakeCloudflare()
    monkeypatch.setattr(cloudflare.Api, "_ask", lambda *args, **options: fake.ask(*args, **options))
    monkeypatch.setattr(cloudflare, "STATE", tmp_path / "state/cloudflare.json")
    monkeypatch.setattr(cloudflare, "UNIT_FILE", tmp_path / "units/tunnel.service")
    monkeypatch.setattr(images, "SECRETS", tmp_path / "secrets")
    fake.commands = []
    monkeypatch.setattr(cloudflare, "systemctl", lambda *args: fake.commands.append(args) or True)
    return fake


@pytest.fixture
def lab(settings, cloud):
    settings["cloudflare"].update(site="dev", base_domain="example.com")
    del settings["reset_hook"]  # Has its own tests at the end
    return settings


def names(rows):
    return sorted(rows)


# What gets published


def test_every_pod_gets_its_pages_behind_its_own_policy(lab, cloud):
    """covers: AC-1, AC-2, AC-6, AC-7"""
    cloudflare.apply(lab)
    policy = cloud.rows(POLICY)["labctl-dev-pod1"]
    groups = [rule["oidc"]["claim_value"] for rule in policy["include"]]
    assert groups == ["pod1-students", "lab-instructors"] and policy["decision"] == "allow"
    assert {rule["oidc"]["identity_provider_id"] for rule in policy["include"]} == {"idp1"}
    assert set(policy["connection_rules"]["rdp"]) == {
        "allowed_clipboard_local_to_remote_formats",
        "allowed_clipboard_remote_to_local_formats",
    }
    assert all(formats == ["text", "file"] for formats in policy["connection_rules"]["rdp"].values())
    policies = {row["id"]: name for name, row in cloud.rows(POLICY).items()}
    assert len(cloud.rows(APP)) == 8
    for name, app in cloud.rows(APP).items():
        assert [policies[entry["id"]] for entry in app["policies"]] == [name[: len("labctl-dev-pod1")]]
        assert app["allowed_idps"] == ["idp1"] and app["session_duration"] == "24h"


def test_desktop_has_target_route_and_name_of_its_own(lab, cloud):
    """covers: AC-1"""
    cloudflare.apply(lab)
    app = cloud.rows(APP)["labctl-dev-pod2-win-wired-1"]
    assert app["type"] == "rdp" and app["domain"] == "dev-pod2-win-wired-1.example.com"
    hostname = app["target_criteria"][0]["include"]["target_attributes"]["hostname"]
    target = cloud.rows(TARGET)[hostname[0]]["ip"]["ipv4"]
    route = cloud.rows(ROUTE)["10.250.2.13/32"]
    assert target["ip_addr"] == "10.250.2.13" and target["virtual_network_id"] == route["virtual_network_id"]
    assert cloud.rows(RECORD)["dev-pod2-win-wired-1.example.com"]["content"] == "240.0.0.0"
    # No route to a firewall or to mgmt.
    assert len(cloud.rows(ROUTE)) == 6


def test_firewall_page_is_checked_by_the_tunnel_too(lab, cloud):
    """covers: AC-1, AC-3"""
    cloudflare.apply(lab)
    assert [rule.get("hostname") for rule in cloud.rules] == [
        "dev-pod1-fw.example.com",
        "dev-pod2-fw.example.com",
        None,
    ]
    assert cloud.rules[0]["service"] == "https://10.250.1.1"
    access = cloud.rules[0]["originRequest"]["access"]
    assert access == {"required": True, "teamName": "myteam", "audTag": ["aud-labctl-dev-pod1-fw"]}
    record = cloud.rows(RECORD)["dev-pod1-fw.example.com"]
    assert record["type"] == "CNAME" and record["content"].endswith(".cfargotunnel.com") and record["proxied"]


# Safety


def published_without_sign_in(cloud):
    protected = {app["domain"] for app in cloud.rows(APP).values() if app["policies"]}
    served = {rule["hostname"] for rule in cloud.rules if "hostname" in rule}
    return (set(cloud.rows(RECORD)) | served) - protected


def test_nothing_is_ever_reachable_without_a_sign_in(lab, cloud):
    """covers: AC-3. Looks after every single change, while adding, changing and removing."""
    seen = []
    cloud.after_change = lambda: seen.append(published_without_sign_in(cloud))
    cloudflare.apply(lab)
    smaller = copy.deepcopy(lab)
    smaller["pods"].pop()
    cloudflare.apply(smaller)
    lab["cloudflare"]["enabled"] = False
    cloudflare.apply(lab)
    assert len(seen) > 60 and not any(seen)


def test_interrupted_run_is_finished_by_the_next(lab, cloud):
    """covers: AC-3, AC-8. Cut off after every change in turn."""
    cloudflare.apply(lab)
    whole, steps = {kind: names(cloud.rows(kind)) for kind in KINDS}, len(cloud.changes)
    for step in range(steps):
        for rows in cloud.lists.values():
            rows.clear()
        cloud.ingress.clear()
        cloud.changes.clear()
        cloud.fail_after = step
        with pytest.raises(cloudflare.Unreachable):
            cloudflare.apply(lab)
        assert not published_without_sign_in(cloud)
        cloud.fail_after = None
        cloudflare.apply(lab)
        assert {kind: names(cloud.rows(kind)) for kind in KINDS} == whole


def test_tokens_are_never_shown_and_only_root_can_read_the_file(lab, cloud, capsys):
    """covers: AC-3"""
    lab["cloudflare"]["api_token"] = "api-token-hunter2"  # noqa: S105
    cloudflare.apply(lab)
    result = capsys.readouterr()
    assert "hunter2" not in result.out + result.err + str(cloud.commands) + cloudflare.UNIT_FILE.read_text()
    assert "hunter2" not in cloudflare.STATE.read_text()
    token = images.SECRETS / "cloudflared-token"
    assert token.read_text() == TOKEN and token.stat().st_mode & 0o777 == 0o600


# Running again


def test_second_run_changes_nothing(lab, cloud, capsys):
    """covers: AC-8"""
    cloudflare.apply(lab)
    cloud.changes.clear()
    cloud.commands.clear()
    capsys.readouterr()
    cloudflare.apply(lab)
    cloudflare.apply(lab, dry_run=True)
    assert cloud.changes == [] and "restart" not in str(cloud.commands)
    assert capsys.readouterr().out == "Cloudflare: nothing to change.\n" * 2


def test_dry_run_names_everything_and_changes_nothing(lab, cloud, capsys):
    """covers: AC-8"""
    cloudflare.apply(lab, dry_run=True)
    out = capsys.readouterr().out
    assert "host name dev-pod1-fw.example.com will be created" in out
    assert cloud.changes == [] and not cloudflare.STATE.exists() and not cloudflare.UNIT_FILE.exists()
    cloudflare.apply(lab)
    lab["cloudflare"]["pod_access_groups"][1] = ["others"]
    cloud.changes.clear()
    capsys.readouterr()
    cloudflare.apply(lab, dry_run=True)
    assert capsys.readouterr().out == "Cloudflare: policy labctl-dev-pod1 will be changed\n" and cloud.changes == []


def test_changes_by_hand_are_put_back(lab, cloud):
    """covers: AC-2, AC-5"""
    cloudflare.apply(lab)
    app = cloud.rows(APP)["labctl-dev-pod1-fw"]
    good = copy.deepcopy(app["policies"])
    app["policies"].append({"id": "everyone", "precedence": 2})
    app["logo_url"] = "https://example.com/logo.png"
    cloud.rows(RECORD)["dev-pod1-fw.example.com"]["proxied"] = False
    cloud.changes.clear()
    cloudflare.apply(lab)
    assert app["policies"] == good and len(cloud.changes) == 2
    assert cloud.rows(RECORD)["dev-pod1-fw.example.com"]["proxied"] is True


def test_client_that_takes_the_address_of_another(lab, cloud):
    """Two targets cannot share an address. The made up account refuses it like the real one."""
    cloudflare.apply(lab)
    first, second, _ = lab["pod_template"]["clients"]
    first["mgmt_host_octet"], second["mgmt_host_octet"] = second["mgmt_host_octet"], first["mgmt_host_octet"]
    cloudflare.apply(lab)
    assert cloud.rows(TARGET)["labctl-dev-pod1-win-wifi-1"]["ip"]["ipv4"]["ip_addr"] == "10.250.1.12"


# Other people's objects


def strangers(cloud):
    cloud.add(cloudflare.TUNNEL, name="labctl-prod", config_src="cloudflare")
    cloud.add(cloudflare.NETWORK, name="default", is_default_network=True)
    cloud.add(POLICY, name="labctl-device")
    cloud.add(APP, name="wiki", domain="wiki.example.com", policies=[])
    cloud.add(ROUTE, network="10.250.1.11/32", virtual_network_id="other", comment="")
    cloud.add(TARGET, hostname="labctl-prod-pod1-win-wifi-1", ip={"ipv4": {"ip_addr": "10.250.1.11"}})
    cloud.add(RECORD, name="dev-old.example.com", type="A", content="192.0.2.1", comment="labctl-dev ")
    return copy.deepcopy(cloud.lists)


def test_objects_of_others_stay_as_they_are(lab, cloud):
    """covers: AC-5"""
    before = strangers(cloud)
    cloudflare.apply(lab)
    lab["pods"].pop()
    cloudflare.apply(lab)
    lab["cloudflare"]["enabled"] = False
    cloudflare.apply(lab)
    assert cloud.lists == before


@pytest.mark.parametrize("dry_run", [True, False])
@pytest.mark.parametrize(
    ("kind", "row", "message"),
    [
        (RECORD, {"name": "dev-pod1-fw.example.com", "type": "TXT", "comment": None}, "dev-pod1-fw.example.com"),
        (APP, {"name": "wiki", "domain": "dev-pod1-win-wifi-1.example.com/x"}, "'wiki' already protects dev-pod1-win"),
        (
            APP,
            {"name": "wiki", "destinations": [{"type": "public", "uri": "dev-pod2-fw.example.com"}]},
            "'wiki' already protects dev-pod2-fw",
        ),
    ],
)
def test_name_that_is_taken_stops_before_any_change(kind, row, message, dry_run, lab, cloud):
    """covers: AC-5"""
    cloud.add(kind, **row)
    with pytest.raises(LabError, match=message):
        cloudflare.apply(lab, dry_run=dry_run)
    assert cloud.changes == []


# Removing


def test_removed_client_and_pod_disappear(lab, cloud):
    """covers: AC-5"""
    cloudflare.apply(lab)
    lab["pod_template"]["clients"].pop()
    lab["pods"].pop()
    cloudflare.apply(lab)
    assert names(cloud.rows(APP)) == [f"labctl-dev-pod1-{name}" for name in ("fw", "win-wifi-1", "win-wifi-2")]
    assert names(cloud.rows(ROUTE)) == ["10.250.1.11/32", "10.250.1.12/32"]
    assert len(cloud.rows(TARGET)) == 2 and len(cloud.rows(RECORD)) == 3 and len(cloud.rows(POLICY)) == 1
    assert len(cloud.rules) == 2


def test_one_pod_leaves_the_others_published(lab, cloud):
    """covers: AC-5"""
    cloudflare.apply(lab)
    before = {kind: names(cloud.rows(kind)) for kind in KINDS}
    lab["cloudflare"]["pod_access_groups"] = {1: ["new"], 2: ["new"]}
    lab["pod_template"]["clients"].pop()
    cloudflare.apply(lab, only=1)
    assert {kind: names(cloud.rows(kind)) for kind in KINDS} == before
    changed = {name: row["include"][0]["oidc"]["claim_value"] for name, row in cloud.rows(POLICY).items()}
    assert changed == {"labctl-dev-pod1": "new", "labctl-dev-pod2": "pod2-students"}
    assert len(cloud.rules) == 3


def test_one_pod_first_and_then_the_other(lab, cloud):
    cloudflare.apply(lab, only=2)
    assert {row["name"][:15] for row in cloud.rows(APP).values()} == {"labctl-dev-pod2"}
    cloudflare.apply(lab, only=1)
    assert len(cloud.rows(APP)) == 8 and cloud.rules[-1] == cloudflare.NOTHING_ELSE and len(cloud.rules) == 3


@pytest.mark.parametrize("change", [{"site": "prod"}, {"base_domain": "example.org"}])
def test_other_site_or_domain_removes_the_old_names(change, lab, cloud, capsys):
    """covers: AC-5"""
    cloudflare.apply(lab)
    lab["cloudflare"].update(change)
    with pytest.raises(LabError, match="without --pod"):
        cloudflare.apply(lab, only=1)
    before = copy.deepcopy(cloud.lists)
    capsys.readouterr()
    cloudflare.apply(lab, dry_run=True)
    out = capsys.readouterr().out
    assert "host name dev-pod1-fw.example.com will be removed" in out and "tunnel labctl-" in out
    assert out.count("will be created") == 32 and cloud.lists == before
    cloudflare.apply(lab)
    assert not [name for name in cloud.rows(RECORD) if name.startswith("dev-") and name.endswith("example.com")]
    assert len(cloud.rows(APP)) == 8 and json.loads(cloudflare.STATE.read_text()).items() >= change.items()


def test_switched_off_removes_everything_and_stops_the_tunnel(lab, cloud):
    """covers: AC-5"""
    cloudflare.apply(lab)
    lab["cloudflare"]["enabled"] = False
    cloudflare.apply(lab, only=1)
    assert len(cloud.rows(APP)) == 8
    cloudflare.apply(lab)
    assert not any(cloud.lists.values())
    assert ("disable", "--now", "labctl-cloudflared.service") in cloud.commands
    assert not (images.SECRETS / "cloudflared-token").exists() and not cloudflare.STATE.exists()


def test_section_cannot_vanish_while_the_lab_is_published(lab, cloud):
    """covers: AC-5"""
    section = lab.pop("cloudflare")
    cloudflare.apply(lab)
    cloudflare.apply(lab | {"cloudflare": section})
    with pytest.raises(LabError, match="enabled: false"):
        cloudflare.check(lab)


# Settings and answers


def test_login_provider_must_pass_on_groups(lab, cloud):
    cloud.providers.append({**cloud.providers[1], "id": "idp2", "name": "Other"})
    with pytest.raises(LabError, match="more than one fits.*Authentik, Other"):
        cloudflare.check(lab)
    lab["cloudflare"]["login_provider"] = "Other"
    cloudflare.apply(lab)
    assert cloud.rows(APP)["labctl-dev-pod1-fw"]["allowed_idps"] == ["idp2"]
    cloud.providers[2]["config"]["claims"] = ["email"]
    with pytest.raises(LabError, match="claim 'groups'"):
        cloudflare.check(lab)


def test_domain_must_be_the_zone_itself(lab, cloud):
    lab["cloudflare"]["base_domain"] = "lab.example.com"
    with pytest.raises(LabError, match="must be the zone itself"):
        cloudflare.check(lab)


def test_long_lists_are_read_to_the_end(lab, cloud):
    for number in range(250):
        cloud.add(RECORD, name=f"x{number}.example.com", type="A", comment=None)
    cloudflare.apply(lab)
    cloud.changes.clear()
    cloudflare.apply(lab)
    assert cloud.changes == []


def test_links_lead_to_the_desktop_and_survive_an_outage(lab, cloud, monkeypatch):
    assert {address for *_, address in cloudflare.links(lab)} == {"not published yet"}
    cloudflare.apply(lab, only=1)
    assert {pod for pod, _, address in cloudflare.links(lab) if address == "not published yet"} == {2}
    cloudflare.apply(lab)
    network = cloud.rows(cloudflare.NETWORK)["labctl-dev"]["id"]
    links = {(pod, name): address for pod, name, address in cloudflare.links(lab)}
    assert links[1, "opnsense"] == "https://dev-pod1-fw.example.com"
    assert links[2, "win-wifi-1"] == f"https://dev-pod2-win-wifi-1.example.com/rdp/{network}/10.250.2.11/3389"

    def down(*_, **__):
        raise cloudflare.Unreachable("down")

    monkeypatch.setattr(cloudflare.Api, "_ask", down)
    assert {address for *_, address in cloudflare.links(lab)} == {"unknown"}


@pytest.mark.parametrize(
    ("status", "body", "error"),
    [
        (403, {"success": False, "errors": [{"code": 9109, "message": "Unauthorized"}]}, LabError),
        (200, {"success": False, "errors": []}, LabError),
        (503, None, cloudflare.Unreachable),
        (429, {"success": False}, cloudflare.Unreachable),
        (200, None, cloudflare.Unreachable),
    ],
)
def test_bad_answers_become_errors_without_the_token(status, body, error, monkeypatch):
    answer = requests.Response()
    answer.status_code, answer._content = status, json.dumps(body).encode() if body else b"<html>"
    monkeypatch.setattr(requests.Session, "request", lambda *_, **__: answer)
    with pytest.raises(LabError) as raised:
        cloudflare.Api("hunter2").get("/zones")
    assert type(raised.value) is error and "hunter2" not in str(raised.value)


def test_tunnel_that_does_not_start_publishes_no_new_name(lab, cloud, monkeypatch):
    monkeypatch.setattr(cloudflare, "systemctl", lambda *args: args[0] != "restart")
    with pytest.raises(LabError, match="journalctl"):
        cloudflare.apply(lab)
    assert cloud.rows(RECORD) == {}


# The reset service (spec 0011)


@pytest.fixture
def hooked(lab):
    token = "11111111-2222-4333-8444-555555555555"  # noqa: S105
    lab["reset_hook"] = {"hostname": "dev-hook.example.com", "access_service_token_id": token, "signing_secret": "x"}
    return lab


def test_reset_service_lets_in_one_service_token_and_no_person(hooked, cloud, capsys):
    cloudflare.apply(hooked)
    policy, app = cloud.rows(POLICY)["labctl-dev-reset-hook"], cloud.rows(APP)["labctl-dev-reset-hook"]
    assert policy["decision"] == "non_identity"
    assert policy["include"] == [{"service_token": {"token_id": "11111111-2222-4333-8444-555555555555"}}]
    assert app["domain"] == "dev-hook.example.com" and [one["id"] for one in app["policies"]] == [policy["id"]]
    rule = next(rule for rule in cloud.rules if rule.get("hostname") == "dev-hook.example.com")
    assert rule["service"] == "http://127.0.0.1:8011"
    # The tunnel checks once more that Cloudflare let the call in.
    access = {"required": True, "teamName": "myteam", "audTag": [app["aud"]]}
    assert rule["originRequest"] == {"access": access}
    # No page of a pod uses this policy, and people are not shown the address.
    others = [row for name, row in cloud.rows(APP).items() if name != "labctl-dev-reset-hook"]
    assert others and all(policy["id"] not in [one["id"] for one in row["policies"]] for row in others)
    assert not [link for link in cloudflare.links(hooked) if "hook" in link[2]]
    changes = len(cloud.changes)
    cloudflare.apply(hooked)
    assert len(cloud.changes) == changes


def test_reset_service_is_never_reachable_before_its_policy(hooked, cloud):
    def look():
        if "dev-hook.example.com" in cloud.rows(RECORD):
            assert cloud.rows(APP)["labctl-dev-reset-hook"]["policies"]
            assert any(rule.get("hostname") == "dev-hook.example.com" for rule in cloud.rules)

    cloud.after_change = look
    cloudflare.apply(hooked)
    assert "dev-hook.example.com" in cloud.rows(RECORD)


def test_reset_service_survives_an_apply_of_one_pod_and_goes_with_its_section(hooked, cloud):
    cloudflare.apply(hooked)
    cloudflare.apply(hooked, only=1)
    assert any(rule.get("hostname") == "dev-hook.example.com" for rule in cloud.rules)
    del hooked["reset_hook"]
    cloudflare.apply(hooked)
    assert "dev-hook.example.com" not in cloud.rows(RECORD)
    assert "labctl-dev-reset-hook" not in {**cloud.rows(APP), **cloud.rows(POLICY)}
    assert not any(rule.get("hostname") == "dev-hook.example.com" for rule in cloud.rules)
