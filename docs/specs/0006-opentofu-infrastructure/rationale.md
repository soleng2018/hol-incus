# 0006. Pod infrastructure with OpenTofu: rationale

## Context

All pods use the same internal addresses and share one management network. Rules on an Incus bridge only filter traffic crossing the host, not traffic between VMs.

## Options considered

### Option 1: One shared management network with rules per NIC

As described.

**Pros**: One network, `mgmt` reaches everything

**Cons**: Relies on recent Incus features, checked by `V10`

### Option 2: One management network per pod

Separate bridges.

**Pros**: Isolation by design

**Cons**: `mgmt` needs a NIC per pod

## Rationale

Per NIC rules give the same isolation with less wiring. The second option remains the fallback if `V10` fails.

## References

**Project sources**: `docs/02-architecture.md` · `docs/05-validation.md` · `docs/03-resources-and-mcp.md`
