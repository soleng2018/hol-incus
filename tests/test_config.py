import pytest

from lab import config
from lab.errors import LabError
from tests.conftest import MANAGEMENT_MAC


def firewall(c):
    return c["pod_template"]["opnsense"]


def clients(c):
    return c["pod_template"]["clients"]


def check(path):
    return config.check_surroundings(config.load(path), path.parent)


def test_filled_examples_are_valid(example, write, server):
    assert check(write(example)) == []


def test_optional_sections_can_be_left_out(settings, write, server):
    del settings["cloudflare"], settings["reset_hook"]
    for pod in settings["pods"]:
        del pod["testbed_domain"]
    firewall(settings)["radius"]["tls_certs"] = {"ca_cert": "", "server_cert": None}
    assert check(write(settings)) == []


# One bad config per rule: what to break, and a part of the message it must give.
BAD = {
    "duplicate pod id": (lambda c: c["pods"][1].update(id=1), "id 1 is used twice"),
    "pod id range": (lambda c: c["pods"][0].update(id=255), "pods[0].id: must be from 1 to 254"),
    "vlan count": (lambda c: c["pods"][0].update(uplink_vlans=[101]), "pod 1: uplink_vlans has 1 entries"),
    "three uplinks": (
        lambda c: firewall(c)["uplinks"].append({"name": "uplink3", "ip": "172.16.251.1/30", "peer": "x"}),
        "there are 3, but only 1, 2 or 4",
    ),
    "duplicate vlan": (lambda c: c["pods"][1].update(uplink_vlans=[101, 202]), "VLAN 101 is used twice"),
    "duplicate mac, other case": (
        lambda c: c["pods"][1]["usb_macs"].update({"win-wifi-1": "AA:BB:CC:DD:EE:01"}),
        "aa:bb:cc:dd:ee:01 is used twice",
    ),
    "duplicate octet": (lambda c: clients(c)[1].update(mgmt_host_octet=11), "mgmt_host_octet 11 is used twice"),
    "octet of the firewall": (lambda c: clients(c)[0].update(mgmt_host_octet=1), "must be from 2 to 254"),
    "missing usb_macs": (lambda c: c["pods"][1]["usb_macs"].pop("win-wifi-2"), "pod 2: usb_macs has no entry for"),
    "extra usb_macs": (
        lambda c: c["pods"][0]["usb_macs"].update(ghost="aa:bb:cc:dd:ee:99"),
        "lists ghost, which is not a client",
    ),
    "mgmt overlaps uplink": (
        lambda c: firewall(c)["uplinks"][0].update(ip="10.250.9.1/30"),
        "incus.mgmt_network.subnet (10.250.0.0/16) overlaps uplink uplink1",
    ),
    "mgmt overlaps dhcp": (
        lambda c: c["incus"]["mgmt_network"].update(subnet="192.168.0.0/16", mgmt_vm_ip="192.168.0.2"),
        "overlaps DHCP subnet SEG18",
    ),
    "mgmt overlaps service": (
        lambda c: firewall(c)["dhcp"].update(service_ip="10.250.0.9"),
        "overlaps dhcp.service_ip",
    ),
    "service inside uplink": (
        lambda c: firewall(c)["radius"].update(service_ip="172.16.1.2"),
        "uplink uplink2 (172.16.1.0/30) overlaps radius.service_ip",
    ),
    "trunk missing": (lambda c: c["incus"].pop("trunk_mac"), "incus.trunk_mac: missing"),
    "trunk is a dongle": (lambda c: c["incus"].update(trunk_mac="AA:BB:CC:DD:EE:01"), "also listed under usb_macs"),
    "trunk is management": (lambda c: c["incus"].update(trunk_mac=MANAGEMENT_MAC), "server's management port"),
    "user with neither": (lambda c: firewall(c)["radius"]["users"][0].pop("expect"), "bob needs either netseg"),
    "user with both": (lambda c: firewall(c)["radius"]["users"][0].update(netseg="X"), "bob needs either netseg"),
    "duplicate domain": (
        lambda c: c["pods"][1].update(testbed_domain="NileWorkshop-1.com"),
        "testbed_domain nileworkshop-1.com is used twice",
    ),
    "hook without cloudflare": (lambda c: c.pop("cloudflare"), "reset_hook: needs the cloudflare section"),
    "hook in another zone": (
        lambda c: c["reset_hook"].update(hostname="a.b.example.com"),
        "reset_hook.hostname: must be one name directly under example.com",
    ),
    "hook with the name of a pod": (
        lambda c: c["reset_hook"].update(hostname=c["cloudflare"]["site"] + "-pod1-fw.example.com"),
        "belong to the pods",
    ),
    "client id instead of token id": (
        lambda c: c["reset_hook"].update(access_service_token_id="0123abcd.access"),  # noqa: S106
        "reset_hook.access_service_token_id: wrong format",
    ),
    "hook without domain": (lambda c: c["pods"][1].pop("testbed_domain"), "every pod needs a testbed_domain"),
    "infra overlaps dhcp": (
        lambda c: firewall(c).update(nile_infra_subnets=["192.168.0.0/16"]),
        "nile_infra_subnets 192.168.0.0/16 overlaps DHCP subnet SEG18",
    ),
    "missing file": (lambda c: c["images"]["windows"].update(iso_path="./no.iso"), "file ./no.iso not found"),
    "missing folder": (lambda c: c["images"]["windows"].update(files_dir="./no"), "folder ./no not found"),
    "one certificate": (
        lambda c: firewall(c)["radius"]["tls_certs"].update(server_key=""),
        "tls_certs.server_key: missing",
    ),
    "placeholder": (
        lambda c: firewall(c).update(nile_infra_subnets=["REPLACE"]),
        "nile_infra_subnets[0]: still a placeholder",
    ),
    "unused section": (lambda c: c["cloudflare"].update(api_token="REPLACE"), "comment out the whole section"),  # noqa: S106
    "pod without group": (
        lambda c: c["cloudflare"]["pod_access_groups"].pop(2),
        "cloudflare.pod_access_groups: has no entry for pod 2",
    ),
    "group without pod": (
        lambda c: c["cloudflare"]["pod_access_groups"].update({9: ["x"]}),
        "lists 9, which is not a pod",
    ),
    "group of two pods": (
        lambda c: c["cloudflare"]["pod_access_groups"].update({2: ["pod2-students", "pod1-students"]}),
        "group pod1-students is listed for more than one pod",
    ),
    "instructors as students": (
        lambda c: c["cloudflare"].update(instructor_group="pod1-students"),
        "cloudflare.instructor_group: also listed under pod_access_groups",
    ),
    "empty group": (
        lambda c: c["cloudflare"].update(instructor_group=" "),
        "cloudflare.instructor_group: wrong format",
    ),
    "no group at all": (lambda c: c["cloudflare"]["pod_access_groups"].update({1: []}), "must have at least 1 entry"),
    "site with a dash": (lambda c: c["cloudflare"].update(site="dev-1"), "cloudflare.site: wrong format"),
    "client named fw": (lambda c: clients(c)[0].update(name="fw"), "the name fw belongs to the firewall page"),
    "long client name": (lambda c: clients(c)[0].update(name="x" * 60), "too long for a host name"),
    "linux": (lambda c: clients(c)[0].update(os="linux"), "Linux clients are not supported yet"),
    "macos": (lambda c: clients(c)[0].update(os="macos"), "macos is not supported in v1"),
    "too much memory": (lambda c: clients(c)[0].update(memory="99GiB"), "not enough memory"),
    "wrong type": (lambda c: c["pods"][0].update(uplink_vlans="101"), "uplink_vlans: must be of type array"),
    "unknown setting": (lambda c: c["lab"].update(typo=1), "lab.typo: unknown setting"),
    "bad subnet": (
        lambda c: firewall(c)["dhcp"]["subnets"][0].update(subnet="192.168.18.7/24"),
        "not a valid IPv4 subnet",
    ),
    "gateway outside": (
        lambda c: firewall(c)["dhcp"]["subnets"][0].update(gateway="192.168.19.1"),
        "gateway and range must be inside",
    ),
    "gateway in range": (
        lambda c: firewall(c)["dhcp"]["subnets"][1].update(range_start="192.168.19.1"),
        "must not contain the gateway",
    ),
    "uplink is not .1 of a /30": (
        lambda c: firewall(c)["uplinks"][0].update(ip="172.16.250.2/30"),
        "must be the first address of a /30",
    ),
    "wrong server": (lambda c: c["incus"].update(endpoint="https://192.0.2.1:8443"), "no port of the server holds"),
}


@pytest.mark.parametrize(("break_it", "message"), BAD.values(), ids=BAD.keys())
def test_bad_config_is_refused(break_it, message, settings, write, server):
    break_it(settings)
    with pytest.raises(LabError) as error:
        check(write(settings))
    assert message in str(error.value)


def test_busy_cpus_are_only_a_warning(settings, write, server):
    server["/1.0/resources"]["cpu"]["total"] = 2
    assert "over 4 to 1" in check(write(settings))[0]


def test_file_readable_by_others_is_refused(settings, write):
    path = write(settings)
    path.chmod(0o640)
    with pytest.raises(LabError, match="chmod 600"):
        config.load(path)


@pytest.mark.parametrize("text", ["", "just text", "a: [1", "\tx: 1"])
def test_broken_files_are_refused(text, write):
    with pytest.raises(LabError):
        config.load(write(text))


def test_setting_written_twice_is_refused(write):
    with pytest.raises(LabError, match="line 2.*usb is written twice"):
        config.load(write("pods:\n  usb: 1\n  usb: 2\n"))


@pytest.mark.parametrize("bad", [12345678, ["hunter2-secret"], {"hunter2": "hunter2-secret"}])
def test_messages_never_show_a_value(bad, settings, write):
    settings["images"]["windows"]["password"] = bad
    settings["reset_hook"]["signing_secret"] = "hunter2-short"  # noqa: S105
    with pytest.raises(LabError) as error:
        config.load(write(settings))
    assert "images.windows.password: must be of type string" in str(error.value)
    assert "signing_secret: must have at least 16" in str(error.value)
    assert "hunter2" not in str(error.value) and "12345678" not in str(error.value)
