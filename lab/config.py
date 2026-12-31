"""Reads lab-config.yaml and refuses it if anything is wrong. Nothing here writes to the server."""

from collections import Counter
from collections.abc import Iterable, Iterator
from ipaddress import IPv4Network, ip_address, ip_interface, ip_network
from itertools import combinations
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import yaml
from jsonschema import ValidationError

from lab import incus
from lab.errors import LabError
from lab.schema import VALIDATOR

Config = dict[str, Any]

GIB = 1024**3
CPU_OVERCOMMIT = 4
MEMORY_SHARE = 0.9  # 10% of the server's memory stays free


class _Loader(yaml.SafeLoader):
    """Refuses a setting written twice. Plain YAML would silently keep the last one."""

    def construct_mapping(self, node: yaml.MappingNode, deep: bool = False) -> dict:
        repeated = _repeated(key.value for key, _ in node.value if isinstance(key, yaml.ScalarNode))
        if repeated:
            raise yaml.constructor.ConstructorError(
                problem=f"{repeated[0]} is written twice in one section", problem_mark=node.start_mark
            )
        return super().construct_mapping(node, deep)


def load(path: Path) -> Config:
    """The config, after every check that needs neither the server nor other files."""
    try:
        if path.stat().st_mode & 0o077:
            raise LabError(f"{path} holds secrets but other users can read it. Run: chmod 600 {path}")
        with path.open(encoding="utf-8") as file:
            config = yaml.load(file, Loader=_Loader)  # noqa: S506 - a SafeLoader
    except OSError as error:
        raise LabError(f"cannot read {path}: {error.strerror}") from error
    except yaml.MarkedYAMLError as error:
        # Not str(error), which can quote the line and so a password.
        line = f" line {error.problem_mark.line + 1}" if error.problem_mark else ""
        raise LabError(f"{path}{line}: not valid YAML: {error.problem}") from error
    except (yaml.YAMLError, UnicodeDecodeError) as error:
        raise LabError(f"{path}: not a readable YAML file") from error

    problems = _shape_problems(config) or list(_rule_problems(config))
    if problems:
        raise LabError(*problems)
    return config


def check_surroundings(config: Config, base: Path) -> list[str]:
    """Checks the config against the files beside it and the live server. Returns warnings."""
    problems = list(_file_problems(config, base))
    problems += _management_port_problems(config, incus.get("/os/1.0/system/network"))
    capacity, warnings = _capacity(config, incus.get("/1.0/resources"))
    problems += capacity
    if problems:
        raise LabError(*problems)
    return warnings


def pod_names(config: Config) -> list[str]:
    return [f"{config['lab']['project_prefix']}{pod['id']}" for pod in config["pods"]]


def _repeated(values: Iterable[Any]) -> list[Any]:
    return [value for value, count in Counter(values).items() if count > 1]


# Shape


def _where(path: Iterable[str | int]) -> str:
    text = ""
    for part in path:
        text += f"[{part}]" if isinstance(part, int) else f".{part}"
    return text.lstrip(".") or "the file"


def _placeholders(value: Any, path: tuple = ()) -> Iterator[tuple]:
    if isinstance(value, dict):
        for key, item in value.items():
            yield from _placeholders(item, (*path, key))
    elif isinstance(value, list):
        for index, item in enumerate(value):
            yield from _placeholders(item, (*path, index))
    elif isinstance(value, str) and ("REPLACE" in value or "CHANGE_ME" in value):
        yield path


def _shape_problems(config: Any) -> list[str]:
    unfilled = list(_placeholders(config))
    problems = [f"{_where(path)}: still a placeholder, fill it in" for path in unfilled]
    for path in unfilled:
        if path[0] in ("cloudflare", "reset_hook"):
            problems.append(f"{path[0]}: remove or comment out the whole section if you do not use it yet")
    for error in sorted(VALIDATOR.iter_errors(config), key=lambda error: [str(part) for part in error.absolute_path]):
        if tuple(error.absolute_path) not in unfilled:
            problems += _explain(error)
    return list(dict.fromkeys(problems))


def _explain(error: ValidationError) -> list[str]:
    """Our own words, because jsonschema's messages quote the value, which may be a secret."""
    where, rule = _where(error.absolute_path), error.validator_value
    match error.validator:
        case "required":
            return [f"{_where([*error.absolute_path, name])}: missing" for name in rule if name not in error.instance]
        case "additionalProperties":
            unknown = [name for name in error.instance if name not in error.schema["properties"]]
            return [f"{_where([*error.absolute_path, name])}: unknown setting" for name in unknown]
        case "type":
            return [f"{where}: must be of type {rule if isinstance(rule, str) else ' or '.join(rule)}"]
        case "enum" if error.instance == "macos":
            return [f"{where}: macos is not supported in v1"]
        case "enum":
            return [f"{where}: must be one of {', '.join(rule)}"]
        case "minimum" | "maximum":
            return [f"{where}: must be from {error.schema['minimum']} to {error.schema['maximum']}"]
        case "exclusiveMinimum":
            return [f"{where}: must be more than {rule}"]
        case "minLength":
            return [f"{where}: must have at least {rule} characters"]
        case "minItems":
            return [f"{where}: must have at least {rule} entry"]
        case "format":
            return [f"{where}: not a valid IPv4 {'address' if rule == 'ipv4' else rule}"]
        case _:
            return [f"{where}: wrong format, see lab-config.yaml.example"]


# Rules between settings


def _rule_problems(config: Config) -> Iterator[str]:
    yield from _pod_problems(config)
    yield from _client_problems(config)
    yield from _address_problems(config)
    yield from _user_problems(config["pod_template"]["opnsense"]["radius"]["users"])
    if "cloudflare" in config:
        yield from _cloudflare_problems(config)
    if "reset_hook" in config:
        yield from _hook_problems(config)


def _hook_problems(config: Config) -> Iterator[str]:
    if "cloudflare" not in config:
        yield "reset_hook: needs the cloudflare section, because that is how the reservations app reaches it"
        return
    name, _, zone = config["reset_hook"]["hostname"].partition(".")
    site, domain = config["cloudflare"]["site"], config["cloudflare"]["base_domain"]
    if zone != domain:
        # Cloudflare's certificate covers one level only.
        yield f"reset_hook.hostname: must be one name directly under {domain}, for example {site}-hook.{domain}"
    if name.startswith(f"{site}-pod"):
        yield f"reset_hook.hostname: names that start with {site}-pod belong to the pods"


def _pod_problems(config: Config) -> Iterator[str]:
    pods, uplinks = config["pods"], config["pod_template"]["opnsense"]["uplinks"]
    for pod_id in _repeated(pod["id"] for pod in pods):
        yield f"pods: id {pod_id} is used twice"
    if len(uplinks) not in (1, 2, 4):
        yield f"pod_template.opnsense.uplinks: there are {len(uplinks)}, but only 1, 2 or 4 are supported"
    for name in _repeated(uplink["name"] for uplink in uplinks):
        yield f"pod_template.opnsense.uplinks: name {name} is used twice"
    for pod in pods:
        if len(pod["uplink_vlans"]) != len(uplinks):
            yield (
                f"pod {pod['id']}: uplink_vlans has {len(pod['uplink_vlans'])} entries, "
                f"but there are {len(uplinks)} uplinks. Give one VLAN per uplink"
            )
    for vlan in _repeated(vlan for pod in pods for vlan in pod["uplink_vlans"]):
        yield f"pods: VLAN {vlan} is used twice"

    macs = [mac.lower() for pod in pods for mac in pod["usb_macs"].values()]
    for mac in _repeated(macs):
        yield f"pods: usb_macs address {mac} is used twice"
    if config["incus"]["trunk_mac"].lower() in macs:
        yield "incus.trunk_mac: also listed under usb_macs. The trunk adapter must never go to a client"

    domains = [pod["testbed_domain"].lower() for pod in pods if "testbed_domain" in pod]
    for domain in _repeated(domains):
        yield f"pods: testbed_domain {domain} is used twice"
    if "reset_hook" in config and len(domains) != len(pods):
        yield "pods: every pod needs a testbed_domain, because reset_hook is set"


def _client_problems(config: Config) -> Iterator[str]:
    clients = config["pod_template"]["clients"]
    names = [client["name"] for client in clients]
    for name in _repeated(names):
        yield f"pod_template.clients: name {name} is used twice"
    if "opnsense" in names:
        yield "pod_template.clients: the name opnsense belongs to the firewall VM"
    for client in clients:
        if client["os"] == "linux":
            yield f"pod_template.clients: {client['name']}: Linux clients are not supported yet"
    for octet in _repeated(client["mgmt_host_octet"] for client in clients):
        yield f"pod_template.clients: mgmt_host_octet {octet} is used twice"
    for pod in config["pods"]:
        for name in dict.fromkeys(names):
            if name not in pod["usb_macs"]:
                yield f"pod {pod['id']}: usb_macs has no entry for client {name}"
        for name in pod["usb_macs"]:
            if name not in names:
                yield f"pod {pod['id']}: usb_macs lists {name}, which is not a client"


def _address_problems(config: Config) -> Iterator[str]:
    firewall, network = config["pod_template"]["opnsense"], config["incus"]["mgmt_network"]
    management = ip_network(network["subnet"])
    if management.prefixlen != 16:
        yield "incus.mgmt_network.subnet: must be a /16, because pod addresses are <a>.<b>.<pod>.<number>"
    if ip_address(network["mgmt_vm_ip"]) not in management:
        yield "incus.mgmt_network.mgmt_vm_ip: is outside mgmt_network.subnet"

    named: list[tuple[str, IPv4Network]] = [("incus.mgmt_network.subnet", management)]
    for uplink in firewall["uplinks"]:
        link = ip_interface(uplink["ip"])
        if link.network.prefixlen != 30 or link.ip != link.network[1]:
            yield f"uplink {uplink['name']}: must be the first address of a /30. Nile uses the second"
        named.append((f"uplink {uplink['name']}", link.network))
    scopes = [(f"DHCP subnet {scope['name']}", ip_network(scope["subnet"])) for scope in firewall["dhcp"]["subnets"]]
    named += scopes
    for service in ("dhcp", "radius"):
        named.append((f"{service}.service_ip", ip_network(firewall[service]["service_ip"])))
    for (name, one), (other_name, other) in combinations(named, 2):
        if one.overlaps(other):
            yield f"{name} ({one}) overlaps {other_name} ({other})"
    for text in firewall["nile_infra_subnets"]:
        for name, other in [named[0], *scopes]:
            if ip_network(text).overlaps(other):
                yield f"nile_infra_subnets {text} overlaps {name} ({other})"

    for name in _repeated(scope["name"] for scope in firewall["dhcp"]["subnets"]):
        yield f"dhcp.subnets: name {name} is used twice"
    for scope in firewall["dhcp"]["subnets"]:
        subnet = ip_network(scope["subnet"])
        gateway, start, end = (ip_address(scope[key]) for key in ("gateway", "range_start", "range_end"))
        if not all(address in subnet for address in (gateway, start, end)):
            yield f"DHCP subnet {scope['name']}: gateway and range must be inside {subnet}"
        elif start > end or start <= gateway <= end:
            yield f"DHCP subnet {scope['name']}: the range must run upwards and must not contain the gateway"


def _user_problems(users: list[dict[str, str]]) -> Iterator[str]:
    for name in _repeated(user["username"] for user in users):
        yield f"radius.users: {name} is listed twice"
    for user in users:
        if ("netseg" in user) == ("expect" in user):
            yield (
                f"radius.users: {user['username']} needs either netseg, or expect: no_segment "
                "for a user that should fail on purpose"
            )


def _cloudflare_problems(config: Config) -> Iterator[str]:
    settings, pods = config["cloudflare"], [pod["id"] for pod in config["pods"]]
    groups = settings["pod_access_groups"]
    for pod in dict.fromkeys(pods):
        if pod not in groups:
            yield f"cloudflare.pod_access_groups: has no entry for pod {pod}"
    for pod in groups:
        if pod not in pods:
            yield f"cloudflare.pod_access_groups: lists {pod}, which is not a pod"
    # Either mistake would let students into a pod that is not theirs.
    for group in _repeated(group for names in groups.values() for group in set(names)):
        yield f"cloudflare.pod_access_groups: group {group} is listed for more than one pod"
    if any(settings["instructor_group"] in names for names in groups.values()):
        yield "cloudflare.instructor_group: also listed under pod_access_groups. Its members can open every pod"
    for client in config["pod_template"]["clients"]:
        if client["name"] == "fw":
            yield "pod_template.clients: the name fw belongs to the firewall page"
        if len(f"{settings['site']}-pod{max(pods)}-{client['name']}") > 63:
            yield f"pod_template.clients: {client['name']}: too long for a host name together with cloudflare.site"


# Files and the live server


def _file_problems(config: Config, base: Path) -> Iterator[str]:
    windows = config["images"]["windows"]
    if any(client["os"] == "windows" for client in config["pod_template"]["clients"]):
        for key in ("iso_path", "virtio_iso_path"):
            if not (base / windows[key]).is_file():
                yield f"images.windows.{key}: file {windows[key]} not found"
        if not (base / windows["files_dir"]).is_dir():
            yield f"images.windows.files_dir: folder {windows['files_dir']} not found"

    given = config["pod_template"]["opnsense"]["radius"].get("tls_certs") or {}
    certs = {key: given.get(key) for key in ("ca_cert", "server_cert", "server_key")}
    if any(certs.values()):
        for key, path in certs.items():
            if not path:
                yield f"radius.tls_certs.{key}: missing. Give all three files, or none to generate them"
            elif not (base / path).is_file():
                yield f"radius.tls_certs.{key}: file {path} not found. Leave all three empty to generate them"


def _management_port_problems(config: Config, network: dict[str, Any]) -> list[str]:
    host = urlparse(config["incus"]["endpoint"]).hostname
    ports = network["state"]["interfaces"].values()
    macs = [port["hwaddr"].lower() for port in ports if host in (port.get("addresses") or [])]
    if not macs:
        return [f"incus.endpoint: no port of the server holds the address {host}"]
    if config["incus"]["trunk_mac"].lower() in macs:
        return ["incus.trunk_mac: this is the server's management port. The trunk needs its own port"]
    return []


def _bytes(size: str) -> int:
    return int(size[:-3]) * (GIB if size.endswith("GiB") else 1024**2)


def _capacity(config: Config, resources: dict[str, Any]) -> tuple[list[str], list[str]]:
    template = config["pod_template"]
    pod_vms = [template["opnsense"], *template["clients"]]
    vms = [config["mgmt_vm"], *pod_vms * len(config["pods"])]
    memory, limit = sum(_bytes(vm["memory"]) for vm in vms), resources["memory"]["total"] * MEMORY_SHARE
    cpus, threads = sum(vm["cpu"] for vm in vms), resources["cpu"]["total"]
    problems, warnings = [], []
    if memory > limit:
        problems.append(
            f"not enough memory: mgmt and all pods need {memory / GIB:.1f} GiB, but only {limit / GIB:.1f} GiB "
            "may be used (90% of the server). Use fewer pods or smaller VMs"
        )
    if cpus > CPU_OVERCOMMIT * threads:
        warnings.append(f"{cpus} virtual CPUs on {threads} real ones is over {CPU_OVERCOMMIT} to 1. Expect a slow lab")
    return problems, warnings
