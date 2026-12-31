"""Remote access through Cloudflare (spec 0010): one tunnel per lab, and one sign in per pod.

Always compares with what the account holds. Only objects that carry this lab's name are ever changed or deleted.
The order of the steps is the safety: a run that stops half way leaves something unreachable, never something open.
"""

import json
import os
import subprocess
from collections.abc import Callable
from dataclasses import dataclass, field
from ipaddress import ip_network
from pathlib import Path
from typing import Any

import requests

from lab import images
from lab.errors import LabError

Config = dict[str, Any]
Row = dict[str, Any]

API = "https://api.cloudflare.com/client/v4"
# Which lab was published last, to clean up after `site` or `base_domain` changes. Never a secret.
STATE = Path("/var/lib/labctl/cloudflare.json")

SERVICE = "labctl-cloudflared.service"
UNIT_FILE = Path("/etc/systemd/system") / SERVICE
# The service runs as a user of its own. systemd hands it a copy of the token, which only root can read on disk.
UNIT = """\
# Written by labctl apply. Changes made here are overwritten.
[Unit]
Description=Cloudflare tunnel of the lab
Wants=network-online.target
After=network-online.target

[Service]
Type=notify
DynamicUser=yes
LoadCredential=token:{token_file}
ExecStart=/usr/bin/cloudflared --no-autoupdate tunnel run --token-file ${{CREDENTIALS_DIRECTORY}}/token
Restart=always
RestartSec=5

[Install]
WantedBy=multi-user.target
"""

HOOK = "reset-hook"  # Spec 0011
HOOK_ADDRESS = "127.0.0.1:8011"

NEW = "(new)"  # Stands for the ID of something that a dry run did not create
DESKTOP_RECORD = "240.0.0.0"  # Never used: Cloudflare answers for the name itself
NOTHING_ELSE = {"service": "http_status:404"}


class Unreachable(LabError):
    """Cloudflare did not answer. Nothing is wrong with the settings."""


class Api:
    def __init__(self, token: str):
        self.session = requests.Session()
        self.session.headers["Authorization"] = f"Bearer {token}"

    def get(self, path: str, **query: Any) -> Any:
        return self._ask("GET", path, params=query)["result"]

    def every(self, path: str, **query: Any) -> list[Row]:
        found, page = [], 1
        while True:
            answer = self._ask("GET", path, params={**query, "per_page": 100, "page": page})
            rows = answer["result"] or []
            found += rows
            if not rows or len(found) >= (answer.get("result_info") or {}).get("total_count", 0):
                return found
            page += 1

    def send(self, method: str, path: str, body: Any = None) -> Any:
        return self._ask(method, path, json=body).get("result")

    def _ask(self, method: str, path: str, **options: Any) -> dict[str, Any]:
        # The path without the IDs says enough, and keeps messages readable.
        what = "/".join(part for part in path.split("/") if len(part) < 32)
        try:
            answer = self.session.request(method, API + path, timeout=60, **options)
        except requests.RequestException as error:
            raise Unreachable(f"Cloudflare {what}: {type(error).__name__}") from error
        if answer.status_code == 429 or answer.status_code >= 500:
            raise Unreachable(f"Cloudflare {what}: answered {answer.status_code}")
        try:
            content = answer.json()
        except ValueError as error:
            raise Unreachable(f"Cloudflare {what}: did not answer with JSON") from error
        if answer.status_code >= 400 or not content.get("success"):
            reasons = "; ".join(f"{item.get('message')} ({item.get('code')})" for item in content.get("errors") or [])
            hint = ". Check cloudflare.api_token and its rights" if answer.status_code in (401, 403) else ""
            raise LabError(f"Cloudflare {what}: answered {answer.status_code}: {reasons}{hint}")
        return content


@dataclass(frozen=True)
class Kind:
    """One sort of object. `key` is the field that tells two of them apart."""

    name: str
    path: str
    key: str = "name"
    update: str = "PUT"
    by_comment: bool = False  # Whether the comment says whose it is. Otherwise the name does
    query: tuple[tuple[str, str], ...] = ()


LIVE = (("is_deleted", "false"),)
TUNNEL = Kind("tunnel", "/accounts/{account}/cfd_tunnel", query=LIVE)
NETWORK = Kind("virtual network", "/accounts/{account}/teamnet/virtual_networks", update="PATCH", query=LIVE)
POLICY = Kind("policy", "/accounts/{account}/access/policies")
APP = Kind("application", "/accounts/{account}/access/apps")
ROUTE = Kind("route", "/accounts/{account}/teamnet/routes", "network", "PATCH", by_comment=True, query=LIVE)
TARGET = Kind("target", "/accounts/{account}/infrastructure/targets", "hostname")
RECORD = Kind("host name", "/zones/{zone}/dns_records", "name", by_comment=True)


@dataclass(frozen=True)
class Page:
    """Something that people open under a host name of its own."""

    pod: int
    name: str
    address: str
    client: str = ""  # Empty for the firewall page
    host: str = ""  # Set for the reset service, whose name the config gives. No person signs in there


@dataclass
class Wanted:
    pages: list[Page] = field(default_factory=list)
    groups: dict[int, list[str]] = field(default_factory=dict)  # Who may enter each pod
    service_token: str = ""  # ID of the only thing that may reach the reset service


def matches(live: Any, wanted: Any) -> bool:
    """Whether everything that we set is as we set it. Other fields are ignored, extra list entries are not."""
    if isinstance(wanted, dict):
        return isinstance(live, dict) and all(matches(live.get(key), value) for key, value in wanted.items())
    if isinstance(wanted, list):
        left = list(live or [])
        for value in wanted:
            found = next((index for index, item in enumerate(left) if matches(item, value)), None)
            if found is None:
                return False
            del left[found]
        return not left
    return live == wanted


def enabled(config: Config) -> bool:
    return config.get("cloudflare", {}).get("enabled", True) and "cloudflare" in config


def firewall_host(config: Config, pod: int) -> str:
    """The name under which people open a firewall page, or nothing without remote access."""
    if not enabled(config):
        return ""
    return f"{config['cloudflare']['site']}-pod{pod}-fw.{config['cloudflare']['base_domain']}"


def _wanted(config: Config, only: int | None = None) -> Wanted:
    wanted = Wanted()
    if not enabled(config):
        return wanted
    settings, network = config["cloudflare"], ip_network(config["incus"]["mgmt_network"]["subnet"])
    for pod in config["pods"]:
        number = pod["id"]
        if only not in (None, number):
            continue
        wanted.groups[number] = [*settings["pod_access_groups"][number], settings["instructor_group"]]
        wanted.pages.append(Page(number, f"pod{number}-fw", str(network[number * 256 + 1])))
        for client in config["pod_template"]["clients"]:
            address = str(network[number * 256 + client["mgmt_host_octet"]])
            wanted.pages.append(Page(number, f"pod{number}-{client['name']}", address, client["name"]))
    if "reset_hook" in config and only is None:
        wanted.service_token = config["reset_hook"]["access_service_token_id"]
        wanted.pages.append(Page(0, HOOK, HOOK_ADDRESS, host=config["reset_hook"]["hostname"]))
    return wanted


class Account:
    """The objects of one lab in one Cloudflare account."""

    def __init__(self, token: str, site: str, base_domain: str, dry_run: bool = False):
        self.api, self.dry_run = Api(token), dry_run
        self.site, self.domain, self.label = site, base_domain, f"labctl-{site}"
        zones = [zone for zone in self.api.get("/zones", name=base_domain) if zone["name"] == base_domain]
        if not zones:
            raise LabError(
                f"cloudflare.base_domain: the token sees no zone {base_domain}. "
                "It must be the zone itself, and the token needs Zone Read on it"
            )
        self.ids = {"zone": zones[0]["id"], "account": zones[0]["account"]["id"]}
        self.gone = False  # In a dry run: everything of ours counts as already removed
        self.changed = False
        self._live: dict[Kind, list[Row]] = {}

    def host(self, page: Page) -> str:
        return page.host or f"{self.site}-{page.name}.{self.domain}"

    def path(self, kind: Kind, row: Row | None = None) -> str:
        return kind.path.format(**self.ids) + (f"/{row['id']}" if row else "")

    def rows(self, kind: Kind) -> list[Row]:
        if kind not in self._live:
            self._live[kind] = self.api.every(self.path(kind), **dict(kind.query))
        return self._live[kind]

    def forget(self) -> None:
        """Reads everything again when it is next needed."""
        self._live.clear()

    def is_ours(self, kind: Kind, row: Row) -> bool:
        if kind.by_comment:
            return row.get("comment") == self.label
        name = row.get(kind.key) or ""
        return name == self.label or name.startswith(f"{self.label}-")

    def ours(self, kind: Kind) -> list[Row]:
        return [] if self.gone else [row for row in self.rows(kind) if self.is_ours(kind, row)]

    def find(self, kind: Kind, key: str) -> Row | None:
        return next((row for row in self.ours(kind) if row[kind.key] == key), None)

    def _say(self, what: str, done: str) -> None:
        self.changed = True
        print(f"Cloudflare: {what} {'will be ' if self.dry_run else ''}{done}", flush=True)

    # Reading

    def conflicts(self, wanted: Wanted) -> list[str]:
        """Names that we need and that belong to someone else."""
        hosts = {self.host(page) for page in wanted.pages}
        problems = [
            f"the DNS name {row['name']} ({row['type']}) already exists in Cloudflare and is not from this lab"
            for row in self.rows(RECORD)
            if row["name"] in hosts and not self.is_ours(RECORD, row)
        ]
        for app in self.rows(APP):
            if self.is_ours(APP, app):
                continue
            places = [app.get("domain"), *(app.get("self_hosted_domains") or [])]
            places += [item.get("uri") for item in app.get("destinations") or []]
            for host in sorted({(place or "").partition("/")[0] for place in places} & hosts):
                problems.append(f"the Cloudflare application {app['name']!r} already protects {host}")
        networks = {row["id"] for row in self.ours(NETWORK)}
        needed = {f"{page.address}/32" for page in wanted.pages if page.client}
        problems += [
            f"the Cloudflare route {row['network']} in our virtual network is not from this lab"
            for row in self.rows(ROUTE)
            if row["network"] in needed and row.get("virtual_network_id") in networks and not self.is_ours(ROUTE, row)
        ]
        tunnel = self.find(TUNNEL, self.label)
        if tunnel and tunnel.get("config_src") != "cloudflare":
            problems.append(f"the Cloudflare tunnel {self.label} is not remotely managed. Delete it and try again")
        return problems

    def login_provider(self, name: str | None) -> str:
        """The ID of the login provider that tells us a person's groups."""
        found = self.api.every(f"/accounts/{self.ids['account']}/access/identity_providers")
        usable = [
            row for row in found if row["type"] == "oidc" and "groups" in (row.get("config", {}).get("claims") or [])
        ]
        if name:
            usable = [row for row in usable if row["name"] == name]
        if len(usable) == 1:
            return usable[0]["id"]
        if usable:
            names = ", ".join(row["name"] for row in usable)
            raise LabError(f"cloudflare.login_provider: more than one fits, so give the name of one: {names}")
        raise LabError(
            f"cloudflare.login_provider: {name or 'the account'} is not or has no OIDC login "
            "that passes on the claim 'groups'"
        )

    # Changing

    def put(self, kind: Kind, body: Row) -> Row:
        """Makes one object as wanted, and returns it as it is now."""
        live, what = self.find(kind, body[kind.key]), f"{kind.name} {body[kind.key]}"
        if live and matches(live, body):
            return live
        self._say(what, "changed" if live else "created")
        if self.dry_run:
            return {"id": NEW, "aud": NEW, **(live or {}), **body}
        method = kind.update if live else "POST"
        row = {**body, **self.api.send(method, self.path(kind, live), body)}
        self._live[kind] = [other for other in self.rows(kind) if other is not live] + [row]
        return row

    def drop(self, kind: Kind, unwanted: Callable[[Row], bool]) -> None:
        for row in [row for row in self.ours(kind) if unwanted(row)]:
            self._say(f"{kind.name} {row[kind.key]}", "removed")
            if not self.dry_run:
                self.api.send("DELETE", self.path(kind, row))
            self._live[kind] = [other for other in self.rows(kind) if other is not row]

    def drop_others(self, kind: Kind, wanted: set[str]) -> None:
        """Removes ours that are not wanted, and all but one of those that are there twice."""
        seen: set[str] = set()

        def unwanted(row: Row) -> bool:
            key = row[kind.key]
            twice = key in seen
            seen.add(key)
            return twice or key not in wanted

        self.drop(kind, unwanted)

    def ingress(self, tunnel: Row | None) -> list[Row]:
        """The host names that the tunnel serves now."""
        if tunnel is None or tunnel["id"] == NEW:
            return []
        settings = (self.api.get(self.path(TUNNEL, tunnel) + "/configurations") or {}).get("config") or {}
        return settings.get("ingress") or []

    def serve(self, tunnel: Row, rules: list[Row]) -> None:
        """Replaces all host names of the tunnel at once, because that is the only way."""
        live, rules = self.ingress(tunnel), [*rules, NOTHING_ELSE]
        # In order, because the first rule that fits is used.
        if len(live) == len(rules) and all(matches(now, rule) for now, rule in zip(live, rules, strict=True)):
            return
        self._say(f"tunnel settings of {self.label}", "changed")
        if not self.dry_run:
            # warp-routing is what lets the browser desktops use the tunnel's routes.
            body = {"config": {"ingress": rules, "warp-routing": {"enabled": True}}}
            self.api.send("PUT", self.path(TUNNEL, tunnel) + "/configurations", body)

    def publish(self, config: Config, wanted: Wanted, whole: bool) -> None:
        """Brings the account to the wanted state. Only a whole run removes anything."""
        account = f"/accounts/{self.ids['account']}"
        team = self.api.get(f"{account}/access/organizations")["auth_domain"].removesuffix(".cloudflareaccess.com")
        login = self.login_provider(config["cloudflare"].get("login_provider"))
        desktops = [page for page in wanted.pages if page.client]
        if whole:
            self.drop_others(RECORD, {self.host(page) for page in wanted.pages})

        network = self.put(NETWORK, {"name": self.label, "comment": self.label, "is_default_network": False})
        tunnel = self.put(TUNNEL, {"name": self.label, "config_src": "cloudflare"})
        targets = {
            f"{self.label}-{page.name}": {
                "hostname": f"{self.label}-{page.name}",
                "ip": {"ipv4": {"ip_addr": page.address, "virtual_network_id": network["id"]}},
            }
            for page in desktops
        }
        # Two targets cannot share an address, so a wrong one goes before the right one is made.
        self.drop(
            TARGET,
            lambda row: not matches(row, targets[row["hostname"]]) if row["hostname"] in targets else whole,
        )
        if whole:
            self.drop_others(ROUTE, {f"{page.address}/32" for page in desktops})

        policies = {pod: self._policy(pod, groups, login) for pod, groups in wanted.groups.items()}
        if wanted.service_token:
            policies[0] = self._service_policy(wanted.service_token)
        apps = {page: self._app(page, policies[page.pod], login) for page in wanted.pages}
        for page in desktops:
            route = {"network": f"{page.address}/32", "comment": self.label}
            self.put(ROUTE, route | {"tunnel_id": tunnel["id"], "virtual_network_id": network["id"]})
        for target in targets.values():
            self.put(TARGET, target)

        rules = [self._rule(page, app, team) for page, app in apps.items() if not page.client]
        if not whole:
            ready = {rule["hostname"] for rule in rules}
            others = [rule for rule in self.ingress(tunnel) if rule.get("hostname") and rule["hostname"] not in ready]
            rules = [*others, *rules]
        self.serve(tunnel, sorted(rules, key=lambda rule: rule["hostname"]))
        token = None
        if tunnel["id"] != NEW:
            token = self.api.get(self.path(TUNNEL, tunnel) + "/token")
        for change in start_service(token, self.dry_run):
            self._say(change, "changed")

        for page in wanted.pages:
            record = {"type": "A", "content": DESKTOP_RECORD}
            if not page.client:
                record = {"type": "CNAME", "content": f"{tunnel['id']}.cfargotunnel.com"}
            self.put(RECORD, {"name": self.host(page), **record, "proxied": True, "ttl": 1, "comment": self.label})
        if whole:
            # Last, so that nothing loses its sign in while it can still be reached.
            self.drop_others(APP, {f"{self.label}-{page.name}" for page in wanted.pages})
            self.drop_others(POLICY, {policy["name"] for policy in policies.values()})
            self.drop_others(TUNNEL, {self.label})
            self.drop_others(NETWORK, {self.label})

    def _policy(self, pod: int, groups: list[str], login: str) -> Row:
        include = [
            {"oidc": {"identity_provider_id": login, "claim_name": "groups", "claim_value": group}}
            for group in dict.fromkeys(groups)
        ]
        copy = ["text", "file"]
        clipboard = {
            "allowed_clipboard_local_to_remote_formats": copy,
            "allowed_clipboard_remote_to_local_formats": copy,
        }
        body = {"name": f"{self.label}-pod{pod}", "decision": "allow", "include": include, "exclude": [], "require": []}
        return self.put(POLICY, body | {"connection_rules": {"rdp": clipboard}})

    def _service_policy(self, token: str) -> Row:
        """Lets in one service token, and never a person."""
        include = [{"service_token": {"token_id": token}}]
        body = {"name": f"{self.label}-{HOOK}", "decision": "non_identity", "include": include}
        return self.put(POLICY, body | {"exclude": [], "require": []})

    def _app(self, page: Page, policy: Row, login: str) -> Row:
        host, name = self.host(page), f"{self.label}-{page.name}"
        body = {
            "name": name,
            "type": "rdp" if page.client else "self_hosted",
            "domain": host,
            "destinations": [{"type": "public", "uri": host}],
            "allowed_idps": [login],
            "auto_redirect_to_identity": True,
            "session_duration": "24h",
            "policies": [{"id": policy["id"], "precedence": 1}],
        }
        if page.host:
            body |= {"auto_redirect_to_identity": False, "app_launcher_visible": False}
        if page.client:
            attributes = {"target_attributes": {"hostname": [name]}}
            body["target_criteria"] = [{"port": 3389, "protocol": "RDP", "include": attributes}]
        return self.put(APP, body)

    def _rule(self, page: Page, app: Row, team: str) -> Row:
        # The firewall makes its own certificate. cloudflared checks the sign in once more.
        access = {"required": True, "teamName": team, "audTag": [app["aud"]]}
        if page.host:
            return {
                "hostname": page.host,
                "service": f"http://{page.address}",
                "originRequest": {"access": access},
            }
        return {
            "hostname": self.host(page),
            "service": f"https://{page.address}",
            "originRequest": {"noTLSVerify": True, "access": access},
        }

    def remove(self) -> None:
        """Removes everything of this lab, and stops the tunnel."""
        self.drop(RECORD, lambda row: True)
        tunnel = self.find(TUNNEL, self.label)
        if tunnel:
            self.serve(tunnel, [])
        for change in stop_service(self.dry_run):
            self._say(change, "removed")
        for kind in (TARGET, ROUTE, APP, POLICY):
            self.drop(kind, lambda row: True)
        for row in [] if self.dry_run else self.ours(TUNNEL):
            # A tunnel cannot be deleted while Cloudflare still remembers a connection.
            self.api.send("DELETE", self.path(TUNNEL, row) + "/connections")
        self.drop(TUNNEL, lambda row: True)
        self.drop(NETWORK, lambda row: True)


# The service on mgmt


def _token_file() -> Path:
    return images.SECRETS / "cloudflared-token"


def systemctl(*args: str) -> bool:
    try:
        # Fixed program, no shell.
        result = subprocess.run(  # noqa: S603
            ["systemctl", *args],  # noqa: S607
            stdin=subprocess.DEVNULL,
            capture_output=True,
            timeout=180,
        )
    except (FileNotFoundError, subprocess.TimeoutExpired) as error:
        raise LabError(f"systemctl {args[0]}: {type(error).__name__}. Run labctl on mgmt") from error
    return result.returncode == 0


def _read(path: Path) -> str | None:
    try:
        return path.read_text()
    except FileNotFoundError:
        return None
    except OSError as error:
        raise LabError(f"cannot read {path}: {error.strerror}. Run labctl as root on mgmt") from error


def _write(path: Path, text: str, mode: int) -> None:
    """Replaces a file in one step. It never exists with wider rights than `mode`."""
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    draft = path.with_name(f".{path.name}.new")
    draft.unlink(missing_ok=True)
    with os.fdopen(os.open(draft, os.O_WRONLY | os.O_CREAT | os.O_EXCL, mode), "w") as file:
        file.write(text)
    draft.replace(path)


def start_service(token: str | None, dry_run: bool) -> list[str]:
    """Runs cloudflared with this token, and restarts it only when something changed. No token: not known yet."""
    unit = UNIT.format(token_file=_token_file())
    wrong_unit, wrong_token = _read(UNIT_FILE) != unit, token is None or _read(_token_file()) != token
    if not (wrong_unit or wrong_token) and systemctl("is-active", "--quiet", SERVICE):
        return []
    if not dry_run:
        if token is None:
            raise LabError("Cloudflare gave no token for the tunnel")
        if wrong_token:
            _write(_token_file(), token, 0o600)
        if wrong_unit:
            _write(UNIT_FILE, unit, 0o644)
        systemctl("daemon-reload")
        # Ready only once the tunnel is connected, because cloudflared tells systemd so.
        if not (systemctl("enable", SERVICE) and systemctl("restart", SERVICE)):
            raise LabError(f"the tunnel does not start. See: journalctl -u {SERVICE}")
    return [f"service {SERVICE} on mgmt"]


def stop_service(dry_run: bool) -> list[str]:
    if _read(UNIT_FILE) is None and _read(_token_file()) is None:
        return []
    if not dry_run:
        if UNIT_FILE.exists() and not systemctl("disable", "--now", SERVICE):
            raise LabError(f"the tunnel does not stop. See: systemctl status {SERVICE}")
        UNIT_FILE.unlink(missing_ok=True)
        _token_file().unlink(missing_ok=True)
        systemctl("daemon-reload")
    return [f"service {SERVICE} on mgmt"]


# What labctl calls


def _last() -> dict[str, str] | None:
    text = _read(STATE)
    if text is None:
        return None
    try:
        last = json.loads(text)
        return {"site": last["site"], "base_domain": last["base_domain"]}
    except (ValueError, KeyError, TypeError) as error:
        raise LabError(f"{STATE} is damaged. It must hold the last site and base_domain") from error


def _open(config: Config, only: int | None, dry_run: bool) -> tuple[Account | None, Account | None]:
    """The account as it should be, and the one to clean up first. Reads only, and finds every wrong setting."""
    last = _last()
    if "cloudflare" not in config:
        if last:
            raise LabError(
                "the cloudflare section is gone, but this lab is still published. "
                "Put it back with `enabled: false`, run labctl apply, and then remove it"
            )
        return None, None
    settings = config["cloudflare"]
    now = {"site": settings["site"], "base_domain": settings["base_domain"]}
    old = None
    if last and last != now:
        if only is not None:
            raise LabError("cloudflare: site or base_domain changed. Run labctl apply without --pod")
        old = Account(settings["api_token"], **last, dry_run=dry_run)
    account = Account(settings["api_token"], **now, dry_run=dry_run)
    if enabled(config):
        account.login_provider(settings.get("login_provider"))
        problems = account.conflicts(_wanted(config, only))
        if problems:
            raise LabError(*problems)
    return account, old


def check(config: Config, only: int | None = None) -> None:
    """Finds a wrong token or setting, or a name that is taken, before anything is changed."""
    _open(config, only, dry_run=True)


def apply(config: Config, only: int | None = None, dry_run: bool = False) -> None:
    """Brings Cloudflare to the wanted state. With `only`, creates and updates that pod and removes nothing."""
    account, old = _open(config, only, dry_run)
    if account is None:
        return
    if only is not None and not enabled(config):
        print("Cloudflare: remote access is switched off. Run labctl apply without --pod to remove it")
        return
    if old:
        old.remove()
        account.forget()
        account.gone = dry_run
    if enabled(config):
        if not dry_run:
            # Before the first object, so that a run that stops half way is not forgotten.
            _write(STATE, json.dumps({"site": account.site, "base_domain": account.domain}), 0o644)
        account.publish(config, _wanted(config, only), whole=only is None)
    else:
        account.remove()
        if not dry_run:
            STATE.unlink(missing_ok=True)
    if not (account.changed or (old and old.changed)):
        print("Cloudflare: nothing to change.")


def links(config: Config) -> list[tuple[int, str, str]]:
    """(pod, VM, address for the browser) of everything that people open."""
    if not enabled(config):
        return []
    settings, result = config["cloudflare"], []
    try:
        account = Account(settings["api_token"], settings["site"], settings["base_domain"])
        network = account.find(NETWORK, account.label)
        published = {row["name"] for row in account.ours(RECORD)}
        missing = "not published yet"
    except LabError:
        network, published, missing = None, set(), "unknown"
    for page in _wanted(config).pages:
        if page.host:
            continue  # Not for people
        name = f"{settings['site']}-{page.name}.{settings['base_domain']}"
        host = f"https://{name}"
        if network is None or name not in published:
            host = missing
        elif page.client:
            host += f"/rdp/{network['id']}/{page.address}/3389"
        result.append((page.pod, page.client or "opnsense", host))
    return result
