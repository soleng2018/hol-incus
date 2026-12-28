# 0009. Golden state and pod reset: rationale

## Context

Students change files, firewall rules and network settings. Pods are booked back to back with a 30 minute gap. ZFS can only return to the newest snapshot unless told otherwise.

## Options considered

### Option 1: Snapshot restore

Return each VM to `golden`.

**Pros**: Fast and complete

**Cons**: Snapshots must be kept current

### Option 2: Rebuild from images

Delete and recreate each VM.

**Pros**: Nothing to keep current

**Cons**: Too slow for the gap, and loses pod configuration

## Rationale

Only a restore fits comfortably in the gap.

## References

**Project sources**: `docs/01-requirements.md` · `docs/03-resources-and-mcp.md`
