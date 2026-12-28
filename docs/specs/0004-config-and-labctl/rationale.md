# 0004. Config file and the labctl command: rationale

## Context

The lab has many settings that must agree with each other, such as VLAN counts, MAC addresses and subnets. A wrong value can take down a running class.

## Options considered

### Option 1: Python CLI around OpenTofu

Checks first, then runs OpenTofu and the API steps.

**Pros**: Can check rules a schema cannot

**Cons**: Our own code to maintain

### Option 2: OpenTofu alone

Variable validation only.

**Pros**: No extra tool

**Cons**: Cannot configure OPNsense, restore snapshots or lock

## Rationale

Resets, OPNsense and USB handling sit outside OpenTofu, so a small command is needed. Two lock levels let labs that end together reset together.

## References

**Project sources**: `docs/01-requirements.md` · `docs/03-resources-and-mcp.md`
