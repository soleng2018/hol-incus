# 0002. Validation gate on the real server

**Date**: 2026-12-28
**Status**: In Progress

## Summary

Before any lab feature is built, a set of small scripts checks the ideas this lab depends on against your real IncusOS server. If a check fails, we change the design first. The scripts already exist, so this feature is run, not built.

## Requirements

Covers all in `docs/01-requirements.md`.

**User stories**:
- As the lab owner, I want risky assumptions tested on my own server so that we do not build on something that cannot work.

**Acceptance criteria**:
- **AC-1**: `V00` reports IncusOS and every required feature, read only.
- **AC-2**: `V10` proves pods are isolated from each other, and that a management NIC gets no gateway and no DNS.
- **AC-3**: `V40` proves a dongle binding stored on a profile survives a snapshot restore.
- **AC-4**: `V30` proves a tagged uplink VLAN passes between an instance and the physical switch.
- **AC-5**: `V20` reads the right MAC for every dongle model from inside a guest, without a reboot.
- **AC-6**: `V50` proves wired 802.1X works through a USB Ethernet dongle cabled to a Nile port.
- **AC-7**: `V60` proves packet loss, relayed DHCP and ECMP on a real OPNsense VM.
- **AC-8**: The user receives a plain summary of what passed, what failed, what was not run, and what it means.

## Decision

**Chosen option**: Option 1: Test on the real server first

Run the scripts in `validation/` as they are, in the order below, and treat a failure as a design input.

## Rationale

See [rationale.md](rationale.md).

## Feature design

**Data model sketch**: None. Results are appended to `validation/RESULTS.md`, which git ignores.

**API surface**: The scripts in `validation/`. Usage is in `docs/05-validation.md`.

**Value sourcing**:

| Action | Value produced or used | Source |
|---|---|---|
| Any script | Incus remote to test | `LAB_REMOTE`, given by the user |
| `V20`, `V50` | Which dongle to attach | Bus and device number from the `V20` listing, confirmed by the user |
| `V30` | VLAN, test IP and switch IP | Given by the user |
| Every script | Pass or fail record | Written by the script to `validation/RESULTS.md` |

**Key invariants**:
- Scripts create only `labval-*` resources and the `labval` project, and remove them on exit.
- A script is never edited to make it pass.

**Security model**: Needs an unrestricted client certificate on the server. `V50` takes the test password from an environment variable, never from a file or argument.

**Critical test scenarios**: every step in [verify.md](verify.md), each tagged with its AC.

### Detailed design

### Rules
1. You run these tests, not the user. Ask for the Incus remote name and confirm which dongles, VLANs and switch ports are free to use. Never guess.
2. Run `V00` first. It must report IncusOS. Then `V10`, `V40` and the `V20` listing, which need no hardware access.
3. Run the scripts as they are. They create only `labval-*` resources and a `labval` project, and remove them on exit.
4. `V20`, `V30` and `V50` touch hardware. Show the exact command and get a yes first.
5. A FAIL blocks the features listed for that test. Report it with the output and the fallback from the table. Do not work around it silently, and do not edit a test to make it pass.
6. Before `V30`, the trunk adapter must be set up with the VLAN in its `vlan_tags` (spec 0003, step 2). That changes host networking, so show the change, get a yes, and use `confirmation_timeout: 5m`.
7. The scripts write `validation/RESULTS.md`. Summarise it for the user when you finish.

### What each result unlocks
| Needed before | Checks |
| :--- | :--- |
| Spec 0006 starts | `V00`, `V10`, `V30`, `V40` |
| Spec 0008 starts | `V20` for every dongle model |
| Wired clients are called supported | `V50` |
| Spec 0007 is done | `V60` |

## Build plan

1. [x] Confirm access and run `V00`, satisfies **AC-1**
2. [x] Run `V10` and `V40`, then the `V20` listing. No hardware is touched, satisfies **AC-2**, **AC-3**
3. [x] Ask, then add the test VLAN to the trunk and run `V30`, satisfies **AC-4**
4. [ ] Ask, then run `V20` for each dongle model and `V50` for one Ethernet dongle, satisfies **AC-5**, **AC-6**
5. [x] Run `V60` once the OPNsense golden image exists (spec 0005), satisfies **AC-7**
6. [ ] Summarise the results, satisfies **AC-8**

## Consequences

**Positive**:
- Design faults surface before code exists.

**Negative / tradeoffs**:
- `V20`, `V30` and `V50` need hardware and a person nearby.
- `V60` waits for spec 0005, so this feature stays open until then.

## Follow-up

- [ ] Tell the user which later specs a failure blocks (see the table below).
