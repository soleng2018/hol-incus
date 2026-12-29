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

### Management addresses of the clients (added 2026-12-29)

Until then, clients got their fixed address by DHCP. On the test server every client got one at startup, but no renewal was ever answered, so remote desktop was gone about an hour later. The likely cause is that `lab-client` allows nothing out. This was not proven.

| Option | For | Against |
| :--- | :--- | :--- |
| **Static, worked out from the MAC (chosen)** | One image for all. Correct from the first start. Repairs itself at every start. A changed octet needs no extra step | The MAC carries a meaning that you have to know |
| Static, written by `labctl` through the Incus agent | No meaning in the MAC | One more step before a clone is usable, and it must be repeated after every change |
| Keep DHCP with a very long lease (`ipv4.dhcp.expiry`) | One network setting, no new image | The address still depends on a service, and Cloudflare needs one that does not |
| Keep DHCP, let renewals out | Smallest change | Remote desktop still depends on a service that clients do not need, and "nothing out" gets an exception |

## Rationale

Per NIC rules give the same isolation with less wiring. The second option remains the fallback if `V10` fails.

The address of a desktop never changes and Cloudflare points at it, so a service that hands it out adds only a way to fail.

## References

**Project sources**: `docs/02-architecture.md` · `docs/05-validation.md` · `docs/03-resources-and-mcp.md`
