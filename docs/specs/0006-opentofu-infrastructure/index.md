# 0006. Pod infrastructure with OpenTofu

**Date**: 2026-12-28
**Status**: Accepted

## Summary

This creates each student pod: one firewall VM and its client VMs, in their own project. Network rules on every VM keep pods apart. They also stop students from reaching the server itself.

## Requirements

Covers REQ-02, REQ-03, REQ-05, REQ-11 in `docs/01-requirements.md`.

**User stories**:
- As the lab owner, I want pods created from the config file so that adding a pod is a few lines.
- As a student, I want my pod to be mine alone so that another class cannot affect my work.

**Acceptance criteria**:
- **AC-1**: `mgmt` can reach remote desktop on every client.
- **AC-2**: A client cannot reach a client in another pod.
- **AC-3**: No pod VM can reach the Incus API.
- **AC-4**: A client with a hand added gateway still has no Internet while its dongle is down.
- **AC-5**: A second `apply` shows zero changes, also after the watchdog has moved a dongle.
- **AC-6**: Adding a pod creates only that pod.
- **AC-7**: OPNsense reaches the Nile side of every uplink.
- **AC-8**: Every client has a static management address, always the same one. Remote desktop still answers there 3 hours after a start, and after a reset.

## Decision

**Chosen option**: Option 1: One shared management network with rules per NIC

One Incus project per pod, network rules on each NIC, bridged VLAN NICs for uplinks, and one USB profile per client that only the watchdog edits.

## Rationale

See [rationale.md](rationale.md).

## Feature design

**Data model sketch**: One Incus project per pod, named `<project_prefix><id>`. It holds `opnsense`, one VM per client, and one `usb-<client>` profile per client.

**API surface**: The OpenTofu module in `tofu/`, run only by `./labctl apply`.

**Value sourcing**:

| Action | Value produced or used | Source |
|---|---|---|
| Every VM | Management IP | `10.250.<pod id>.<octet>`. OPNsense is octet 1, clients use `mgmt_host_octet` |
| OPNsense | NIC MAC addresses | Derived: `02:4c:42:<pod id in hex>:00:<NIC index>` |
| Clients | NIC MAC address | Derived: `02:4c:42:<pod id in hex>:01:<mgmt_host_octet in hex>` |
| Windows clients | Own address, inside Windows | Worked out from that MAC at every start (spec 0005) |
| Cloudflare | Desktop address (spec 0010) | The same `10.250.<pod id>.<octet>` |
| OPNsense uplinks | Parent NIC and VLAN | `incus.trunk_nic` and the pod's `uplink_vlans`, in order |
| Every VM | Image | The exact alias from spec 0005 |
| Clients | CPU, memory, disk | `pod_template.clients`, disk from `images.<os>.root_disk` |

**Key invariants**:
- A client VM has exactly one VirtIO NIC. `Set-LabNetwork.ps1` depends on this.
- Only the watchdog edits a `usb-<client>` profile.
- A client's address follows from `lab-config.yaml` alone. No client depends on DHCP on `mgmt-net`.

**Security model**: Rules are enforced outside the VMs, so a student with full rights on Windows or OPNsense cannot remove them.

**Critical test scenarios**: every step in [verify.md](verify.md), each tagged with its AC.

### Detailed design

1. Read the config with `yamldecode`. Key every resource by pod ID with `for_each`, never `count`.
2. **Projects:** `features.images=false`, `features.networks=false`, `features.profiles=true`. With `features.networks=true` a pod cannot see `mgmt-net`, and Incus does not allow bridges in non-default projects. A new project's default profile is empty, so define root disks explicitly.
3. **ACLs go on each NIC.** An ACL on the bridge network does not filter VM-to-VM traffic.

   | ACL | Ingress | Egress |
   | :--- | :--- | :--- |
   | `lab-client` | TCP 3389 (Windows) or 22 (Linux) from `10.250.0.2` | none |
   | `lab-fw` | TCP 443 from `10.250.0.2`, TCP 8443 from `10.250.0.1` (the Incus agent, which uses the network on FreeBSD) | drop `10/8`, `172.16/12`, `192.168/16`; allow the rest |

   Every pod management NIC also sets `security.port_isolation`, `security.mac_filtering` and `security.ipv4_filtering` to `true`, plus a fixed `ipv4.address`. For clients that setting is now a guard: the server drops traffic from any other address. The client sets the address itself.
4. **OPNsense VM:** `eth0` on `mgmt-net` (`10.250.<pod>.1`), then `eth1..ethN` as `nictype=bridged, parent=<trunk_nic>, vlan=<uplink_vlan>`. Set `hwaddr` explicitly so `vtnet` order never changes. Do not use MACVLAN: IncusOS turns the NIC into a VLAN-filtering bridge and MACVLAN on top is not expected to receive tagged frames.
5. **Client VMs:** one NIC only, on `mgmt-net` (`10.250.<pod>.<octet>`). The lab connection is always a USB dongle. Set `hwaddr` explicitly, because Windows reads its address from it. `boot.autostart=false`; the watchdog starts them after binding the right dongle.
6. **USB profile:** create one profile per client, `usb-<client>`, with `lifecycle { ignore_changes = [device] }`. **Only the watchdog edits it.** A device on the instance would be removed by the next `tofu apply` and reverted by every reset.
7. Every VM also gets `agent:config`, firewalls included, a `tpm` device (Windows) and `security.secureboot=false` (OPNsense).
8. Until the watchdog exists (spec 0008), `apply` starts the clients itself.
9. **Static management addresses.** Windows sets its own (spec 0005). Linux clients are not designed yet: `labctl` refuses `os: linux` with a clear message.
10. **Moving existing pods over, once.** `apply` never replaces a running VM's image, so an old client would stay on DHCP. Rebuild with `apply --full-rebuild --confirm`. Until then `labctl` refuses to save `golden` for an old client (spec 0009).


## Build plan

1. [x] Projects, root disks and network rules, for pod 1 only, satisfies **AC-1**, **AC-2**, **AC-3**, **AC-4**
2. [x] OPNsense VM with management and uplink NICs, satisfies **AC-7**
3. [x] Client VMs and USB profiles, satisfies **AC-1**, **AC-5**
4. [x] All pods, keyed by pod ID, satisfies **AC-6**
5. [x] Prove the cure first: set one test client static by hand, remote desktop must still answer after more than 1 hour, satisfies **AC-8**
6. [x] Fixed MAC for every client, and refuse Linux clients, satisfies **AC-8**
7. [x] Rebuild the existing pods once, satisfies **AC-8**

## Consequences

**Positive**:
- Isolation does not depend on anything a student controls.
- Cloudflare always finds a desktop at the same address.

**Negative / tradeoffs**:
- A student is an administrator on Windows and can break the address. That also ends their own remote desktop. A restart or reset by an admin repairs it.
- Each uplink VLAN must also be listed on the host's trunk adapter (spec 0003).
