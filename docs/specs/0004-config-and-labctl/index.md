# 0004. Config file and the labctl command

**Date**: 2026-12-28
**Status**: In Progress

## Summary

One file describes the whole lab, and one command called labctl applies it. The command checks the file for mistakes before it touches the server. It asks before it deletes or replaces anything.

## Requirements

Covers REQ-09 in `docs/01-requirements.md`.

**User stories**:
- As the lab owner, I want one file and one command so that I never edit the server by hand.
- As the lab owner, I want mistakes caught before anything changes so that a typo cannot break a running lab.

**Acceptance criteria**:
- **AC-1**: The example config passes `validate` once its placeholders are filled.
- **AC-2**: Every validation rule rejects a bad config with a clear message, a non zero exit code and no API writes.
- **AC-3**: `apply --dry-run` works on an empty server and on a deployed one, and changes nothing.
- **AC-4**: Two `apply` runs at once do not overlap. Resets of different pods can run together, and never alongside an `apply`.
- **AC-5**: A plan that deletes or replaces a VM stops, lists the VMs and needs `--confirm`.

## Decision

**Chosen option**: Option 1: Python CLI around OpenTofu

Python with JSON Schema plus cross field checks, one root level `./labctl`, and two levels of file locks.

## Rationale

See [rationale.md](rationale.md).

## Feature design

**Data model sketch**: `lab-config.yaml` (shape: `lab-config.yaml.example`). OpenTofu state in `/var/lib/labctl/tofu/`. Locks in `/run/labctl/`: `global.lock` and `<pod>.lock`.

**API surface**: The `./labctl` commands listed under Detailed design.

**Value sourcing**:

| Action | Value produced or used | Source |
|---|---|---|
| `validate` | Host memory and CPU | `GET /1.0/resources` on the server |
| `apply` | Number of pods | Count of entries under `pods` |
| `apply` | OpenTofu state | `/var/lib/labctl/tofu/` on `mgmt` |
| `status` | Pod, USB and image state | Live Incus and OPNsense API, never a cached file |
| All commands | Secrets created by `labctl` | `/etc/labctl/secrets/`, mode 0600, root only |

**Key invariants**:
- No API write happens before validation passes.
- `apply` holds the global lock exclusively. `reset` holds it shared, plus an exclusive lock for its pod. The watchdog skips any pod whose lock is held.

**Security model**: `lab-config.yaml` holds secrets and is ignored by git. `labctl` refuses to run if it is readable by other users, and never prints a secret.

**Critical test scenarios**: every step in [verify.md](verify.md), each tagged with its AC.

### Detailed design

1. **Validation before any write.** JSON Schema checks types. Python checks these cross-field rules:
   - Pod IDs unique, `1..254`. `len(uplink_vlans) == len(uplinks)`, and the count is 1, 2 or 4.
   - VLANs and MACs unique across all pods. `mgmt_host_octet` unique **within the template**, `2..254` (1 is OPNsense).
   - Every client has exactly one `usb_macs` entry in every pod, and there are no extra entries.
   - `mgmt-net` does not overlap uplinks, DHCP subnets or service IPs. Service IPs are outside the uplink subnets.
   - `trunk_mac` is set, is not in any `usb_macs`, and is not the MAC of the NIC that holds the management IP.
   - RADIUS users need `netseg` **or** `expect: no_segment`. This catches typos but allows deliberate failure users.
   - `testbed_domain` is unique. `nile_infra_subnets` does not overlap a DHCP subnet.
   - Referenced files exist. No `REPLACE` or `CHANGE_ME` values remain. `os: macos` is rejected as "not supported in v1".
   - Capacity: the sum of VM memory fits in host RAM with 10% spare. CPU overcommit above 4:1 is a warning.
2. **Commands:**
   - `apply -c FILE [--dry-run] [--pod podN] [--rebuild-images] [--full-rebuild --confirm]`
   - `reset --pod podN | --all [--by TIME]` (`--by`: do not start with under 6 minutes left)
   - `status`, `validate`, `usb list`
3. **Two locks** (`flock`). `apply` takes `/run/labctl/global.lock` exclusively. `reset` takes it shared, plus `/run/labctl/<pod>.lock` exclusively. Both wait, and say so. The watchdog takes the same locks as `reset` for one pod at a time and skips the pod if it cannot get them.
4. **Deletions need `--confirm`.** If the plan destroys or replaces any VM, print the list and stop.
5. **`--dry-run`** makes no writes. For VMs that do not exist yet it prints the rendered configuration as "will be created".

## Build plan

1. [x] Schema, cross field checks and one bad config test per rule, satisfies **AC-1**, **AC-2**
2. [x] `apply`, `reset`, `status`, `validate` and `usb list` as a skeleton with `--dry-run`, satisfies **AC-3**
3. [x] The two lock levels, satisfies **AC-4**
4. [x] Plan inspection and `--confirm`, satisfies **AC-5**

## Consequences

**Positive**:
- One entry point for people, the watchdog and the reset service.

**Negative / tradeoffs**:
- Two lock levels are more to reason about than one.
