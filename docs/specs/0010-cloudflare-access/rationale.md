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

### Details settled on 2026-12-29

| Question | Chosen | Why |
|---|---|---|
| Who sets up Cloudflare | `labctl` does everything | The user's decision. Adding a pod needs no work by hand |
| Who gets in | Authentik groups, plus one instructor group | The user's decision. Class changes never touch the lab |
| Account, zone, tunnel and provider IDs | Looked up or made by `labctl` | Fewer settings to copy, and none to get wrong |
| Private network | A virtual network of our own, one route per desktop | A route for all of `10.250.0.0/16` could clash, and would also expose `mgmt` and the firewalls to other users of the account |
| Desktop host names | One per client, each with its own application | The same pattern as the desktops that already run in this account |
| Group rule | The `groups` claim from Authentik (OIDC), matched by exact name | Read from the account: every pod policy there already works this way |
| Names | Every name carries `site`, for example `dev` | A development lab and a production lab can share one account and one domain. Neither can delete the other's objects |
| Ending an open desktop | The pod reset | The user's decision. The reservations system already sees when a reset was skipped or failed |
| Clipboard | Text and files | The user's decision |
| Session | 24 hours | The user's decision: nobody has to sign in again during a lab, and the reservations system ends the sign in afterwards |

## Rationale

Customers and partners often cannot install software, and per pod policies are simpler in Access than on a VPN.

## References

**Project sources**: `docs/01-requirements.md` · `docs/03-resources-and-mcp.md`

**Cloudflare documentation, read on 2026-12-29**: browser based RDP · infrastructure targets · Access applications and policies · tunnel configuration · tunnel run parameters · API token permissions
