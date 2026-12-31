# 0009. Golden state and pod reset

**Date**: 2026-12-28
**Status**: In Progress

## Summary

Each pod has a saved clean state, taken before any student uses it. A reset returns the pod to that state in minutes. When the lab owner changes the configuration, the saved state is updated safely.

## Requirements

Covers REQ-09 in `docs/01-requirements.md`.

**User stories**:
- As a student, I want a clean pod so that nobody else's changes confuse me.
- As the lab owner, I want config changes to survive resets so that I do not apply them twice.

**Acceptance criteria**:
- **AC-1**: `reset --pod pod1` removes student files, firewall rules and impairment. Restore and restart take under 60 s, and time to ready is reported.
- **AC-2**: A client whose dongle moved ports still has working Wi-Fi after a reset.
- **AC-3**: Other pods lose no packets during a reset.
- **AC-4**: If `labctl` stops half way through a refresh, a valid `golden` still exists and the next run recovers.
- **AC-5**: A refresh never saves anything a student left behind.
- **AC-6**: After a reset, the one address DHCP scope is free.
- **AC-7**: When all pods of the server are reset at the same moment, each one is ready within 6 minutes.

## Decision

**Chosen option**: Option 1: Snapshot restore

One stopped state snapshot per VM named `golden`, refreshed only by `labctl` and only from a clean restore.

## Rationale

See [rationale.md](rationale.md).

## Feature design

**Data model sketch**: One snapshot named `golden` per VM. `golden-new` exists only during a refresh.

**API surface**: `./labctl reset --pod podN | --all [--by TIME]`.

**Value sourcing**:

| Action | Value produced or used | Source |
|---|---|---|
| First snapshot | Ready to snapshot | `ready.txt`, `Test-LabNetwork.ps1`, RDP, and the live OPNsense comparison |
| First snapshot | Client's address | Asked inside Windows by `labctl` itself: DHCP off, and exactly the address from `lab-config.yaml` |
| Reset | Which VMs | All instances in the pod's project |
| Reset | Latest safe start | `--by`, from the reset hook (spec 0011). None for a manual reset |
| Reset | Ready | OSPF `Full`, RDP answers, every dongle on its own client |

**Key invariants**:
- `golden` is never taken from a pod a student has used.
- At every moment a valid `golden` or `golden-new` exists.

**Security model**: A reset discards student work without asking again. Only `mgmt` can run it.

**Critical test scenarios**: every step in [verify.md](verify.md), each tagged with its AC.

### Detailed design

### When things happen
| Step | When | Who |
| :--- | :--- | :--- |
| `golden` is taken | Once, when a pod is deployed or its configuration changes. **No student has used the pod yet** | `labctl` |
| Student works | During the lab | Student |
| Pod returns to `golden` | When the lab ends in the reservations app (spec 0011), or by hand | `reset-hook` or an admin |

The client VMs are part of `golden`: installed, configured and never used. Their static management address is part of it too (spec 0005).

1. **First `golden`:** take it only when `ready.txt` exists, `Test-LabNetwork.ps1` passes, RDP listens and OPNsense matches its config. Delete all Kea leases, then stop the VM cleanly. The checks before a snapshot connect clients, and a lease left from them would use up the single `SEG18` address after every reset.
   `labctl` also checks the client's static address itself, because DHCP would hand out the same one and hide a failure. If the checks still fail, it restarts the VM once and tries again. Then it stops without saving.
2. **Refresh is automatic** after any change to a VM, and only for that VM: restore `golden`, apply the change, verify, delete Kea leases, stop, snapshot. Never snapshot a pod as a student left it. There is no manual `--refresh-golden` flag.
3. **Replace safely:** create `golden-new`, verify it, delete `golden`, rename. If a run finds `golden-new` left over, finish or discard it before doing anything else.
4. **Reset:** take the pod's lock (spec 0004), force-stop all VMs in the pod in parallel (`stop --force`; a clean Windows shutdown can take minutes and the state is being discarded), restore, start OPNsense, then the clients.
   If an `apply` was not finished for this pod, the reset still cleans it, and says that `apply` must be run again. Until then the pod may have an old address.
5. **Ready means usable**, not `RUNNING`: OSPF `Full` on every uplink, RDP answers from `mgmt`, and each client has its own dongle.
6. **No VM starts while another one stops or is restored,** in any pod (`locks.disks`). After a stop, Incus 7.8 waits until the path of the disk, for example `/dev/zd16`, is gone. A VM that starts at that moment can get the same number, and Incus then waits 5 minutes for the wrong disk and reports `Failed to deactivate zvol`. Without this lock, resetting 2 pods together stalled in round 29. With it, 100 rounds had no stall. Starts go one by one.

## Build plan

1. [x] Ready checks, satisfies **AC-1**
2. [x] First snapshot, with DHCP leases cleared, satisfies **AC-6**
3. [x] Reset with force stop and parallel restore, satisfies **AC-1**, **AC-2**, **AC-3**
4. [x] Refresh after changes, with the safe swap and recovery, satisfies **AC-4**, **AC-5**

## Consequences

**Positive**:
- Every class starts the same.

**Negative / tradeoffs**:
- The firewall restarts during a reset, so the pod's Nile switches lose the Internet for a few minutes.
