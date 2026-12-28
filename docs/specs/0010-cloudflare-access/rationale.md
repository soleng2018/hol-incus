# 0010. Remote access through Cloudflare: rationale

## Context

Students and partners join from outside. The desktops sit on a private network with no gateway.

## Options considered

### Option 1: Browser desktop through Cloudflare

As described.

**Pros**: Nothing to install

**Cons**: Tied to one provider

### Option 2: A VPN

Students join a private network.

**Pros**: Provider neutral

**Cons**: Software to install, and wider network access than needed

## Rationale

Customers and partners often cannot install software, and per pod policies are simpler in Access than on a VPN.

## References

**Project sources**: `docs/01-requirements.md` · `docs/03-resources-and-mcp.md`
