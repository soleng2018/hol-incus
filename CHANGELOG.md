# Changes from v2

## Decisions from the review
| Topic | v3 |
| :--- | :--- |
| Wired 802.1X | USB Ethernet dongle per wired client, cabled straight to Nile. `wired_vlans` is gone; `usb_macs` covers every client |
| Client routing | Management NIC carries RDP only, enforced in DHCP, Windows and the hypervisor |
| Delay and loss | Both in the OPNsense UI through a small patch. Pipe and rules ship ready-made |
| "VIPs" | Replaced by two loopback addresses, `service_ip`. Same IPs as v2 |
| Uplinks | 1, 2 or 4, to one or two switches |
| `bob` | Kept without a segment on purpose; marked `expect: no_segment` |
| Nile dictionary | FreeRADIUS already has it. Use `Nile-Netseg` |
| `mgmt` disk | 60 GiB |
| DHCP | One-address `192.168.18.0/24` scope is deliberate; `192.168.19.0/24` is normal. Leases are cleared before every `golden` |
| OSPF | Set on the firewall only. Nile adopts the timers |
| Server | IncusOS confirmed. Access and test steps rewritten for it, run by Claude Code |
| Reset | The reservations app triggers it when a lab ends (spec 0011) |
| Nile traffic | Switch and AP traffic is exempt from student rules and packet loss |
| macOS | Out of scope for v1. No build procedure existed |

## Fixes for review findings (numbers refer to the v2 review)
| Finding | Where |
| :--- | :--- |
| 1, 3 | `bootstrap/`, spec 0003 |
| 2, 14 | spec 0003, spec 0006, V30 |
| 4, 5, 38 | spec 0004, example config |
| 6, 7, 8, 9, 37 | spec 0005 |
| 10, 21 | `docs/01` |
| 11, 12, 13 | spec 0006, V10 |
| 15, 16 | `docs/02`, spec 0005, V50 |
| 17-20, 22 | spec 0007, V60 |
| 23 | Not a fault: intended (REQ-14) |
| 24-27 | spec 0010, spec 0007 |
| 28-32 | spec 0008, spec 0004 |
| 33-36 | spec 0009 |

## What has been tested, and what has not
| Item | Status |
| :--- | :--- |
| Packet-loss patch | Applies to OPNsense 26.7 source and renders correct commands. **Not run on a live firewall** (V60.4) |
| Nile attribute | Tested on FreeRADIUS 3.2.5: the built-in and supplied dictionaries send identical bytes |
| DHCP without gateway or DNS | Tested with Incus 6.0 and a real DHCP client |
| USB binding survives reset (V40) | Passed on Incus 6.0 |
| V00, V20 listing | Run on Incus 6.0 |
| V10, V20 attach, V30, V50 | Linted only. Need your server |
| PowerShell scripts | Syntax checked only. Need Windows |

## Format change: specs now follow the JS Mastery skills
| Before | Now |
| :--- | :--- |
| `specs/F00` to `F09` | `docs/specs/0002` to `0011` (old number plus two). `0001` is new: stack and empty project |
| `tests/e2e/T00` to `T09` | `verify.md` in the same folder as the spec |
| `AGENT_INSTRUCTIONS.md` | `AGENTS.md` |
| No plan file | `docs/scope/scope.md` |

The new format asks where every value comes from. That exposed gaps, now filled:

| Gap | Now |
| :--- | :--- |
| How the code reaches `mgmt` | `bootstrap/push.sh` copies it to `/opt/lab` (0003) |
| Where generated secrets and state live | `/etc/labctl/secrets/`, `/var/lib/labctl/` (0003, 0004) |
| One global lock made resets of two pods run one after the other | A shared lock plus one lock per pod (0004) |
| Which USB devices the watchdog may touch | New setting `usb_ids` (0008) |
| MAC addresses of the firewall NICs | Derived from the pod ID (0006) |

## After the first build session
| Topic | Now |
| :--- | :--- |
| Ubuntu | 26.04 with Python 3.14, for `mgmt` and the Linux image (was 24.04 and 3.12) |
| Cloudflare packages | From the `any` suite, because Cloudflare has none for 26.04 |
| Development tools | `uv` instead of `venv` and `pip` |
| Trunk | Its own port, built in or USB, named `trunk` and found by the new setting `trunk_mac`. Management keeps a separate port (0003, 0004) |
| `mgmt` tools | OpenTofu is pinned. `distrobuilder` is built with the flags from its own Makefile, and needs `gcc` (0003) |
| Watchdog | Never attaches the trunk adapter, even when it is the same model as a client dongle (0008) |

## After your answers on the reset
| Topic | Now |
| :--- | :--- |
| Access to the reset service | Cloudflare service token, no Authentik sign in, plus the signature (0010, 0011) |
| Failed resets | The reservations app reads the state and emails you. `alert_webhook` is gone |
| Unknown domain | `404`, because the app now calls only for testbeds that are switched on |
| Nile's own subnets | Typed into `lab-config.yaml`, never asked for in chat |
