"""Configures each pod's firewall through its API (spec 0007).

Always compares with the live settings, never with something remembered on mgmt: a reset rolls the firewall back.
Only services whose settings changed are reloaded. Rules that students add are left alone.
"""

import hashlib
import hmac
import json
import time
import warnings
from collections.abc import Callable
from ipaddress import ip_interface, ip_network
from pathlib import Path
from typing import Any

import requests
from urllib3.exceptions import InsecureRequestWarning

from lab import certs, cloudflare, images, incus
from lab.errors import LabError

Config = dict[str, Any]

# The API has no call for the web page's own settings, so OPNsense's PHP reads and writes them.
READ_WEB_NAMES = 'require_once "config.inc"; echo $config["system"]["webgui"]["althostnames"] ?? "";'
WRITE_WEB_NAMES = (
    'require_once "config.inc"; require_once "util.inc"; '
    '$config["system"]["webgui"]["althostnames"] = $argv[1]; '
    'if (write_config("labctl: name of the web page") === -1) { echo "config.xml was not saved"; exit(1); }'
)

GROUP = "SWITCH_ECMP"
CORE = "LAB-CORE:"  # Marks the rules that nobody edits
PRIVATE = ["10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16"]
STUDENT_PAGES = [
    "page-system-login-logout",
    "page-firewall-aliases",
    "page-firewall-alias-edit",
    "page-filter-api",
    "page-firewall-trafficshaper",
    "page-diagnostics-limiter-info",
    "page-diagnostics-showstates",
    "page-diagnostics-logs-firewall-dynamic",
    "page-diagnostics-packetcapture",
]


class Api:
    """The API of one firewall, reached from mgmt over the management network."""

    def __init__(self, address: str, key: str, secret: str):
        self.base = f"https://{address}/api/"
        self.session = requests.Session()
        self.session.auth = (key, secret)
        # Each firewall makes its own certificate at first boot. Only mgmt can reach this address (spec 0006).
        self.session.verify = False

    def get(self, path: str) -> Any:
        return self._ask("GET", path)

    def post(self, path: str, body: Any = None) -> Any:
        return self._ask("POST", path, json=body or {})

    def _ask(self, method: str, path: str, **options: Any) -> Any:
        try:
            with warnings.catch_warnings():
                warnings.simplefilter("ignore", InsecureRequestWarning)
                answer = self.session.request(method, self.base + path, timeout=180, **options)
        except requests.RequestException as error:
            raise LabError(f"firewall API {path}: {type(error).__name__}") from error
        if answer.status_code != 200:
            raise LabError(f"firewall API {path}: answered {answer.status_code}")
        try:
            return answer.json()
        except ValueError as error:
            raise LabError(f"firewall API {path}: did not answer with JSON") from error


def plain(value: Any) -> str:
    """One setting as text. The API gives a choice as {"a": {"selected": 1}, ...}, a list as such entries."""
    if isinstance(value, dict):
        return ",".join(sorted(key for key, option in value.items() if key and option.get("selected")))
    if isinstance(value, list):
        return ",".join(sorted(str(option["value"]) for option in value if option.get("selected")))
    return str(value)


def _differences(live: dict[str, Any], wanted: dict[str, Any]) -> dict[str, Any]:
    """The wanted settings that differ from the live ones. Nested sections are compared inside."""
    result = {}
    for key, value in wanted.items():
        if isinstance(value, dict):
            inner = _differences(live.get(key, {}), value)
            if inner:
                result[key] = inner
        else:
            now = live.get(key, "")
            same = (
                _as_set(now) == set(value.replace("\n", ",").split(","))
                if isinstance(now, dict | list)
                else plain(now) == value
            )
            if not same:
                result[key] = value
    return result


def _as_set(value: Any) -> set[str]:
    return set(plain(value).split(","))


class Firewall:
    """Brings one firewall to the wanted state, and remembers what changed."""

    def __init__(self, api: Api, dry_run: bool = False):
        self.api, self.dry_run = api, dry_run
        self.changes: list[str] = []  # Names only, never values

    def settings(self, area: str, section: str, wanted: dict[str, Any], what: str, save: str = "set") -> bool:
        """For a page with one form. `area` is for example quagga/general."""
        live = self.api.get(f"{area}/get")[section]
        if not _differences(live, wanted):
            return False
        self._change(what, f"{area}/{save}", {section: wanted})
        return True

    def items(
        self,
        area: str,
        names: tuple[str, str, str, str],
        section: str,
        key: str,
        wanted: list[dict[str, Any]],
        what: str,
        owned: Callable[[dict[str, Any]], bool] = lambda row: False,
        hidden: tuple[str, ...] = (),
    ) -> bool:
        """For a list. `names` are the calls to search, get, add and set; removing is `del` instead of `set`.

        Entries are matched by the field `key`. Those that `owned` accepts and that are not wanted are removed.
        `hidden` fields cannot be read back, so they are sent but not compared.
        """
        search, get, add, change = names
        rows = {str(row[key]): row for row in self.api.post(f"{area}/{search}", {"rowCount": -1})["rows"]}
        touched = False
        for item in wanted:
            row = rows.pop(item[key], None)
            if row is None:
                self._change(f"{what} {item[key]}: added", f"{area}/{add}", {section: item})
                touched = True
                continue
            live = self.api.get(f"{area}/{get}/{row['uuid']}")[section]
            visible = {name: value for name, value in item.items() if name not in hidden}
            if _differences(live, visible):
                self._change(f"{what} {item[key]}: changed", f"{area}/{change}/{row['uuid']}", {section: item})
                touched = True
        for name, row in rows.items():
            if owned(row):
                self._change(f"{what} {name}: removed", f"{area}/{change.replace('set', 'del', 1)}/{row['uuid']}")
                touched = True
        return touched

    def reload(self, path: str) -> None:
        if not self.dry_run:
            answer = self.api.post(path)
            if str(answer.get("status", "")).strip().lower() not in ("ok", "", "done"):
                raise LabError(f"firewall API {path}: {answer.get('status')}")

    def _change(self, what: str, path: str, body: Any = None) -> None:
        self.changes.append(what)
        if self.dry_run:
            return
        answer = self.api.post(path, body)
        if answer.get("result") not in ("saved", "deleted"):
            # The names of refused fields and the reasons. OPNsense does not repeat the values.
            raise LabError(f"firewall refused {what}: {answer.get('validations') or answer.get('result')}")

    def uuids(self, area: str, search: str, key: str) -> dict[str, str]:
        """Internal IDs by name. In a dry run, entries that would be new have none."""
        return {str(row[key]): row["uuid"] for row in self.api.post(f"{area}/{search}", {"rowCount": -1})["rows"]}


def item_names(name: str) -> tuple[str, str, str, str]:
    """The calls of a list whose entries are called `name`, for example search_rule, get_rule, add_rule, set_rule."""
    return f"search_{name}", f"get_{name}", f"add_{name}", f"set_{name}"


def connect(config: Config, pod: dict[str, Any]) -> Api:
    project = f"{config['lab']['project_prefix']}{pod['id']}"
    vm = incus.get(f"/1.0/instances/opnsense?project={project}")
    # The key belongs to the image that this VM was made from, which is not always the newest one.
    path = images.key_file(vm["config"].get("image.name", ""))
    if not path.is_file():
        raise LabError(f"{project}: {path} is missing, so labctl cannot sign in to this firewall")
    network = ip_network(config["incus"]["mgmt_network"]["subnet"])
    return Api(str(network[pod["id"] * 256 + 1]), **json.loads(path.read_text()))


def wait(api: Api, seconds: int = 300) -> None:
    end = time.monotonic() + seconds
    while True:
        try:
            api.get("core/system/status")
            return
        except LabError as error:
            if time.monotonic() > end:
                raise LabError(f"the firewall did not answer within {seconds // 60} minutes: {error}") from error
        time.sleep(3)


def configure(config: Config, pod: dict[str, Any], base: Path, dry_run: bool = False) -> list[str]:
    """Applies spec 0007 to one pod's firewall and returns what changed."""
    api = connect(config, pod)
    wait(api)
    firewall = Firewall(api, dry_run)
    ports = _interfaces(firewall, config, pod)
    if dry_run and len(ports) < len(_ports(config)):
        # Everything else refers to these interfaces, so it cannot be compared yet.
        return [*firewall.changes, "everything else: will be configured"]
    _routing(firewall, config, ports)
    _rules(firewall, config, ports)
    _shaper(firewall, config, ports)
    _dhcp(firewall, config, ports)
    _radius(firewall, config, base)
    _student(firewall, config)
    _web_name(firewall, config, pod)
    return firewall.changes


# 1. Interfaces and routing


def _template(config: Config) -> dict[str, Any]:
    return config["pod_template"]["opnsense"]


def _label(name: str) -> str:
    return name.upper().replace("-", "_")


def _ports(config: Config) -> list[tuple[str, str, str]]:
    """(name, device, address) of every interface besides management."""
    settings = _template(config)
    links = [
        (_label(uplink["name"]), f"vtnet{index}", uplink["ip"]) for index, uplink in enumerate(settings["uplinks"], 1)
    ]
    # On loopbacks, because they stay reachable while any uplink is up.
    return [
        *links,
        ("DHCP_SERVICE", "lo1", f"{settings['dhcp']['service_ip']}/32"),
        ("RADIUS_SERVICE", "lo2", f"{settings['radius']['service_ip']}/32"),
    ]


def _interfaces(firewall: Firewall, config: Config, pod: dict[str, Any]) -> dict[str, str]:
    """Returns OPNsense's own name (opt1, opt2, ...) of each interface."""
    loopbacks = [{"deviceId": "1", "description": "DHCP service"}, {"deviceId": "2", "description": "RADIUS service"}]
    if firewall.items(
        "interfaces/loopback_settings", item_names("item"), "loopback", "deviceId", loopbacks, "loopback"
    ):
        firewall.reload("interfaces/loopback_settings/reconfigure")

    network = ip_network(config["incus"]["mgmt_network"]["subnet"])
    static = {"enable": "1", "type4": "staticv4", "blockpriv": "0", "blockbogons": "0"}
    management = {**static, "if": "vtnet0", "descr": "MGMT"}
    management["ipaddr"] = f"{network[pod['id'] * 256 + 1]}/{network.prefixlen}"
    wanted = [management]
    wanted += [{**static, "if": device, "descr": name, "ipaddr": ip} for name, device, ip in _ports(config)]
    if firewall.items("interfaces/assignment", item_names("item"), "interface", "if", wanted, "interface"):
        firewall.reload("interfaces/assignment/reconfigure")

    gateway = {"name": "MGMT_GW", "interface": "lan", "ipprotocol": "inet", "gateway": str(network[1])}
    gateway |= {"defaultgw": "1", "monitor_disable": "1", "descr": "Internet, through the management network"}
    calls = ("search_gateway", "get_gateway", "add_gateway", "set_gateway")
    if firewall.items("routing/settings", calls, "gateway_item", "name", [gateway], "gateway"):
        firewall.reload("routing/settings/reconfigure")

    rows = firewall.api.post("interfaces/assignment/search_item", {"rowCount": -1})["rows"]
    names = {row["if"]: row["identifier"] for row in rows}
    return {name: names[device] for name, device, _ in _ports(config) if device in names}


def _uplinks(config: Config, ports: dict[str, str]) -> list[str]:
    return [ports[_label(uplink["name"])] for uplink in _template(config)["uplinks"]]


def _routing(firewall: Firewall, config: Config, ports: dict[str, str]) -> None:
    ospf = _template(config)["ospf"]
    multipath = {"tunable": "net.route.multipath", "value": "1", "descr": "Use all uplinks at once"}
    if firewall.items("core/tunables", item_names("item"), "sysctl", "tunable", [multipath], "tunable"):
        firewall.reload("core/tunables/reconfigure")

    changed = firewall.settings("quagga/general", "general", {"enabled": "1", "daemons": "ospf"}, "routing: general")
    # Always, because the way out is not learned from OSPF.
    wanted = {"enabled": "1", "routerid": ospf["router_id"], "originate": "1", "originatealways": "1"}
    changed |= firewall.settings("quagga/ospfsettings", "ospf", wanted, "OSPF: general")
    area = {"enabled": "1", "id": ospf["area"]}
    changed |= firewall.items("quagga/ospfsettings", item_names("area"), "area", "id", [area], "OSPF area")
    area_id = firewall.uuids("quagga/ospfsettings", "search_area", "id").get(ospf["area"], "")
    active = {
        "passive": "0",
        "hellointerval": str(ospf["hello_interval"]),
        "deadinterval": str(ospf["dead_interval"]),
        "networktype": ospf["network_type"],
    }
    uplinks = _uplinks(config, ports)
    interfaces = [
        {"enabled": "1", "interfacename": port, "area": area_id, **(active if port in uplinks else {"passive": "1"})}
        for port in ports.values()
    ]
    calls = item_names("interface")
    changed |= firewall.items(
        "quagga/ospfsettings", calls, "interface", "interfacename", interfaces, "OSPF interface", owned=lambda row: True
    )
    if changed:
        firewall.reload("quagga/service/reconfigure")


# 2. Services


def _dhcp(firewall: Firewall, config: Config, ports: dict[str, str]) -> None:
    dhcp = _template(config)["dhcp"]
    # udp: a raw socket ignores relayed requests, because they are for the loopback and not for the uplink.
    general = {"enabled": "1", "interfaces": ports["DHCP_SERVICE"], "dhcp_socket_type": "udp", "fwrules": "1"}
    changed = firewall.settings("kea/dhcpv4", "dhcpv4", {"general": general}, "DHCP: general")
    subnets = [
        {
            "subnet": str(ip_network(scope["subnet"])),
            "description": scope["name"],
            "pools": f"{scope['range_start']}-{scope['range_end']}",
            "option_data_autocollect": "0",
            "option_data": {
                "routers": scope["gateway"],
                "domain_name_servers": ",".join(dhcp["dns"]),
                "domain_name": dhcp["domain"],
            },
        }
        for scope in dhcp["subnets"]
    ]
    changed |= firewall.items(
        "kea/dhcpv4", item_names("subnet"), "subnet4", "subnet", subnets, "DHCP scope", owned=lambda row: True
    )
    if changed:
        firewall.reload("kea/service/reconfigure")


def _radius(firewall: Firewall, config: Config, base: Path) -> None:
    radius = _template(config)["radius"]
    ca_name, certificate_name = _trust(firewall, config, base)
    clients = [
        {"enabled": "1", "name": f"nile-{index}", "ip": str(ip_network(cidr)), "secret": radius["shared_secret"]}
        for index, cidr in enumerate(radius["client_cidrs"], 1)
    ]
    everything = {"owned": lambda row: True}
    changed = firewall.items(
        "freeradius/client", item_names("client"), "client", "name", clients, "RADIUS client", **everything
    )
    segments = dict.fromkeys(user["netseg"] for user in radius["users"] if "netseg" in user)
    # The quotes are part of the value.
    pairs = [{"enabled": "1", "name": "Nile-Netseg", "operator": "=", "value": f'"{name}"'} for name in segments]
    changed |= firewall.items(
        "freeradius/avpair", item_names("avpair"), "avpair", "value", pairs, "RADIUS segment", **everything
    )
    ids = firewall.uuids("freeradius/avpair", "search_avpair", "value")
    users = [
        {
            "enabled": "1",
            "username": user["username"],
            "password": user["password"],
            "description": user.get("expect", ""),
            # None for a user that should fail on purpose.
            "linkedAVPair": ids.get(f'"{user["netseg"]}"', "") if "netseg" in user else "",
        }
        for user in radius["users"]
    ]
    changed |= firewall.items(
        "freeradius/user", item_names("user"), "user", "username", users, "RADIUS user", **everything
    )
    # Without vlanassign the plugin does not copy Nile-Netseg out of the PEAP tunnel, although no VLAN is assigned.
    general = {"enabled": "1", "vlanassign": "1", "log_authentication_request": "1"}
    changed |= firewall.settings("freeradius/general", "general", general, "RADIUS: general")
    eap = {
        "default_eap_type": "peap",
        "enable_client_cert": "1",
        "ca": ca_name,
        "certificate": certificate_name,
        # Without this, one user's certificate would get another user's segment.
        "check_tls_names": "1",
        "tls_min_version": "1.2",
    }
    changed |= firewall.settings("freeradius/eap", "eap", eap, "RADIUS: EAP")
    if changed:
        firewall.reload("freeradius/service/reconfigure")


def _trust(firewall: Firewall, config: Config, base: Path) -> tuple[str, str]:
    """Imports the CA, without its key, and the server certificate. Returns their internal names."""
    ca, certificate, key = (path.read_text() for path in certs.server_files(config, base))
    # Named after the content, so other certificates get entries of their own instead of a comparison of keys.
    ca_label, label = (f"{name} {_short(text)}" for name, text in (("Lab CA", ca), ("Lab RADIUS", certificate)))
    calls = ("search", "get", "add", "set")
    firewall.items(
        "trust/ca", calls, "ca", "descr", [{"descr": ca_label, "action": "existing", "crt_payload": ca}],
        "certificate", hidden=("action", "crt_payload"),
    )  # fmt: skip
    entry = {"descr": label, "action": "import", "crt_payload": certificate, "prv_payload": key}
    firewall.items(
        "trust/cert", calls, "cert", "descr", [entry], "certificate", hidden=("action", "crt_payload", "prv_payload")
    )
    found = []
    for area, wanted in (("trust/ca", ca_label), ("trust/cert", label)):
        rows = firewall.api.post(f"{area}/search", {"rowCount": -1})["rows"]
        found.append(next((row["refid"] for row in rows if row["descr"] == wanted), ""))
    return found[0], found[1]


def _short(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()[:8]


# 3. What students find ready-made


def _nile_infra(config: Config) -> list[str]:
    settings = _template(config)
    links = [str(ip_interface(uplink["ip"]).network) for uplink in settings["uplinks"]]
    return [*links, *(str(ip_network(text)) for text in settings["nile_infra_subnets"])]


def _rules(firewall: Firewall, config: Config, ports: dict[str, str]) -> None:
    settings, uplinks = _template(config), _uplinks(config, ports)
    group = {"ifname": GROUP, "members": ",".join(uplinks), "descr": "All links to the Nile switches"}
    if firewall.items("firewall/group", item_names("item"), "group", "ifname", [group], "interface group"):
        firewall.reload("firewall/group/reconfigure")

    scopes = settings["dhcp"]["subnets"]
    contents = [
        *((f"NET_{scope['name']}", "network", [str(ip_network(scope["subnet"]))]) for scope in scopes),
        ("NET_LAB", "network", [str(ip_network(scope["subnet"])) for scope in scopes]),
        ("HOST_DHCP", "host", [settings["dhcp"]["service_ip"]]),
        ("HOST_DNS", "host", settings["dhcp"]["dns"]),
        ("HOST_RADIUS", "host", [settings["radius"]["service_ip"]]),
        ("NILE_INFRA", "network", _nile_infra(config)),
        ("LAB_PRIVATE", "network", PRIVATE),
    ]
    aliases = [
        {"enabled": "1", "name": name, "type": kind, "content": "\n".join(values), "description": f"{CORE} ready-made"}
        for name, kind, values in contents
    ]
    ours = {"owned": lambda row: str(row.get("description", "")).startswith(CORE)}
    if firewall.items("firewall/alias", item_names("item"), "alias", "name", aliases, "alias", **ours):
        firewall.reload("firewall/alias/reconfigure")

    # Floating rules come before the students' group, interface rules after it. With one uplink, naming it would make
    # an interface rule, so these say "anywhere except management" instead.
    floating = {"interface": ",".join(uplinks)} if len(uplinks) > 1 else {"interface": "lan", "interfacenot": "1"}
    # Sloppy, because request and reply can use different uplinks.
    common = {"enabled": "1", "action": "pass", "quick": "1", "direction": "in", "ipprotocol": "inet"}
    common["statetype"] = "sloppy"
    rules = [
        {"description": f"{CORE} OSPF", "protocol": "OSPF"},
        {"description": f"{CORE} DHCP", "protocol": "UDP", "destination_net": "HOST_DHCP", "destination_port": "67"},
        {
            "description": f"{CORE} DNS",
            "protocol": "TCP/UDP",
            "destination_net": "HOST_DNS",
            "destination_port": "53",
        },
        {
            "description": f"{CORE} RADIUS",
            "protocol": "UDP",
            "destination_net": "HOST_RADIUS",
            "destination_port": "1812-1813",
        },
        {"description": f"{CORE} Nile's own traffic", "source_net": "NILE_INFRA"},
    ]
    rules = [{**common, **floating, "sequence": str(10 + index), **rule} for index, rule in enumerate(rules)]
    # Nothing allows a private destination, so clients cannot reach each other until a student allows it.
    internet = {"destination_net": "LAB_PRIVATE", "destination_not": "1", "sequence": "900"}
    rules += [{**common, **internet, "interface": port, "description": f"{CORE} Internet, {port}"} for port in uplinks]
    changed = firewall.items("firewall/filter", item_names("rule"), "rule", "description", rules, "rule", **ours)
    # Every private source, because segments on Nile's own DHCP use subnets that this firewall does not know.
    nat = {"enabled": "1", "interface": "lan", "ipprotocol": "inet", "protocol": "any", "source_net": "LAB_PRIVATE"}
    nat |= {"sequence": "100", "description": f"{CORE} Internet access"}
    # Automatic mode ignores this rule, and covers only the subnets that the firewall itself is in.
    mode = {"general": {"snat_mode": "advanced"}}
    changed |= firewall.settings("firewall/source_nat", "filter", mode, "NAT: manual mode")
    changed |= firewall.items(
        "firewall/source_nat", item_names("rule"), "rule", "description", [nat], "NAT rule", **ours
    )
    if changed:
        firewall.reload("firewall/filter/apply")


def _shaper(firewall: Firewall, config: Config, ports: dict[str, str]) -> None:
    settings, area = _template(config)["impairment"], "trafficshaper/settings"
    pipe = {"enabled": "0", "bandwidth": str(settings["bandwidth_gbit"]), "bandwidthMetric": "Gbit"}
    pipe |= {"delay": "", "plr": "", "description": settings["pipe_name"]}
    changed = firewall.items(
        area, ("search_pipes", *item_names("pipe")[1:]), "pipe", "description", [pipe], "shaper pipe"
    )
    target = firewall.uuids(area, "search_pipes", "description").get(settings["pipe_name"], "")
    # One per uplink: a rule on the group is accepted and never matches.
    rules = [
        {
            "enabled": "1",
            "sequence": str(index),
            "interface": port,
            "direction": "in",
            "proto": "ip",
            "source": ",".join(_nile_infra(config)),
            "source_not": "1",
            "target": target,
            "description": f"{CORE} {settings['pipe_name']} {port}",
        }
        for index, port in enumerate(_uplinks(config, ports), 1)
    ]
    changed |= firewall.items(
        area, ("search_rules", *item_names("rule")[1:]), "rule", "description", rules, "shaper rule"
    )
    if changed:
        firewall.reload("trafficshaper/service/reconfigure")


def _student(firewall: Firewall, config: Config) -> None:
    image = config["images"]["opnsense"]
    # The password cannot be read back, so a mark of it is kept in the live comment, keyed with the API secret.
    secret = firewall.api.session.auth[1].encode()
    mark = hmac.new(secret, image["student_password"].encode(), "sha256").hexdigest()[:16]
    user = {
        "name": image["student_username"],
        "descr": "Lab student",
        "disabled": "0",
        "scope": "user",
        "password": image["student_password"],
        "comment": f"labctl {mark}",
        "priv": ",".join(STUDENT_PAGES),
    }
    calls = ("search", "get", "add", "set")
    firewall.items("auth/user", calls, "user", "name", [user], "student account", hidden=("password",))


def _web_name(firewall: Firewall, config: Config, pod: dict[str, Any]) -> None:
    """OPNsense refuses requests for names that it does not know. The check stays on, and one name is added."""
    wanted, project = cloudflare.firewall_host(config, pod["id"]), f"{config['lab']['project_prefix']}{pod['id']}"
    if incus.execute("opnsense", "php", "-r", READ_WEB_NAMES, project=project, timeout=60).strip() == wanted:
        return
    firewall.changes.append("web page: host name for remote access")
    if firewall.dry_run:
        return
    incus.execute("opnsense", "php", "-r", WRITE_WEB_NAMES, "--", wanted, project=project, timeout=60)
    # Last of all, because the API is part of the page that restarts.
    incus.execute("opnsense", "configctl", "webgui", "restart", project=project, timeout=120)
    wait(firewall.api)
