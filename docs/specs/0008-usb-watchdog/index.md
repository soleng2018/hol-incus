# 0008. USB dongle watchdog

**Date**: 2026-12-28
**Status**: In Progress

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
- **AC-7**: The trunk adapter is never attached to a VM, also when it is the same model as a client dongle, and also while it is unplugged and replugged.

## Decision

**Chosen option**: Option 1: Read the MAC inside the VM

A 15 second timer that reads each dongle's MAC from inside the VM and edits only that client's USB profile.

## Rationale

See [rationale.md](rationale.md).

## Feature design

**Data model sketch**: `/var/lib/labctl/usb.json`: per client, the expected MAC, state (`healthy`, `rebinding`, `missing`), bad reading count and last change.

**API surface**: `usb-watchdog.timer` on `mgmt`, which runs `./labctl usb check`, and `./labctl usb list`. `./labctl usb check --dry-run` only reports. `bootstrap/push.sh` installs the timer and `bootstrap/push.sh --watchdog` switches it on.

**Value sourcing**:

| Action | Value produced or used | Source |
|---|---|---|
| Identify | MAC in use | `GET /1.0/instances/<vm>/state`, `network.*.hwaddr` |
| Identify | Expected MAC | `pods[].usb_macs` |
| Bind | Bus and device number | `GET /1.0/resources`, read in the same tick |
| Bind | Which devices are lab dongles, and free | `usb_ids` in `lab-config.yaml` (from the `V20` listing), in no `usb-<client>` profile, and not the trunk |
| Protect | Trunk adapter | `incus.trunk_mac`, matched to its bus and device number through `network.cards` in `GET /1.0/resources` |
| Report | `missing` state | `/var/lib/labctl/usb.json`, read by `labctl status` |

**Key invariants**:
- A bus and device number is an address, never an identity.
- USB devices that are not lab dongles are never touched.
- The trunk adapter is never attached to a VM. It carries the uplinks of every pod.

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
   - **Never the trunk.** `usb_ids` cannot tell it apart, because it may be the same model as a client dongle. A device whose MAC the host shows is attached only if that MAC is the one wanted. A device without a visible MAC is tried only while the host shows `trunk_mac` on a different device in the same reading. If the trunk is not visible, attach nothing at all, log once, and wait. If a VM ever holds the trunk, take it away at once, without waiting for a second reading.
4. Act only after two consecutive bad readings, so a hub that is still enumerating is left alone. Then also clear a number that no longer belongs to the client's dongle: another device, even the trunk, could get it next. The same unknown dongle is tried again only after 5 minutes. Windows can still report a detached dongle for about 30 seconds, so while trying dongles, addresses left over from the last try are ignored and the next one gets its full time after they are gone.
5. **Only edit the client's `usb-<client>` profile** (`busnum`, `devnum`, `required=false`). Never edit the instance.
6. **Do not reboot.** Incus hot-plugs USB into running VMs. Reboot only if the guest agent has not reported the dongle 60 s after a correct attach, once per incident.
7. **Host reboot:** clients do not autostart. The watchdog clears every USB profile, starts the clients, binds dongles by the steps above and only then reports healthy.
8. Use one lab cable per wired client, from the USB Ethernet dongle **straight into a Nile switch port** (see `docs/02-architecture.md`).

## Build plan

1. [ ] Read MACs and compare, report only, satisfies **AC-4**
2. [ ] Bind through the profile, after two bad readings, never the trunk, satisfies **AC-1**, **AC-2**, **AC-6**, **AC-7**
3. [ ] Host reboot handling, satisfies **AC-3**
4. [ ] Pod locks, satisfies **AC-5**

## Consequences

**Positive**:
- Hardware trouble mostly repairs itself.

**Negative / tradeoffs**:
- Identifying a dongle the host cannot see means trying it in a VM, which takes a few seconds each.
- Random Wi-Fi addresses must stay off in Windows.
