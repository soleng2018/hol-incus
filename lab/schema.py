"""Shape of lab-config.yaml, as JSON Schema. Rules between settings live in config.py."""

from ipaddress import ip_interface, ip_network
from typing import Any

from jsonschema import Draft202012Validator, FormatChecker

FORMATS = FormatChecker(["ipv4"])


@FORMATS.checks("subnet", raises=ValueError)
def _subnet(value: object) -> bool:
    return not isinstance(value, str) or ("/" in value and ip_network(value).version == 4)


@FORMATS.checks("address with prefix", raises=ValueError)
def _interface(value: object) -> bool:
    return not isinstance(value, str) or ("/" in value and ip_interface(value).version == 4)


def _object(optional: dict[str, Any] | None = None, **required: Any) -> dict[str, Any]:
    return {
        "type": "object",
        "properties": {**required, **(optional or {})},
        "required": list(required),
        "additionalProperties": False,
    }


def _list(items: dict[str, Any], minimum: int = 1) -> dict[str, Any]:
    return {"type": "array", "items": items, "minItems": minimum}


def _integer(low: int, high: int) -> dict[str, Any]:
    return {"type": "integer", "minimum": low, "maximum": high}


TEXT = {"type": "string", "minLength": 1}
GROUP = {"type": "string", "pattern": r"^\S(.*\S)?$"}  # Compared letter by letter, so no spaces around it
NAME = {"type": "string", "pattern": r"^[a-z]([a-z0-9-]{0,61}[a-z0-9])?$"}
IP = {"type": "string", "format": "ipv4"}
SUBNET = {"type": "string", "format": "subnet"}
MAC = {"type": "string", "pattern": r"^([0-9A-Fa-f]{2}:){5}[0-9A-Fa-f]{2}$"}
SIZE = {"type": "string", "pattern": r"^[1-9][0-9]*(MiB|GiB)$"}
CPU = _integer(1, 256)
MAYBE_PATH = {"type": ["string", "null"]}

SCHEMA = _object(
    # Leave a section out until its feature is wanted: remote access (spec 0010), the reset hook (spec 0011)
    # and the automatic tests (spec 0012).
    optional={
        "cloudflare": _object(
            api_token=TEXT,
            base_domain={"type": "string", "pattern": r"^([a-z0-9]([a-z0-9-]*[a-z0-9])?\.)+[a-z]{2,}$"},
            site={"type": "string", "pattern": r"^[a-z0-9]{1,20}$"},
            pod_access_groups={"type": "object", "additionalProperties": _list(GROUP)},
            instructor_group=GROUP,
            optional={"enabled": {"type": "boolean"}, "login_provider": TEXT},
        ),
        "reset_hook": _object(
            hostname={"type": "string", "pattern": r"^[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?(\.[a-z0-9-]+)+$"},
            signing_secret={"type": "string", "minLength": 16},
            # The ID itself, not the Client ID, which ends in ".access".
            access_service_token_id={"type": "string", "pattern": r"^[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}$"},
        ),
        "self_test": _object(after_fresh_install={"type": "boolean"}),
    },
    incus=_object(
        endpoint={"type": "string", "pattern": r"^https://[^/]+$"},
        trunk_nic=TEXT,
        trunk_mac=MAC,
        storage_pool=TEXT,
        mgmt_network=_object(name=TEXT, subnet=SUBNET, mgmt_vm_ip=IP),
    ),
    mgmt_vm=_object(cpu=CPU, memory=SIZE, disk=SIZE),
    images=_object(
        windows=_object(
            name=NAME,
            iso_path=TEXT,
            edition=TEXT,
            virtio_iso_path=TEXT,
            files_dir=TEXT,
            root_disk=SIZE,
            username=TEXT,
            password=TEXT,
            autologon={"type": "boolean"},
        ),
        opnsense=_object(
            name=NAME,
            freebsd_image=TEXT,
            release=TEXT,
            root_disk=SIZE,
            admin_password=TEXT,
            student_username=TEXT,
            student_password=TEXT,
        ),
        linux=_object(name=NAME, source_image=TEXT, optional={"root_disk": SIZE}),
    ),
    lab=_object(project_prefix=NAME),
    pod_template=_object(
        opnsense=_object(
            cpu=CPU,
            memory=SIZE,
            ospf=_object(
                router_id=IP,
                area=IP,
                network_type={"enum": ["broadcast", "point-to-point"]},
                hello_interval=_integer(1, 65535),
                dead_interval=_integer(1, 65535),
            ),
            uplinks=_list(_object(name=NAME, ip={"type": "string", "format": "address with prefix"}, peer=TEXT)),
            dhcp=_object(
                service_ip=IP,
                dns=_list(IP),
                domain=TEXT,
                subnets=_list(
                    _object(
                        name={"type": "string", "pattern": r"^[A-Za-z][A-Za-z0-9_]{0,26}$"},
                        subnet=SUBNET,
                        gateway=IP,
                        range_start=IP,
                        range_end=IP,
                    )
                ),
            ),
            nile_infra_subnets=_list(SUBNET),
            radius=_object(
                service_ip=IP,
                shared_secret=TEXT,
                client_cidrs=_list(SUBNET),
                users=_list(
                    _object(
                        username=TEXT,
                        password=TEXT,
                        optional={
                            "netseg": TEXT,
                            "expect": {"enum": ["no_segment"]},
                            "client_cert": {"type": "boolean"},
                        },
                    )
                ),
                optional={
                    "tls_certs": {
                        "type": ["object", "null"],
                        "properties": {"ca_cert": MAYBE_PATH, "server_cert": MAYBE_PATH, "server_key": MAYBE_PATH},
                        "additionalProperties": False,
                    }
                },
            ),
            impairment=_object(pipe_name=TEXT, bandwidth_gbit={"type": "number", "exclusiveMinimum": 0}),
        ),
        clients=_list(
            _object(
                name=NAME,
                os={"enum": ["windows", "linux"]},
                connection={"enum": ["wireless", "wired"]},
                cpu=CPU,
                memory=SIZE,
                mgmt_host_octet=_integer(2, 254),
            )
        ),
    ),
    usb_ids=_list({"type": "string", "pattern": r"^[0-9a-f]{4}:[0-9a-f]{4}$"}),
    pods=_list(
        _object(
            id=_integer(1, 254),
            uplink_vlans=_list(_integer(1, 4094)),
            usb_macs={"type": "object", "additionalProperties": MAC},
            optional={"testbed_domain": TEXT, "wifi_ssid": {"type": "string", "minLength": 1, "maxLength": 32}},
        )
    ),
)

VALIDATOR = Draft202012Validator(SCHEMA, format_checker=FORMATS)
