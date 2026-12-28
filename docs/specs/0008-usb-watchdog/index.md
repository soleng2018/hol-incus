# 0008. USB dongle watchdog

**Date**: 2026-12-28
**Status**: Proposed

## Summary

Each client VM owns one Wi-Fi or Ethernet dongle. The dongles look identical, and their address changes when they are replugged. This background service finds each dongle by its hardware address and gives it back to the right VM.

## Requirements

Covers REQ-07, REQ-10 in `docs/01-requirements.md`.

**User stories**:
- As the lab owner, I want a replugged dongle to fix itself so that nobody has to visit the rack.

**Acceptance criteria**:
- **AC-1**: After a hub is replugged, every client recovers within 90 s without a reboot, and other pods are untouched.
- **AC-2**: Two dongles swapped between ports return to their own clients.
- **AC-3**: After a host reboot, every client starts with its own dongle.
- **AC-4**: A missing dongle is logged once, shown as `missing`, and does not affect anything else.
- **AC-5**: A replug during a reset does not break the reset, and is repaired afterwards.
- **AC-6**: A replugged wired client signs in again without help.

## Decision

**Chosen option**: Option 1: Read the MAC inside the VM

A 15 second timer that reads each dongle's MAC from inside the VM and edits only that client's USB profile.

## Rationale

See [rationale.md](rationale.md).

## Feature design

**Data model sketch**: `/var/lib/labctl/usb.json`: per client, the expected MAC, state (`healthy`, `rebinding`, `missing`), bad reading count and last change.

**API surface**: `usb-watchdog.timer` on `mgmt`, and `./labctl usb list`.

**Value sourcing**:

| Action | Value produced or used | Source |
|---|---|---|
| Identify | MAC in use | `GET /1.0/instances/<vm>/state`, `network.*.hwaddr` |
| Identify | Expected MAC | `pods[].usb_macs` |
| Bind | Bus and device number | `GET /1.0/resources`, read in the same tick |
| Bind | Which devices are lab dongles, and free | `usb_ids` in `lab-config.yaml` (from the `V20` listing), and in no `usb-<client>` profile |
| Report | `missing` state | `/var/lib/labctl/usb.json`, read by `labctl status` |

**Key invariants**:
- A bus and device number is an address, never an identity.
- USB devices that are not lab dongles are never touched.

**Security model**: Runs as a root service on `mgmt`, with the same certificate as `labctl`.

**Critical test scenarios**: every step in [verify.md](verify.md), each tagged with its AC.

### Detailed design

1. `usb-watchdog.timer` on `mgmt`: every 15 s, `AccuracySec=1s`. The systemd default accuracy is one minute. Skip a pod whose lock is held (spec 0004).
2. **Identity is the MAC read inside the guest**, from `GET /1.0/instances/<vm>/state?project=<pod>` (`network.*.hwaddr`). A bus/device number is only an address: Linux reuses the numbers, so "still present" does not mean "still the same dongle".
3. **Each tick, per client:**
   - Guest MAC matches `usb_macs`: healthy.
   - Guest shows another client's MAC: two dongles are swapped. Correct both profiles.
   - Guest shows no dongle MAC: find the right one. Use the MAC in host `resources` if the host shows it. Otherwise attach unassigned dongles of the same vendor and product one at a time, read the MAC and keep the match.
   - Not found: log once, mark `missing` in `labctl status`, retry later. Never crash.
4. Act only after two consecutive bad readings, so a hub that is still enumerating is left alone.
5. **Only edit the client's `usb-<client>` profile** (`busnum`, `devnum`, `required=false`). Never edit the instance.
6. **Do not reboot.** Incus hot-plugs USB into running VMs. Reboot only if the guest agent has not reported the dongle 60 s after a correct attach, once per incident.
7. **Host reboot:** clients do not autostart. The watchdog clears every USB profile, starts the clients, binds dongles by the steps above and only then reports healthy.
8. Use one lab cable per wired client, from the USB Ethernet dongle **straight into a Nile switch port** (see `docs/02-architecture.md`).

## Build plan

1. [ ] Read MACs and compare, report only, satisfies **AC-4**
2. [ ] Bind through the profile, after two bad readings, satisfies **AC-1**, **AC-2**, **AC-6**
3. [ ] Host reboot handling, satisfies **AC-3**
4. [ ] Pod locks, satisfies **AC-5**

## Consequences

**Positive**:
- Hardware trouble mostly repairs itself.

**Negative / tradeoffs**:
- Identifying a dongle the host cannot see means trying it in a VM, which takes a few seconds each.
- Random Wi-Fi addresses must stay off in Windows.
