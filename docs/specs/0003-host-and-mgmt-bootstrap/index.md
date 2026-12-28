# 0003. IncusOS host and mgmt VM bootstrap

**Date**: 2026-12-28
**Status**: Proposed

## Summary

This prepares the IncusOS server and creates one management VM called mgmt. Every other tool runs from that VM. It also creates the private network used for remote desktop and firewall access.

## Requirements

Covers REQ-01, REQ-11 in `docs/01-requirements.md`.

**User stories**:
- As the lab owner, I want one management VM that builds and runs everything so that nothing depends on a laptop.

**Acceptance criteria**:
- **AC-1**: The host has Secure Boot on, pool `local` online, and keeps its management IP after the trunk change.
- **AC-2**: The bootstrap finishes with exit code 0, and every tool it needs is present.
- **AC-3**: `incus info` on `mgmt` shows the IncusOS server.
- **AC-4**: A DHCP client on `mgmt-net` gets an address, no gateway and no DNS.
- **AC-5**: After a host reboot, the management IP and `mgmt` return without help.

## Decision

**Chosen option**: Option 1: Bootstrap `mgmt` and its network by hand once

Create `mgmt-net` and the `mgmt` VM by a one time bootstrap, outside OpenTofu, because OpenTofu runs inside that VM.

## Rationale

See [rationale.md](rationale.md).

## Feature design

**Data model sketch**: No stored data. Host settings live in IncusOS. On `mgmt`: code and `lab-config.yaml` in `/opt/lab`, secrets in `/etc/labctl/secrets/`, state in `/var/lib/labctl/`.

**API surface**: `bootstrap/host-setup.sh` (steps 1 to 4 and 6 below, `--dry-run` supported) and `bootstrap/push.sh`, which copies this repository and `lab-config.yaml` to `/opt/lab` on `mgmt`. Both run on the machine that has access to the server.

**Value sourcing**:

| Action | Value produced or used | Source |
|---|---|---|
| Trunk change | VLAN list | Every `uplink_vlans` value in `lab-config.yaml` |
| `mgmt-net` | Subnet and `mgmt` IP | `incus.mgmt_network` in `lab-config.yaml` |
| `mgmt` VM | Disk size | `mgmt_vm.disk` |
| Trust | Client certificate | Generated on `mgmt` at first run, kept in root's Incus config directory |
| Tools | distrobuilder version | Commit pinned in `bootstrap/mgmt-cloud-init.yaml` |

**Key invariants**:
- The host's management role is never removed from its only NIC.
- Running the bootstrap again changes nothing.

**Security model**: The `mgmt` certificate has full control of the server. Only root on `mgmt` can read it.

**Critical test scenarios**: every step in [verify.md](verify.md), each tagged with its AC.

### Detailed design

1. **Host:** IncusOS with Secure Boot, TPM 2.0, ZFS pool `local` and a static management IP. Set `volume.zfs.remove_snapshots=true` on the pool.
2. **Trunk NIC:** `roles: [management, cluster, instances]`. Giving the only NIC just `instances` removes host management. `vlan_tags` lists every VLAN in every pod's `uplink_vlans`; the IncusOS bridge drops unlisted VLANs. Apply with `confirmation_timeout` so a mistake rolls back.
3. **`mgmt-net` is created here, not by OpenTofu**, because `mgmt` needs it before OpenTofu can run:
   - `ipv4.address=10.250.0.1/16`, `ipv4.nat=true`, `ipv6.address=none`
   - `ipv4.dhcp.ranges=10.250.255.1-10.250.255.250`, so dynamic leases never collide with pod addresses
   - `raw.dnsmasq` = `dhcp-option=3` and `dhcp-option=6` on separate lines. DHCP clients then receive **no gateway and no DNS**.
4. **`mgmt` VM:** 2 NICs. `eth0` on `incusbr0` for Internet and the Incus API; `eth1` on `mgmt-net` with static `10.250.0.2`. No isolation or ACL on `eth1`.
5. **`mgmt` disk: 60 GiB**, thin-provisioned. Peak use is during a Windows build: OS and tools ~8, Windows ISO ~7, VirtIO ISO ~1, modified WIM files ~15, repacked ISO ~8, plus headroom. After a build it uses about 25 GiB. Golden images live on the IncusOS pool, not here.
6. **Trust:** create a client certificate, trust it on the server, add the remote and run `incus remote switch`. Without the switch, `incus info` looks for a local daemon.
7. **Code on `mgmt`:** `bootstrap/push.sh` copies the repository and `lab-config.yaml` to `/opt/lab` with `incus file push`, sets the config to mode 0600, and never copies `.git`. `labctl`, the watchdog and the reset service always run from there. The ISO files and `files_dir` are pushed the same way when they change.

## Build plan

1. [ ] Set host storage options and the trunk NIC, with `confirmation_timeout`, satisfies **AC-1**
2. [ ] Create `mgmt-net`, satisfies **AC-4**
3. [ ] Launch `mgmt` with the cloud-init file and both NICs, satisfies **AC-2**
4. [ ] Create and trust the client certificate, add the remote, switch to it, satisfies **AC-3**
5. [ ] Set `mgmt` to start with the host, then reboot the host to prove it (ask first), satisfies **AC-5**

## Consequences

**Positive**:
- One command path, independent of any laptop.

**Negative / tradeoffs**:
- `mgmt` is a single point of failure for changes, though running labs do not need it, except for browser access.
- Host network changes can cut access. The timeout rolls them back.
