# 0008. USB dongle watchdog: rationale

## Context

The dongles share a vendor and product number and have no serial number. Linux reuses USB numbers, so after a reboot pod 1 can hold pod 2's dongle while everything looks healthy. IncusOS may have no driver for them, and then the host cannot see their MAC.

## Options considered

### Option 1: Read the MAC inside the VM

As described.

**Pros**: Proves the right dongle is really working

**Cons**: Needs the Incus agent in the VM

### Option 2: Track the physical USB port

Bind by hub port.

**Pros**: Simple

**Cons**: The Incus API does not report ports, and it breaks when a dongle moves

### Option 3: Pass a whole USB controller to each pod

PCI passthrough.

**Pros**: No tracking

**Cons**: One controller per client, which this host does not have

## Rationale

Only the first option proves the outcome that matters: this client is using this dongle.

## References

**Project sources**: `docs/02-architecture.md` · `docs/03-resources-and-mcp.md`
