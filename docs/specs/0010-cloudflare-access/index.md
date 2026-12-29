# 0010. Remote access through Cloudflare

**Date**: 2026-12-28
**Status**: Proposed

## Summary

Students open their Windows desktop and firewall page in a browser, from anywhere. Cloudflare checks who they are first. A student can open only their own pod.

## Requirements

Covers REQ-08 in `docs/01-requirements.md`.

**User stories**:
- As a student, I want to reach my desktop from a browser so that I need no software.
- As the lab owner, I want each student limited to one pod so that classes stay separate.

**Acceptance criteria**:
- **AC-1**: A pod 1 student opens a desktop and the firewall page with a valid certificate and no host name error.
- **AC-2**: The same student is refused by pod 2.
- **AC-3**: A user outside every group is refused before reaching any lab VM.
- **AC-4**: The desktop session stays up when the client's Wi-Fi drops.

## Decision

**Chosen option**: Option 1: Browser desktop through Cloudflare

One tunnel managed through the Cloudflare API, with an Access application per pod for desktops and for the firewall page.

## Rationale

See [rationale.md](rationale.md).

## Feature design

**Data model sketch**: Cloudflare objects, found again by their name prefix. Nothing is stored locally.

**API surface**: The Cloudflare API, called only by `./labctl apply`.

**Value sourcing**:

| Action | Value produced or used | Source |
|---|---|---|
| Every call | Account, zone, token, tunnel | `cloudflare` in `lab-config.yaml` |
| Applications | Who may enter | `cloudflare.pod_access_groups[<pod id>]` |
| Host names | Name | `pod<N>-fw` and `pod<N>-<client>` plus `base_domain` |
| Clean up | Which objects are ours | Name prefix `labctl-<project_prefix>` |

**Key invariants**:
- Objects without our prefix are never changed or deleted.
- Host names stay one level below the zone, so the free certificate covers them.

**Security model**: Cloudflare Access with Authentik decides who enters. Windows and OPNsense still ask for their own login. The reset hook host name admits only the reservations app's service token (spec 0011).

**Critical test scenarios**: every step in [verify.md](verify.md), each tagged with its AC.

### Detailed design

1. Use a **remotely managed** tunnel. Configure it through the Cloudflare API; a local `config.yml` would be ignored. `cloudflared` runs with only the token.
2. **Firewall UI:** public hostname `pod<N>-fw.<base_domain>` to `https://10.250.<N>.1` with `noTLSVerify`, plus an Access application per pod.
3. **Browser RDP** does not use an `rdp://` ingress rule. Create a tunnel CIDR route for `10.250.0.0/16`, one target per Windows client at its static address `10.250.<N>.<mgmt_host_octet>` (spec 0006), a proxied DNS record, and an RDP Access application per pod.
4. **Policies:** each pod's applications allow only `pod_access_groups[<N>]`, through the Authentik identity provider.
5. **Reset hook** (spec 0011): `reset_hook.hostname` to the local service, behind its own Access application. Its only policy has the action **Service Auth** and includes only the token `reset_hook.access_service_token_id`. Authentik is not involved. Never use the action Bypass: that would remove the check.
6. **Hostnames** stay one level below the zone. Free Universal SSL does not cover `pod1-fw.lab.example.com`.
7. Remove Cloudflare objects for deleted pods, and touch only objects tagged by `labctl`.

## Build plan

1. [ ] Tunnel, DNS and firewall page for pod 1, satisfies **AC-1**
2. [ ] Desktop targets and applications for pod 1, satisfies **AC-1**, **AC-4**
3. [ ] Policies for all pods, and removal of old objects, satisfies **AC-2**, **AC-3**

## Consequences

**Positive**:
- No VPN and no open ports.

**Negative / tradeoffs**:
- Lab access depends on Cloudflare and Authentik being up.

## Follow-up

- [ ] The user supplies the Cloudflare IDs and API token.
