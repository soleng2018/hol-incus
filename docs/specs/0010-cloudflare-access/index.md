# 0010. Remote access through Cloudflare

**Date**: 2026-12-28
**Status**: In Progress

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
- **AC-5**: `apply` never changes or deletes a Cloudflare object that it did not make. If a name it needs is taken, it stops and says which one.
- **AC-6**: A member of the instructor group opens every pod.
- **AC-7**: Text and files can be copied both ways between the student's computer and the desktop.
- **AC-8**: A second `apply` changes nothing in Cloudflare. `apply --dry-run` lists the changes and makes none.

## Decision

**Chosen option**: Option 1: Browser desktop through Cloudflare

One tunnel managed through the Cloudflare API, with an Access application per pod for desktops and for the firewall page.

## Rationale

See [rationale.md](rationale.md).

## Feature design

**Data model sketch**: Cloudflare objects, found again by name or comment. `mgmt` stores the tunnel token, and `/var/lib/labctl/cloudflare.json` with the `site` and zone last used, never a secret.

**API surface**: The Cloudflare API. `./labctl apply` changes it. `status` only reads.

**Settings** (`cloudflare` in `lab-config.yaml`): `api_token`, `base_domain`, `site` (short name of this lab, for example `dev`, lowercase letters and digits only), `pod_access_groups`, `instructor_group`, `enabled` (default true, `false` takes the whole lab offline), and `login_provider` (a name, only needed if the account has more than one). The settings `account_id`, `zone_id`, `tunnel_id`, `tunnel_token` and `access_idp_id` go away.

**Value sourcing**:

| Action | Value produced or used | Source |
|---|---|---|
| Every call | API token | `cloudflare.api_token` |
| Every call | Zone and account ID | Looked up from `base_domain`, which must be the zone itself |
| Tunnel | ID and token | Made by `labctl`, then read through the API |
| Policies | Login provider ID | Looked up in the account. It must be of type `oidc` and list `groups` among its claims, otherwise `apply` stops |
| Policies | Who may enter pod N | `pod_access_groups[<N>]` and `instructor_group`, exact names of Authentik groups. An empty name is refused |
| Host names | Name | `<site>-pod<N>-fw` and `<site>-pod<N>-<client>` plus `base_domain` |
| Desktops | Address | `10.250.<N>.<mgmt_host_octet>` (spec 0006), port 3389 |
| Links for people | Desktop link | `https://<site>-pod<N>-<client>.<base_domain>/rdp/<virtual network ID>/<address>/3389`, shown by `labctl status`. If Cloudflare does not answer it shows `unknown`, and `status` still works |
| Every name | Which lab it is | `cloudflare.site` |
| Firewall page | Access team name | Read from the account (`auth_domain`, without `.cloudflareaccess.com`) |
| Firewall page | Audience tag | Returned with the Access application |
| Reset hook | Local address | `http://127.0.0.1:8011`, fixed |
| Clean up | Which objects are ours | See Ownership |

**Key invariants**:
- Objects that are not ours are never changed or deleted.
- No host name exists before the application and policy that protect it.
- No one reaches a desktop around the Access sign in, also not with an enrolled Cloudflare WARP device.
- Host names stay one level below the zone, so the free certificate covers them.

**Security model**: Cloudflare Access with Authentik decides who enters. Windows and OPNsense still ask for their own login. For the firewall page, `cloudflared` also refuses requests that did not pass Access. The API token and the tunnel token are readable only by root on `mgmt`, and never appear in a command line, output or log. The reset hook host name admits only the reservations app's service token (spec 0011).

**Critical test scenarios**: every step in [verify.md](verify.md), each tagged with its AC.

### Detailed design

1. **Tunnel.** `labctl` makes one **remotely managed** tunnel and a virtual network of its own, both named `labctl-<site>`. The separate virtual network means that the lab's addresses cannot clash with other private networks in the account.
2. **`cloudflared`** runs on `mgmt` as a systemd service with `--token-file` (needs 2025.4.0 or later). The file is `/etc/labctl/secrets/cloudflared-token`, mode 0600. `apply` writes the unit and the file, and restarts the service only when one of them changed. Automatic updates are off, and the version is pinned in `bootstrap/mgmt-cloud-init.yaml`.
3. **Tunnel settings are sent whole.** The call replaces everything, so `labctl` always sends every host name of the lab, the reset hook included, and `http_status:404` as the last rule. A host name is only sent once its application and policy exist. The tunnel belongs to the lab alone.
4. **Firewall page:** `<site>-pod<N>-fw.<base_domain>` to `https://10.250.<N>.1` with `noTLSVerify`, a proxied CNAME to the tunnel, and one Access application per pod. `originRequest.access.required` is on, with that application's audience tag.
5. **OPNsense** refuses unknown host names and referers. `labctl` adds `<site>-pod<N>-fw.<base_domain>` to its alternate host names, through the Incus agent, as one more item of the live comparison in `opnsense.configure`, so it ends up in `golden` and in the dry run. `labctl` owns that whole setting: exactly this one name, or empty without Cloudflare. The web page is reloaded after a change. Both checks stay on. As with every firewall change, the first `apply` that adds it takes each firewall back to its clean state.
6. **Browser desktops** do not use an `rdp://` rule. Per Windows client:
   - one tunnel route for its single address, in our virtual network
   - one target, named `labctl-<site>-pod<N>-<client>`
   - one proxied DNS record `<site>-pod<N>-<client>.<base_domain>`. Its content is never used: `240.0.0.0`
   - one Access application of type `rdp`, named `labctl-<site>-pod<N>-<client>`, for that host name, with `target_criteria`: port 3389, protocol `RDP`, `include.target_attributes.hostname` = that target name
7. **Policies:** one reusable policy per pod, used by all of the pod's applications. It has the decision `allow` and one `include` rule per group (pod groups, then the instructor group). Any one of them is enough:
   ```json
   {"oidc": {"identity_provider_id": "<ID>", "claim_name": "groups", "claim_value": "<group>"}}
   ```
   `connection_rules.rdp` allows `text` and `file` in both directions. Every application allows only this login provider, goes straight to its sign in page (`auto_redirect_to_identity`), and has a session of `24h`. The reservations system ends the sign in when the lab ends; `labctl` does not.
8. **Order.** Adding: policy, application, then route, target, tunnel rule and DNS last. Removing: DNS and tunnel rule first, application and policy last. A run that stops half way therefore leaves something unreachable, never something open.
9. **Ownership.** Tunnel, virtual network, policies, applications, targets and the Gateway rule: the name is `labctl-<site>` or starts with `labctl-<site>-`. DNS records and routes: the comment is exactly `labctl-<site>`. A DNS name that exists without our comment is an error.
10. **Removal.** The wanted state covers pods, clients and the reset hook. Everything of ours that is not wanted is deleted, in the order above.
    - **`site` or `base_domain` changed:** `apply` first removes all objects of the old one, known from the saved file. If the token may not, it stops and changes nothing.
    - **`enabled: false`:** `apply` removes everything of ours, stops `cloudflared` and deletes its token.
    - **Section deleted while objects still exist:** `apply` stops and says to set `enabled: false` first.
11. **Reset hook** (spec 0011): `reset_hook.hostname` to the local service, behind its own Access application. Its only policy has the action **Service Auth** and includes only the token `reset_hook.access_service_token_id`. Authentik is not involved. Never use the action Bypass: that would remove the check. Its name is `labctl-<site>-reset-hook`, the host name must be one level below `base_domain`, and `originRequest.access.required` is on here too.
12. **When it runs.** In `apply`, under the same whole lab lock, after the VMs and after the pods.
    - A pod that failed does not stop this step, and a Cloudflare error undoes nothing on the pods. All problems are reported together at the end.
    - A missing or wrong token, group setting or login provider is found before anything is changed.
    - `--pod podN` creates and updates only that pod and removes nothing. The tunnel settings still contain every pod that is already published.
    - `--dry-run` only reads. What does not exist yet is listed as `will be created`.
    - `reset` never calls Cloudflare.
13. **Changes made by hand.** On our objects, `labctl` compares every field that it sets and puts it back. An extra policy on one of our applications is removed. Fields that it does not set are ignored. An application of someone else on a host name that we need is an error that names it.
14. **WARP devices.** A tunnel route can also be used by devices enrolled in the account's WARP client, without the application's policy. Test this with one enrolled device before pod 2 is published. If it can connect, `labctl` adds a Gateway network rule `labctl-<site>-block`, before the first route, that blocks our virtual network and leaves the browser desktops working.
15. **Open desktops.** It is not documented whether ending a sign in closes a desktop that is already open. Test it. If it stays open, the pod reset is what ends it.

**API token.** Limited to the one account and the one zone:

| Where | Permission | Right | For |
|---|---|---|---|
| Account | Cloudflare Tunnel | Edit | Tunnel and its token |
| Account | Cloudflare One Networks | Edit | Virtual network and routes |
| Account | Access: Apps and Policies | Edit | Applications and policies |
| Account | Access: Organizations, Identity Providers, and Groups | Read | Login provider and existing groups |
| Account | Zero Trust | Edit | Desktop targets |
| Zone | DNS | Edit | Host names |
| Zone | Zone | Read | Zone and account ID |

## Build plan

1. [x] Settings: schema, both example files, checks and the pinned `cloudflared`, satisfies **AC-5**
2. [x] Look up the account and compare with what exists, read only, also for `--dry-run`, satisfies **AC-5**, **AC-8**
3. [ ] Pod 1: tunnel, `cloudflared`, policy, firewall page and its name in OPNsense, satisfies **AC-1**, **AC-3**
4. [ ] Pod 1: one desktop and its link in `status`. The account already has working applications of this type to compare with, satisfies **AC-1**, **AC-4**, **AC-7**
5. [ ] Test the WARP way in and what happens to an open desktop, and add the Gateway rule if needed, satisfies **AC-2**, **AC-3**
6. [ ] All pods, instructors, `--pod`, changes made by hand and every kind of removal, satisfies **AC-2**, **AC-5**, **AC-6**, **AC-8**

The reset hook's host name is built with spec 0011.

## Consequences

**Positive**:
- No VPN and no open ports.

**Negative / tradeoffs**:
- Lab access depends on Cloudflare and Authentik being up.
- If the reservations system does not end a sign in, that student can return to their old pod for up to 24 hours after signing in.
- If ending a sign in does not close an open desktop, and the reset is skipped or fails, the student stays connected until someone resets the pod.
- Files copied onto a desktop stay only until the next reset.

## Follow-up

- [ ] The user creates the groups in Authentik: one per pod and one for instructors.
- [ ] The reservations system takes the student out of the pod's group first, then ends the sign in. It has to cover every application of the pod, which it can find by the name `labctl-<site>-pod<N>-`. Agree on this with whoever maintains that system.
- [ ] Check that Zero Trust Edit is really needed for targets. If a narrower right works, use that.
