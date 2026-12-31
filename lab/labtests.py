"""The automatic tests of the whole lab (spec 0012). Each one returns what it found, or raises Failed or NotRun.

A "blocked" result counts only together with a control: the same target, reached from an allowed place.
"""

import base64
import contextlib
import io
import json
import re
import shutil
import socket
import subprocess
import tempfile
import threading
import time
import uuid
import warnings
from collections import Counter
from collections.abc import Callable, Iterator
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from ipaddress import ip_address, ip_network
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import requests
from urllib3.exceptions import InsecureRequestWarning

from lab import cloudflare, golden, hook, images, incus, locks, opnsense, tofu, usb
from lab.errors import LabError
from lab.selftest import Failed, NotRun, Pod, Series, Test

RESET_LIMIT = 360  # The same 6 minutes as `reset --by`
RESTART_LIMIT = 60
ROUNDS = 3
DONGLE_SECONDS = 90
INTERNET = "8.8.8.8"
MARK = "labctl selftest"
WIFI_SIGN_IN = Path(__file__).with_name("wifi_sign_in.ps1")
LISTEN_PORT = 5555
PING_BYTES = 97  # An unusual size, so that the firewall can tell these pings from others
STUDENT_FILE = r"C:\Users\Public\Desktop\labctl-selftest.txt"


def expect(right: object, expected: str, found: object) -> None:
    if not right:
        raise Failed(f"expected {expected}, found {found}")


def quoted(text: str) -> str:
    """A PowerShell string that means exactly this text."""
    return f"[Text.Encoding]::UTF8.GetString([Convert]::FromBase64String('{base64.b64encode(text.encode()).decode()}'))"


# Group A. Always


def plan_again(series: Series) -> str:
    names = {image.kind: image.alias for image in images.wanted(series.config, series.path.parent)}
    with tempfile.TemporaryDirectory(prefix="labctl-") as folder:
        changes = tofu.summary(tofu.plan(series.path, Path(folder) / "plan", True, names))
    for pod in series.pods:
        found = opnsense.configure(series.config, pod.settings, series.path.parent, dry_run=True)
        changes += [f"{pod}: firewall {change}" for change in found]
    expect(not changes, "nothing to change", "; ".join(changes))
    return "nothing to change"


def machines(series: Series, pod: Pod) -> str:
    vms = golden.in_pods([pod.name])
    wanted = {golden.FIREWALL, *(client["name"] for client in pod.clients)}
    expect({vm.name for vm in vms} == wanted, f"the VMs {sorted(wanted)}", sorted(vm.name for vm in vms))
    for vm in vms:
        expect(vm.status() == "Running", f"{vm.name} running", vm.status())
        expect(vm.snapshots() == {golden.GOLDEN}, f"one snapshot, golden, of {vm.name}", sorted(vm.snapshots()))
    return f"{len(vms)} VMs run, each with its clean state"


def _network(pod: Pod, client: dict[str, Any]) -> None:
    pod.windows(client["name"], golden.NETWORK_CHECK.replace("@ADDRESS@", pod.address(client)))


def clones(series: Series) -> str:
    script = "(Get-CimInstance Win32_ComputerSystem).Name; (Get-LocalUser)[0].SID.AccountDomainSid.Value"

    def look(pair: tuple[Pod, dict[str, Any]]) -> list[str]:
        _network(*pair)
        return pair[0].windows(pair[1]["name"], script).split()

    pairs = [(pod, client) for pod in series.pods for client in pod.clients]
    with ThreadPoolExecutor(8) as pool:
        found = list(pool.map(look, pairs))
    for index, what in enumerate(("name", "SID")):
        values = [answer[index] for answer in found]
        expect(len(set(values)) == len(values), f"a different {what} on every client", values)
    return f"{len(found)} clients differ, all addresses static and right"


def desktops(series: Series, pod: Pod) -> str:
    silent = [client["name"] for client in pod.clients if not golden.answers_rdp(pod.address(client))]
    expect(not silent, "remote desktop on every client", f"no answer from {', '.join(silent)}")
    return f"{len(pod.clients)} answer"


def _opens(address: str, port: int) -> bool:
    try:
        socket.create_connection((address, port), timeout=4).close()
    except OSError:
        return False
    return True


def _opens_from(pod: Pod, client: str, address: str, port: int) -> bool:
    script = f"""
$c = New-Object Net.Sockets.TcpClient
try {{ $open = $c.ConnectAsync('{address}', {port}).Wait(4000) -and $c.Connected }} catch {{ $open = $false }}
"open=$open"
"""
    answer = pod.windows(client, script)
    expect(answer in ("open=True", "open=False"), "an answer from the test script", answer)
    return answer == "open=True"


def between_pods(series: Series, pod: Pod) -> str:
    if len(series.pods) < 2:
        raise NotRun("needs a second pod")
    other = series.pods[(series.pods.index(pod) + 1) % len(series.pods)]
    target = other.address(other.clients[0])
    expect(golden.answers_rdp(target), f"mgmt to reach {other} (control)", "no answer")
    expect(not _opens_from(pod, pod.clients[0]["name"], target, 3389), f"{other} blocked", "it is open")
    return f"{other} is blocked, and mgmt reaches the same address"


def server_closed(series: Series, pod: Pod) -> str:
    port = urlsplit(series.config["incus"]["endpoint"]).port or 8443
    bridge = str(ip_network(series.config["incus"]["mgmt_network"]["subnet"])[1])
    for target in (str(urlsplit(series.config["incus"]["endpoint"]).hostname), bridge):
        expect(_opens(target, port), "mgmt to reach the server (control)", f"no answer from {target}")
        answer = pod.firewall(f"nc -z -w 4 {target} {port} && echo open || echo closed")
        expect(answer.endswith("closed"), f"{target} blocked for the firewall VM", answer)
        found = _opens_from(pod, pod.clients[0]["name"], target, port)
        expect(not found, f"{target} blocked for {pod.clients[0]['name']}", "it is open")
    return "blocked from the firewall VM and a client, and mgmt reaches it"


def own_dongles(series: Series) -> str:
    reading, trunk = usb.read(series.config), series.config["incus"]["trunk_mac"].lower()
    expect(reading.trunk is not None, "the trunk adapter to be visible to the server", "it is not")
    wrong = [client.key for client in reading.clients if client.mac not in (client.seen or ())]
    expect(not wrong, "every client to have its own dongle", f"not {', '.join(wrong)}")
    holders = [
        client.key
        for client in reading.clients
        if trunk in (client.seen or ()) or (client.address and client.address == reading.trunk)
    ]
    expect(not holders, "the trunk adapter in no VM", ", ".join(holders))
    return f"{len(reading.clients)} clients have their own, and the trunk is in none"


def _watchdog_on() -> None:
    # Fixed program, no shell.
    command = ["systemctl", "is-active", "--quiet", "usb-watchdog.timer"]
    if subprocess.run(command, check=False).returncode:  # noqa: S603
        raise NotRun("the USB watchdog is switched off")


def _detach(pod: Pod, client: str) -> None:
    incus.run("profile", "device", "remove", f"{incus.REMOTE}:usb-{client}", usb.DEVICE, project=pod.name)


def _has_dongle(series: Series, pod: Pod, name: str) -> bool:
    client = next(one for one in usb.read(series.config).clients if (one.pod, one.name) == (pod.name, name))
    # The address too, because Windows still reports a detached dongle for half a minute.
    return bool(client.address) and client.mac in (client.seen or ())


def lost_dongle(series: Series) -> str:
    _watchdog_on()
    pod = series.pods[0]
    name = pod.clients[0]["name"]
    expect(_has_dongle(series, pod, name), f"{name} to start with its dongle", "it is missing")
    series.dirty.add(pod.name)
    with locks.one_pod(pod.name):  # Not while the watchdog is at work
        _detach(pod, name)
    start = time.monotonic()
    while not _has_dongle(series, pod, name):
        expect(time.monotonic() - start < DONGLE_SECONDS, f"it back within {DONGLE_SECONDS} s", "it is still missing")
        time.sleep(2)
    return f"{pod}/{name} had it back after {time.monotonic() - start:.0f} s (detached in software only)"


def _web_session(address: str, user: str, password: str) -> Callable[[str], int]:
    """Signs in to the firewall's page like a browser. Returns a function that opens a page and gives its answer."""
    session, base = requests.Session(), f"https://{address}"
    session.verify = False  # Its own certificate, and only mgmt can reach this address

    def ask(method: str, path: str, **options: Any) -> requests.Response:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", InsecureRequestWarning)
            try:
                return session.request(method, base + path, timeout=30, allow_redirects=False, **options)
            except requests.RequestException as error:
                raise Failed(f"the firewall's page {path}: {type(error).__name__}") from error

    token = re.search(r'<input type="hidden" name="([^"]+)" value="([^"]+)"', ask("GET", "/").text)
    if not token:
        raise Failed("the firewall's page has no sign in form")
    form = {token[1]: token[2], "usernamefld": user, "passwordfld": password, "login": "1"}
    expect(ask("POST", "/", data=form).status_code == 302, f"{user} to sign in", "the login was refused")
    return lambda path: ask("GET", path).status_code


def student_pages(series: Series, pod: Pod) -> str:
    image, address = series.config["images"]["opnsense"], urlsplit(pod.api().base).hostname
    allowed = ("/ui/firewall/alias", "/ui/firewall/filter", "/ui/trafficshaper", "/ui/diagnostics/firewall/log")
    refused = ("/ui/auth/user", "/system_general.php", "/ui/kea/dhcp/v4", "/ui/quagga/ospf/index")
    student = _web_session(str(address), image["student_username"], image["student_password"])
    admin = _web_session(str(address), "root", image["admin_password"])
    for page in allowed:
        expect((code := student(page)) == 200, f"{page} open for the student", code)
    for page in refused:
        expect((code := admin(page)) == 200, f"{page} open for the administrator (control)", code)
        expect((code := student(page)) != 200, f"{page} refused for the student", code)
    return f"{len(allowed)} pages open, {len(refused)} refused that the administrator can open"


# Group B. With the Nile switches


def _nile(pod: Pod) -> None:
    if not pod.online:
        raise NotRun("no Nile switch is an OSPF neighbour of this firewall")


def _wired(pod: Pod) -> None:
    _nile(pod)
    if not pod.wired:
        raise NotRun("this pod has no wired client")
    state = pod.windows(
        pod.wired,
        "Get-NetAdapter -Physical | Where-Object { $_.MediaType -eq '802.3' -and "
        "\"$($_.InterfaceDescription) $($_.PhysicalMediaType)\" -notmatch 'VirtIO|Bluetooth' } | "
        'ForEach-Object { "$($_.MediaConnectionState)" }',
    )
    if state != "Connected":
        raise NotRun(f"the cable of {pod.wired} is not connected ({state or 'no wired adapter'})")


def _online_client(pod: Pod) -> None:
    _wired(pod)
    if not pod.signed_in:
        raise NotRun("the wired client is not signed in, see B4")


def _wifi(pod: Pod) -> None:
    _nile(pod)
    if not pod.wifi:
        raise NotRun("this pod has no Wi-Fi client")
    if "wifi_ssid" not in pod.settings:
        raise NotRun("the config has no wifi_ssid for this pod")


def _sign_in(series: Series, pod: Pod, user: str, password: str | None, wifi: bool = False) -> str:
    """On the wired client with the lab's own script. Without a password: with the certificate of that name."""
    series.dirty.add(pod.name)
    find = """
$cert = Get-LabCertificate | Where-Object { $_.GetNameInfo('SimpleName', $false) -eq $user } | Select-Object -First 1
if (-not $cert) { 'Failed: this client has no certificate of that name.'; exit 0 }
"""
    if wifi:
        pod.on_wifi = ""
        define = WIFI_SIGN_IN.read_text(encoding="utf-8")
        connect = f"$ssid = {quoted(pod.settings['wifi_ssid'])}\nConnect-Wifi $ssid $user $word $cert"
    else:
        pod.signed_in = ""
        define, connect = "", "Connect-Wired $user $word { Start-Sleep -Milliseconds 500 } $cert"
    script = f"""
. C:\\LabTools\\system\\Wired-SignIn.ps1 -NoWindow
{define}
$user = {quoted(user)}; $word = {quoted(password or "")}; $cert = $null
{find if password is None else ""}
{connect}
"""
    answer = pod.windows(pod.wifi if wifi else pod.wired, script, timeout=150)
    if wifi and answer.endswith("did not finish."):
        # Seen once, at the first login after a reset. Once more, and the result says so.
        pod.unfinished += 1
        answer = pod.windows(pod.wifi, script, timeout=150)
    if found := re.fullmatch(r"Connected as '.*'\. Address: ([\d.]+)", answer):
        if wifi:
            pod.on_wifi = found[1]
        else:
            pod.signed_in = found[1]
    return answer


def _users(series: Series) -> list[dict[str, Any]]:
    return series.config["pod_template"]["opnsense"]["radius"]["users"]


def _scope(series: Series, address: str) -> str:
    scopes = [ip_network(scope["subnet"]) for scope in series.config["pod_template"]["opnsense"]["dhcp"]["subnets"]]
    return next((str(scope) for scope in scopes if ip_address(address) in scope), "")


def _all_sign_ins(series: Series, pod: Pod, wifi: bool) -> str:
    seen: dict[str, set[str]] = {}
    wrong, count = [], 0
    for user in (user for user in _users(series) if user.get("netseg")):
        ways = [("password", user["password"])] + ([("certificate", None)] if user.get("client_cert") else [])
        for way, password in ways * 2:
            answer, count = _sign_in(series, pod, user["username"], password, wifi), count + 1
            if wifi and count == 1 and answer.startswith("Failed: no answer from the Wi-Fi network"):
                raise NotRun(answer.removeprefix("Failed: "))
            address = pod.on_wifi if wifi else pod.signed_in
            if not address:
                wrong.append(f"{user['username']} by {way}: {answer}")
                continue
            if scope := _scope(series, address):
                pod.users[scope] = user
            else:
                wrong.append(f"{user['username']} by {way}: {address} is in no DHCP scope of the firewall")
            seen.setdefault(user["netseg"], set()).add(scope or address)
    expect(not wrong, "every sign in to end in a DHCP scope of the firewall", "; ".join(dict.fromkeys(wrong)))
    subnets = [next(iter(found)) for found in seen.values()]
    right = all(len(found) == 1 for found in seen.values()) and len(set(subnets)) == len(subnets)
    found = ", ".join(f"{segment} in {'/'.join(sorted(scopes))}" for segment, scopes in seen.items())
    expect(right, "one own scope for each segment, every time", found)
    return f"{count} sign ins: {found}"


def _all_refusals(series: Series, pod: Pod, wifi: bool) -> str:
    good = next(user for user in _users(series) if user.get("netseg"))
    tries = [(good["username"], "wrong-on-purpose", "a wrong password")]
    tries += [(u["username"], u["password"], u["username"]) for u in _users(series) if u.get("expect") == "no_segment"]
    for user, password, what in tries:
        answer = _sign_in(series, pod, user, password, wifi)
        expect(answer.startswith("Failed: the network refused"), f"{what} refused", answer)
    answer = _sign_in(series, pod, good["username"], good["password"], wifi)
    expect(pod.on_wifi if wifi else pod.signed_in, f"{good['username']} to get in afterwards (control)", answer)
    return f"refused: {', '.join(what for _, _, what in tries)}. {good['username']} gets in afterwards"


def sign_ins(series: Series, pod: Pod) -> str:
    _wired(pod)
    return _all_sign_ins(series, pod, wifi=False)


def refused_sign_ins(series: Series, pod: Pod) -> str:
    _wired(pod)
    return _all_refusals(series, pod, wifi=False)


def routes(series: Series, pod: Pod) -> str:
    _nile(pod)
    full = golden.full_uplinks(series.config, pod.settings)
    wanted = {uplink["name"] for uplink in pod.uplinks}
    expect(full == wanted, "OSPF Full on every uplink", f"only {sorted(full)}")
    known = json.loads(pod.firewall("vtysh -c 'show ip route ospf json' 2>/dev/null"))
    expect(known, "routes from the Nile switches", "none")
    for network, entries in known.items():
        hops = [hop for entry in entries if entry.get("selected") for hop in entry["nexthops"] if hop.get("active")]
        expect(len(hops) == len(wanted), f"{len(wanted)} equal next hops to {network}", len(hops))
    return f"Full on {len(full)} uplinks, {len(known)} routes with {len(wanted)} next hops each"


@contextlib.contextmanager
def _uplinks_down(series: Series, pod: Pod, numbers: list[int]) -> Iterator[None]:
    """Inside the firewall VM only. The server's network is not touched."""
    series.dirty.add(pod.name)
    try:
        pod.firewall("; ".join(f"ifconfig vtnet{number} down" for number in numbers) or "true")
        yield
    finally:
        pod.firewall("; ".join(f"ifconfig vtnet{number} up" for number in numbers) or "true")


def _wait_for_uplinks(series: Series, pod: Pod, wanted: set[str], seconds: int) -> None:
    end = time.monotonic() + seconds
    while (found := golden.full_uplinks(series.config, pod.settings)) != wanted:
        expect(time.monotonic() < end, f"OSPF Full on {sorted(wanted)} within {seconds} s", sorted(found))
        time.sleep(2)


def leases(series: Series, pod: Pod) -> str:
    _online_client(pod)
    if not _scope(series, pod.signed_in):
        raise NotRun(f"{pod.signed_in} does not come from the firewall's own DHCP, see B4")
    dead = series.config["pod_template"]["opnsense"]["ospf"]["dead_interval"]
    everything, found = {uplink["name"] for uplink in pod.uplinks}, []
    renew = """
$a = Get-NetAdapter -Physical | Where-Object { $_.MediaType -eq '802.3' -and
    "$($_.InterfaceDescription) $($_.PhysicalMediaType)" -notmatch 'VirtIO|Bluetooth' } | Select-Object -First 1
ipconfig /release "$($a.Name)" | Out-Null
ipconfig /renew "$($a.Name)" | Out-Null
(Get-NetIPAddress -InterfaceIndex $a.ifIndex -AddressFamily IPv4 -ErrorAction SilentlyContinue |
    Where-Object PrefixOrigin -eq 'Dhcp').IPAddress
"""
    for index, uplink in enumerate(pod.uplinks, 1):
        others = [number for number in range(1, len(pod.uplinks) + 1) if number != index]
        with _uplinks_down(series, pod, others):
            # The Nile switch notices a silent neighbour only after the dead interval.
            _wait_for_uplinks(series, pod, {uplink["name"]}, dead + 30)
            time.sleep(dead + 5 if others else 0)
            address = pod.windows(pod.wired, renew, timeout=150)
        expect(address and _scope(series, address), f"a lease through {uplink['name']} alone", address or "no address")
        found.append(f"{uplink['name']}: {address}")
        _wait_for_uplinks(series, pod, everything, dead + 60)
    return ", ".join(found)


FLOWS = """
$q = [byte[]](0,1,1,0,0,1,0,0,0,0,0,0,3,100,110,115,6,103,111,111,103,108,101,0,0,1,0,1)
$all = foreach ($n in 1..100) { $u = New-Object Net.Sockets.UdpClient; $u.Connect('@DNS@', 53); $u }
$any = New-Object Net.IPEndPoint([Net.IPAddress]::Any, 0)
$counts = foreach ($n in 1..@SECONDS@) {
    $t = [Diagnostics.Stopwatch]::StartNew()
    foreach ($u in $all) { try { [void]$u.Send($q, $q.Length) } catch {} }
    while ($t.ElapsedMilliseconds -lt 950) { Start-Sleep -Milliseconds 20 }
    $got = 0
    foreach ($u in $all) {
        $had = $false
        try { while ($u.Available) { [void]$u.Receive([ref]$any); $had = $true } } catch {}
        if ($had) { $got++ }
    }
    $got
}
$counts -join ' '
"""


def longest_outage(counts: list[int], enough: int = 95) -> int:
    """Length in seconds of the longest time in which more than a few flows had no answer."""
    longest = now = 0
    for count in counts:
        now = now + 1 if count < enough else 0
        longest = max(longest, now)
    return longest


def _packets(pod: Pod, number: int) -> int:
    """Packets of any kind that went over an uplink, both ways."""
    row = pod.firewall(f"netstat -I vtnet{number} -bn | grep '<Link'").split()
    return int(row[4]) + int(row[8])


def failover(series: Series, pod: Pod) -> str:
    _online_client(pod)
    if len(pod.uplinks) < 2:
        raise NotRun("needs two uplinks")
    dead, settle = series.config["pod_template"]["opnsense"]["ospf"]["dead_interval"], 15
    numbers = range(1, len(pod.uplinks) + 1)
    seconds = settle + dead + 25
    script = FLOWS.replace("@DNS@", series.config["pod_template"]["opnsense"]["dhcp"]["dns"][0])
    with ThreadPoolExecutor(1) as pool:
        before = [_packets(pod, number) for number in numbers]
        flows = pool.submit(pod.windows, pod.wired, script.replace("@SECONDS@", str(seconds)), seconds * 2 + 30)
        time.sleep(settle)
        middle = [_packets(pod, number) for number in numbers]
        with _uplinks_down(series, pod, [1]):
            _wait_for_uplinks(series, pod, {uplink["name"] for uplink in pod.uplinks[1:]}, 15)  # It is really down
            counts = [int(count) for count in flows.result().split()]
            after = [_packets(pod, number) for number in numbers]
    used = [now - then for now, then in zip(middle, before, strict=True)]
    rest = [now - then for now, then in zip(after, middle, strict=True)][1:]
    expect(len(counts) == seconds and min(counts[2:7]) >= 95, "100 flows answered at the start", counts[:8])
    expect(min(used) > 100, "every uplink to carry flows at the start", f"packets: {used}")
    outage = longest_outage(counts)
    expect(min(counts[-5:]) >= 95, "all flows answered again at the end", counts[-5:])
    expect(outage <= dead + 5, f"an outage of at most {dead} s", f"{outage} s")
    expect(max(rest) > 100, "the other uplinks to carry the flows", f"packets: {rest}")
    _wait_for_uplinks(series, pod, {uplink["name"] for uplink in pod.uplinks}, dead + 60)
    return f"{pod.uplinks[0]['name']} switched off at the firewall: flows were interrupted for {outage} s"


def inside_and_outside(series: Series, pod: Pod) -> str:
    _online_client(pod)
    page = """
try { (Invoke-WebRequest -UseBasicParsing -TimeoutSec 20 'http://www.msftconnecttest.com/connecttest.txt').Content }
catch { "failed: $($_.Exception.Message)" }
"""
    answer = pod.windows(pod.wired, page)
    expect(answer == "Microsoft Connect Test", "a web page by name", answer)
    return f"the page opens, and the log shows {_other_subnet_blocked(series, pod)} blocked"


def _other_subnet_blocked(series: Series, pod: Pod) -> str:
    """From the wired client to an address of another lab network. Returns that address."""
    scopes = series.config["pod_template"]["opnsense"]["dhcp"]["subnets"]
    other = next(one for one in reversed(scopes) if ip_address(pod.signed_in) not in ip_network(one["subnet"]))
    target = other["range_end"]
    expect(not _opens_from(pod, pod.wired, target, 3389), f"{target} blocked", "it is open")
    # Nobody has that address, so only the firewall's own log proves who stopped it.
    line = f",block,in,.*,{re.escape(pod.signed_in)},{re.escape(target)},"
    log = pod.firewall(f"sleep 2; tail -n 5000 /var/log/filter/latest.log | grep -cE '{line}' || true")
    expect(int(log) > 0, f"{pod.signed_in} to {target} in the firewall's log as blocked", "no such line")
    return str(target)


@contextlib.contextmanager
def impairment(series: Series, pod: Pod, **settings: str) -> Iterator[None]:
    """Changes the ready made pipe the way a student does, and puts it back."""
    series.dirty.add(pod.name)
    try:
        _set_pipe(series, pod, enabled="1", **settings)
        yield
    finally:
        _set_pipe(series, pod, enabled="0", delay="", plr="")


def _pipe(series: Series, pod: Pod) -> dict[str, Any]:
    name = series.config["pod_template"]["opnsense"]["impairment"]["pipe_name"]
    rows = pod.api().post("trafficshaper/settings/search_pipes", {"rowCount": -1})["rows"]
    return next(row for row in rows if row["description"] == name)


def _set_pipe(series: Series, pod: Pod, **settings: str) -> None:
    api = pod.api()
    answer = api.post(f"trafficshaper/settings/set_pipe/{_pipe(series, pod)['uuid']}", {"pipe": settings})
    expect(answer.get("result") == "saved", "the firewall to save the pipe", answer)
    api.post("trafficshaper/service/reconfigure")
    time.sleep(3)  # Packets that are on their way during the change can get lost


def _pings(pod: Pod, count: int, pause: int, client: str = "", target: str = INTERNET) -> tuple[int, float, float]:
    """How many pings from the wired client were lost, and the usual and the shortest time of the others in ms."""
    script = f"""
$sent = foreach ($n in 1..{count}) {{
    (New-Object Net.NetworkInformation.Ping).SendPingAsync('{target}', 3000, [byte[]]::new({PING_BYTES}))
    Start-Sleep -Milliseconds {pause} }}
$times = @(foreach ($one in $sent) {{
    try {{ if ($one.Wait(5000) -and $one.Result.Status -eq 'Success') {{ $one.Result.RoundtripTime }} }} catch {{}} }})
$times = @($times | Sort-Object)
"$({count} - $times.Count) $($times[[int][math]::Floor($times.Count / 2)]) $($times[0])"
"""
    lost, *rest = pod.windows(client or pod.wired, script, timeout=150).split()
    expect(rest, f"answers from {target}", "none at all")
    return int(lost), float(rest[0]), float(rest[1])


@contextlib.contextmanager
def _counted(pod: Pod) -> Iterator[Counter[str]]:
    """Counts the pings of `_pings` to the Internet on both sides of the firewall. Filled in at the end."""
    seen: Counter[str] = Counter()
    inside = [f"vtnet{n}" for n, _ in enumerate(pod.uplinks, 1)]
    # The IP packet is 28 bytes longer than what the ping carries.
    only = f"icmp and host {INTERNET} and ip[2:2] = {PING_BYTES + 28}"
    stop = "for f in /tmp/lab-pings.*.pid; do [ -f $f ] && kill $(cat $f) 2>/dev/null; done; sleep 1; "
    pod.firewall(f"""{stop}rm -f /tmp/lab-pings.*
for i in {" ".join(["vtnet0", *inside])}; do
    daemon -f -p /tmp/lab-pings.$i.pid -o /tmp/lab-pings.$i.txt timeout 200 tcpdump -lnni $i '{only}' > /dev/null 2>&1
done; sleep 2""")
    try:
        yield seen
    finally:
        lines = pod.firewall(stop + "cd /tmp && grep -H 'ICMP echo' lab-pings.*.txt; rm -f lab-pings.*").splitlines()
        for line in lines:
            side = "outside" if line.startswith("lab-pings.vtnet0.") else "inside"
            seen[f"{side} {'request' if 'echo request' in line else 'reply'}"] += 1


def packet_loss(series: Series, pod: Pod) -> str:
    _online_client(pod)
    with impairment(series, pod, plr="10"):
        with_pipe = _pings(pod, 500, 40)[0] / 5
    with _counted(pod) as seen:
        lost = _pings(pod, 500, 40)[0]
    expect(6 <= with_pipe <= 14, "6 to 14% loss at a setting of 10%", f"{with_pipe:.1f}%")
    # A dongle, a cable or the network can lose a ping, so only the firewall's own loss counts, in both directions.
    # But nearly all have to reach it, or its count proves nothing.
    expect(seen["inside request"] >= 475, "at least 475 of 500 pings at the firewall", seen["inside request"])
    asked, answered = seen["inside request"] - seen["outside request"], seen["outside reply"] - seen["inside reply"]
    what = f"{asked} requests and {answered} replies lost in the firewall"
    expect(asked == answered == 0, "no loss in the firewall without it", what)
    elsewhere = f". {lost} of 500 were lost outside the firewall" if lost else ""
    return f"{with_pipe:.1f}% at a setting of 10%, none in the firewall without{elsewhere}"


def delay(series: Series, pod: Pod) -> str:
    _online_client(pod)
    before = _pings(pod, 20, 100)[1]
    with impairment(series, pod, delay="100"):
        during = _pings(pod, 20, 100)[1]
    expect(90 <= during - before <= 120, "about 100 ms more", f"{before:.0f} ms, then {during:.0f} ms")
    return f"{before:.0f} ms, then {during:.0f} ms"


# Group C. With Wi-Fi


def wifi_sign_ins(series: Series, pod: Pod) -> str:
    _wifi(pod)
    return f"{_all_sign_ins(series, pod, wifi=True)}. {_all_refusals(series, pod, wifi=True)}{_unfinished(pod)}"


def _unfinished(pod: Pod) -> str:
    count, pod.unfinished = pod.unfinished, 0
    return f". {count} logins did not finish at first, and worked when tried again" if count else ""


def _two_clients(series: Series, pod: Pod) -> dict[str, str]:
    """Both clients in the network of the first user. Names and addresses, the Wi-Fi client first."""
    _wifi(pod)
    _wired(pod)
    user = next(user for user in _users(series) if user.get("netseg"))
    for wifi in (True, False):
        answer = _sign_in(series, pod, user["username"], user["password"], wifi)
        if not (pod.on_wifi if wifi else pod.signed_in):
            raise NotRun(f"{pod.wifi if wifi else pod.wired} is not signed in: {answer}. See {'C1' if wifi else 'B4'}")
    scopes = {_scope(series, pod.on_wifi), _scope(series, pod.signed_in)}
    expect(len(scopes) == 1 and "" not in scopes, "both clients in one network", f"{pod.on_wifi} and {pod.signed_in}")
    return {pod.wifi: pod.on_wifi, pod.wired: pod.signed_in}


def _allow(series: Series, pod: Pod, address: str) -> str:
    """The rule of the lab guide's Exercise 1, for the network of this address. Returns its ID."""
    series.dirty.add(pod.name)
    scope = next(
        one["name"]
        for one in series.config["pod_template"]["opnsense"]["dhcp"]["subnets"]
        if ip_address(address) in ip_network(one["subnet"])
    )
    api, network = pod.api(), f"NET_{scope}"
    rule = {"enabled": "1", "action": "pass", "quick": "1", "interface": "SWITCH_ECMP", "direction": "in"}
    rule |= {"ipprotocol": "inet", "protocol": "any", "source_net": network, "destination_net": network}
    answer = api.post("firewall/filter/add_rule", {"rule": rule | {"description": MARK}})
    expect(answer.get("result") == "saved", "the firewall to save the rule", answer)
    api.post("firewall/filter/apply")
    return answer["uuid"]


@contextlib.contextmanager
def _allowed(series: Series, pod: Pod, address: str) -> Iterator[None]:
    rule = _allow(series, pod, address)
    try:
        yield
    finally:
        api = pod.api()
        api.post(f"firewall/filter/del_rule/{rule}")
        api.post("firewall/filter/apply")
        # Connections that were allowed would go on working.
        pod.firewall(f"pfctl -q -k {pod.on_wifi} -k {pod.signed_in}; pfctl -q -k {pod.signed_in} -k {pod.on_wifi}")


def _reach(pod: Pod, clients: dict[str, str]) -> dict[str, tuple[bool, bool]]:
    """From each client to the other one, by ping and by TCP. The target listens, and Windows lets it answer."""
    listen = f"""
$new = @{{ DisplayName = '{MARK}'; Direction = 'Inbound'
    Protocol = 'TCP'; LocalPort = {LISTEN_PORT}; Action = 'Allow' }}
$rule = New-NetFirewallRule @new
$listener = [Net.Sockets.TcpListener]::new([Net.IPAddress]::Any, {LISTEN_PORT}); $listener.Start()
try {{
    # Proves that the listener itself works, so that a failure from outside is the network's.
    $own = New-Object Net.Sockets.TcpClient; $own.Connect('127.0.0.1', {LISTEN_PORT}); $own.Close()
    Start-Sleep -Seconds 35; 'listened'
}} finally {{ $listener.Stop(); $rule | Remove-NetFirewallRule }}
"""

    def ask(client: str, target: str) -> tuple[bool, bool]:
        time.sleep(12)  # The other client's listener is ready
        script = f"""
$ping = $false
foreach ($n in 1..4) {{
    if ((New-Object Net.NetworkInformation.Ping).Send('{target}', 1500).Status -eq 'Success') {{ $ping = $true }} }}
$c = New-Object Net.Sockets.TcpClient
try {{ $open = $c.ConnectAsync('{target}', {LISTEN_PORT}).Wait(4000) -and $c.Connected }} catch {{ $open = $false }}
"$ping $open"
"""
        answer = pod.windows(client, script)
        expect(re.fullmatch("(True|False) (True|False)", answer), "an answer from the test script", answer)
        ping, _, tcp = answer.partition(" ")
        return ping == "True", tcp == "True"

    first, second = clients
    with ThreadPoolExecutor(4) as pool:
        listeners = [pool.submit(pod.windows, client, listen, 90) for client in clients]
        there, back = pool.submit(ask, first, clients[second]), pool.submit(ask, second, clients[first])
        found = {f"{first} to {second}": there.result(), f"{second} to {first}": back.result()}
        for listener in listeners:
            expect(listener.result() == "listened", "a client to listen", listener.result())
    return found


def _expect_reach(found: dict[str, tuple[bool, bool]], wanted: bool, when: str) -> None:
    said = "; ".join(f"{way}: ping {ping}, TCP {tcp}" for way, (ping, tcp) in found.items())
    right = all(one is wanted for pair in found.values() for one in pair)
    expect(right, f"both clients {'open' if wanted else 'blocked'} {when}", said)


def two_clients(series: Series, pod: Pod) -> str:
    """Resets the pod itself, so it has its own locks. The open state in the middle is the control."""
    with locks.one_pod(pod.name):
        clients = _two_clients(series, pod)
        blocked = _reach(pod, clients)
        with _allowed(series, pod, pod.on_wifi):
            opened = _reach(pod, clients)
            _other_subnet_blocked(series, pod)
        _expect_reach(blocked, False, "without a rule")
        _expect_reach(opened, True, "with the rule")
        _allow(series, pod, pod.on_wifi)  # Stays, so that the reset has something to remove
    series.reset(pod)
    with locks.one_pod(pod.name):
        _expect_reach(_reach(pod, _two_clients(series, pod)), False, "after the reset")
    said = "ping and TCP both ways: blocked, open with the rule of Exercise 1, blocked after a reset"
    return said + _unfinished(pod)


def delay_between(series: Series, pod: Pod) -> str:
    clients = _two_clients(series, pod)
    with _allowed(series, pod, pod.on_wifi):
        # The shortest time, because Wi-Fi adds anything from 0 to 300 ms to each ping by itself.
        before = _pings(pod, 60, 100, pod.wifi, clients[pod.wired])[2]
        with impairment(series, pod, delay="100"):
            during = _pings(pod, 60, 100, pod.wifi, clients[pod.wired])[2]
    # Request and reply both enter the firewall from the switch.
    expect(180 <= during - before <= 240, "about 200 ms more", f"{before:.0f} ms, then {during:.0f} ms")
    return f"{before:.0f} ms, then {during:.0f} ms"


def one_address(series: Series, pod: Pod) -> str:
    _wifi(pod)
    _wired(pod)
    scopes = series.config["pod_template"]["opnsense"]["dhcp"]["subnets"]
    small = next((one for one in scopes if one["range_start"] == one["range_end"]), None)
    if not small:
        raise NotRun("no DHCP scope has only one address")
    user = pod.users.get(str(ip_network(small["subnet"])))
    if not user:
        raise NotRun(f"no user of the lab ends in {small['subnet']}, see B4 and C1. It needs a Nile segment and a user")
    series.dirty.add(pod.name)
    pod.firewall(golden.FORGET_LEASES + "configctl kea start; sleep 3")
    first = _sign_in(series, pod, user["username"], user["password"], wifi=True)
    expect(pod.on_wifi == small["range_start"], f"{small['range_start']} for the first client", first)
    second = _sign_in(series, pod, user["username"], user["password"])
    expect(second.endswith("the network gave no address."), "no address for the second client", second)
    return f"the first client got {pod.on_wifi}, the second got no address"


# Group D. Remote access


def published(series: Series) -> str:
    if not cloudflare.enabled(series.config):
        raise NotRun("remote access is not switched on")
    links = cloudflare.links(series.config)
    for pod, name, link in links:
        expect(link.startswith("https://"), f"an address for pod {pod} {name}", link)
        try:
            answer = requests.get(link, timeout=30, allow_redirects=False)
        except requests.RequestException as error:
            raise Failed(f"{link}: {type(error).__name__}") from error
        host = urlsplit(answer.headers.get("Location", "")).hostname or ""
        right = answer.status_code == 302 and host.endswith(".cloudflareaccess.com")
        expect(right, f"{name} of pod {pod} to lead to the sign in page", f"{answer.status_code} {host}")
    behind = [pod for pod in series.pods if not all(golden.answers_rdp(pod.address(one)) for one in pod.clients)]
    expect(not behind, "the desktops behind them to answer mgmt (control)", f"not in {', '.join(map(str, behind))}")
    return f"{len(links)} addresses all lead to the sign in page"


def cloudflare_again(series: Series) -> str:
    if not cloudflare.enabled(series.config):
        raise NotRun("remote access is not switched on")
    with contextlib.redirect_stdout(io.StringIO()) as said:
        cloudflare.apply(series.config, dry_run=True)
    lines = said.getvalue().strip().splitlines()
    expect(lines == ["Cloudflare: nothing to change."], "nothing to change", "; ".join(lines))
    return "nothing to change"


def reset_messages(series: Series) -> str:
    """As the reservations app would, but from mgmt, so without the service token. Resets the first pod."""
    if "reset_hook" not in series.config:
        raise NotRun("the config has no reset_hook section")
    pod, secret = series.pods[0], series.config["reset_hook"]["signing_secret"]
    local = f"http://{hook.ADDRESS[0]}:{hook.ADDRESS[1]}"

    def call(path: str, body: bytes | None = None, signed: bool = True) -> tuple[int, dict[str, Any]]:
        stamp = str(int(time.time()))
        headers = {"X-HOL-Timestamp": stamp, "X-HOL-Signature": hook.sign(secret, stamp, body or path.encode())}
        try:
            answer = requests.request(
                "POST" if body else "GET", local + path, data=body, headers=headers if signed else {}, timeout=5
            )
        except requests.RequestException as error:
            raise Failed(f"the reset service does not answer: {type(error).__name__}") from error
        return answer.status_code, answer.json()

    def message(domain: str) -> tuple[str, bytes]:
        name = str(uuid.uuid4())
        content = {"event": "booking.ended", "deliveryId": name, "testbed": {"domain": domain}, "resetBy": None}
        return name, json.dumps(content).encode()

    expect(call("/health")[0] == 200, "the service to answer a signed call", call("/health")[0])
    name, body = message(pod.settings["testbed_domain"])
    expect(call("/resets", body, signed=False)[0] == 401, "an unsigned message to be refused", "it was not")
    expect(call("/resets", message("unknown.invalid")[1])[0] == 404, "an unknown domain to be refused", "it was not")
    expect(call(f"/resets/{name}")[0] == 404, "nothing saved by an unsigned message", "a job")
    if cloudflare.enabled(series.config):
        address = f"https://{series.config['reset_hook']['hostname']}/health"
        try:
            code = requests.get(address, timeout=30, allow_redirects=False).status_code
        except requests.RequestException as error:
            raise Failed(f"{address}: {type(error).__name__}") from error
        expect(code in (302, 401, 403), "Cloudflare to refuse a call without the service token", code)

    pod.signed_in = pod.on_wifi = ""
    series.dirty.add(pod.name)
    codes = [call("/resets", body)[0] for _ in range(2)]
    expect(codes == [202, 200], "the message accepted once, and known the second time", codes)
    end = time.monotonic() + 2 * golden.READY_SECONDS
    while (job := call(f"/resets/{name}")[1])["state"] not in hook.FINAL and time.monotonic() < end:
        time.sleep(3)
    expect(job["state"] == hook.DONE, "the pod reset", f"{job['state']} {job['reason'] or ''}")
    series.dirty.discard(pod.name)
    took = datetime.fromisoformat(job["finishedAt"]) - datetime.fromisoformat(job["startedAt"])
    return f"unsigned and unknown messages refused, the same message twice reset {pod} once, in {took.seconds} s"


# Resets


def _traffic(pod: Pod, stop: threading.Event) -> str:
    """Small bursts until told to stop. Returns what was lost, or nothing."""
    peer = str(ip_network(pod.uplinks[0]["ip"], strict=False)[2])
    sent = lost = 0
    while not stop.is_set():
        answers = [golden.answers_rdp(pod.address(client)) for client in pod.clients]
        sent, lost = sent + len(answers), lost + answers.count(False)
        if pod.online:
            said = pod.firewall(f"ping -q -c 50 -i 0.1 -t 15 {peer} || true")
            found = re.search(r"(\d+) packets transmitted, (\d+) packets received", said)
            sent, lost = sent + 50, lost + 50 - (int(found[2]) if found else 0)
    return f"{lost} of {sent} lost"


def _add_rule(pod: Pod) -> None:
    rule = {"enabled": "1", "action": "pass", "interface": opnsense.GROUP, "direction": "in", "ipprotocol": "inet"}
    api = pod.api()
    answer = api.post("firewall/filter/add_rule", {"rule": {**rule, "protocol": "ICMP", "description": MARK}})
    expect(answer.get("result") == "saved", "the firewall to save a rule", answer)
    api.post("firewall/filter/apply")


def _traces(series: Series, pod: Pod, client: str) -> list[str]:
    """What is left of the made up student."""
    rows = pod.api().post("firewall/filter/search_rule", {"rowCount": -1})["rows"]
    found = ["the rule"] if any(row.get("description") == MARK for row in rows) else []
    if _pipe(series, pod)["enabled"] == "1":
        found.append("the delay")
    if pod.windows(client, f"Test-Path '{STUDENT_FILE}'") == "True":
        found.append("the file")
    return found


def one_reset(series: Series) -> str:
    pod, others = series.pods[0], series.pods[1:]
    client = pod.clients[0]["name"]
    series.dirty.add(pod.name)
    pod.windows(client, f"Set-Content '{STUDENT_FILE}' 'left by a test'")
    _add_rule(pod)
    _set_pipe(series, pod, enabled="1", delay="50")
    everything = ["the rule", "the delay", "the file"]
    expect((found := _traces(series, pod, client)) == everything, "the made up changes to be there first", found)
    stop = threading.Event()
    with ThreadPoolExecutor(1) as pool:
        traffic = pool.submit(_traffic, others[0], stop) if others else None
        try:
            restarted, ready = series.reset(pod)
        finally:
            stop.set()
        if traffic:
            series.disturbed = traffic.result()
    series.alone = ready
    series.times.append(f"{pod} alone: started again after {restarted} s, ready after {ready} s")
    expect(not (found := _traces(series, pod, client)), "nothing left", ", ".join(found))
    expect(restarted <= RESTART_LIMIT, f"a restart within {RESTART_LIMIT} s", f"{restarted} s")
    return f"file, rule and delay are gone. Started again after {restarted} s, ready after {ready} s"


def others_during_reset(series: Series) -> str:
    if len(series.pods) < 2:
        raise NotRun("needs a second pod")
    if series.disturbed is None:
        raise NotRun("A10 did not get far enough to measure it")
    expect(series.disturbed.startswith("0 of "), f"no loss in {series.pods[1]}", series.disturbed)
    return f"{series.pods[1]}: {series.disturbed}"


def dongle_during_reset(series: Series) -> str:
    _watchdog_on()
    pod = series.pods[0]
    name = pod.clients[-1]["name"]
    expect(_has_dongle(series, pod, name), f"{name} to start with its dongle", "it is missing")
    _, ready = series.reset(pod, first=lambda: _detach(pod, name))
    expect(_has_dongle(series, pod, name), f"{name} to have its dongle again", "it is missing")
    return f"{pod} was ready after {ready} s, and {name} has its dongle again (detached in software only)"


def _load(stop: threading.Event, load: list[float], free: list[float]) -> None:
    while not stop.wait(5):
        with contextlib.suppress(LabError, KeyError):
            found = incus.get("/1.0/resources")
            load.append(found["load"]["average1min"] / found["cpu"]["total"] * 100)
            free.append((found["memory"]["total"] - found["memory"]["used"]) / 1024**3)


def all_resets(series: Series) -> str:
    slow, slowest = [], 0
    load: list[float] = []
    free: list[float] = []
    stop = threading.Event()
    watcher = threading.Thread(target=_load, args=(stop, load, free), daemon=True)
    watcher.start()

    def one(pod: Pod) -> tuple[str, int | None]:
        try:
            ready = series.reset(pod)[1]
        except LabError as error:
            return f"{pod} failed: {error}", None
        return f"{pod} {ready} s", ready

    try:
        for number in range(1, ROUNDS + 1):
            with ThreadPoolExecutor(len(series.pods)) as pool:
                found = list(pool.map(one, series.pods))
            each = ", ".join(text for text, _ in found)
            series.times.append(f"All {len(found)} pods at once, round {number}: {each}")
            slow += [f"round {number}: {text}" for text, ready in found if ready is None or ready > RESET_LIMIT]
            slowest = max(slowest, *(ready or 0 for _, ready in found))
    finally:
        stop.set()
    alone = f"{series.alone} s" if series.alone else "not measured"
    if load:
        series.times.append(f"Server: at most {max(load):.0f}% load, at least {min(free):.0f} GiB memory free")
    expect(not slow, f"every pod ready within {RESET_LIMIT} s", "; ".join(slow))
    return f"{ROUNDS} rounds, {len(series.pods)} pods. The slowest took {slowest} s, one pod alone {alone}"


def addresses_again(series: Series, pod: Pod) -> str:
    for client in pod.clients:
        _network(pod, client)
    return f"{desktops(series, pod)}, addresses unchanged"


def no_secrets(series: Series) -> str:
    journalctl = shutil.which("journalctl")
    if not journalctl:
        raise NotRun("there is no journal here")
    since = f"--since=@{int(series.started.timestamp())}"
    # Fixed program, no shell.
    said = subprocess.run([journalctl, since, "--no-pager"], capture_output=True, text=True, check=True)  # noqa: S603
    places = {
        "a command line": series.leaks,
        "the journal": series.exposed(said.stdout),
        "the results": series.exposed("\n".join(one.reason for one in series.results)),
    }
    found = [f"{', '.join(sorted(names))} in {place}" for place, names in places.items() if names]
    expect(not found, "no secret anywhere", "; ".join(found))
    return f"{len(series.secrets)} secrets, none on a command line, in the journal or in the results"


# In this order, because the resets clean up after the others.
TESTS = [
    Test("A1", "Plan the configuration again", plan_again, limit=600),
    Test("A2", "Every VM runs and has a clean state", machines, each=True),
    Test("A3", "Windows clients differ and are set up right", clones),
    Test("A4", "Remote desktop from mgmt", desktops, each=True),
    Test("A5", "Another pod is blocked", between_pods, each=True),
    Test("A6", "The server is blocked", server_closed, each=True),
    Test("A7", "Every client has its own dongle", own_dongles),
    Test("A8", "A lost dongle returns", lost_dongle, own_locks=True),
    Test("A9", "Student pages of the firewall", student_pages, each=True),
    Test("B4", "Wired sign in, by password and certificate", sign_ins, each=True, limit=1200),
    Test("B5", "Wired sign in is refused", refused_sign_ins, each=True, limit=600),
    Test("B1", "OSPF neighbours and routes", routes, each=True),
    Test("B6", "Internet yes, other subnet no", inside_and_outside, each=True),
    Test("B7", "Packet loss", packet_loss, each=True),
    Test("B8", "Delay to the Internet", delay, each=True),
    Test("B2", "A lease through each uplink alone", leases, each=True, limit=1800),
    Test("B3", "One uplink fails under 100 flows", failover, each=True, limit=600),
    Test("C1", "Wi-Fi sign in, allowed and refused", wifi_sign_ins, each=True, limit=1500),
    Test("C3", "Delay between two clients", delay_between, each=True, limit=600),
    Test("C4", "The scope with one address", one_address, each=True, limit=600),
    Test("C2", "Two clients of one network", two_clients, each=True, limit=1800, own_locks=True),
    Test("D1", "Published addresses ask for a sign in", published),
    Test("D2", "Compare with the Cloudflare account", cloudflare_again),
    Test("D3", "Messages to the reset service", reset_messages, limit=1500),
    Test("A10", "Reset one pod after a student", one_reset, limit=900, own_locks=True),
    Test("A11", "Another pod notices nothing", others_during_reset),
    Test("A12", "A dongle is lost as a reset starts", dongle_during_reset, limit=900, own_locks=True),
    Test("A13", "Reset all pods at once, 3 times", all_resets, limit=2400, own_locks=True),
    Test("A14", "Addresses after the resets", addresses_again, each=True),
    Test("A15", "No secret leaked", no_secrets),
    Test("P1", "Unplug and move dongles, unplug the trunk", never="needs hands at the server"),
    Test("P2", "Reboot the server", never="mgmt runs on it, and it needs the owner's yes"),
    Test("P3", "Click through the wired sign in window", never="needs a person in a remote desktop session"),
    Test("P4", "Follow the whole student lab guide", never="a person must judge it"),
    Test("P5", "Sign in through Cloudflare, copy files, WARP", never="needs real accounts and devices"),
    Test("P6", "The pod stays online in the Nile Portal", never="must be read in the portal"),
    Test("P7", "Loss of a whole Nile switch", never="needs hands at the switch"),
    Test("P8", "Remote desktop after 3 hours", never="too long for an install. Run it once by hand"),
]
