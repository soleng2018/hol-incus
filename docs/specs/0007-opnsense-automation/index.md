# 0007. Student ready OPNsense firewall

**Date**: 2026-12-28
**Status**: In Progress

## Summary

Each pod gets a firewall that arrives fully configured. It handles routing to the Nile switches, DHCP, sign in for 802.1X, and Internet access. Clients reach the Internet, DNS, DHCP and RADIUS, but not each other. Students open traffic between clients themselves, and change a few other things in the web page, such as delay and packet loss.

## Requirements

Covers REQ-03, REQ-04, REQ-12 to REQ-15 in `docs/01-requirements.md`.

**User stories**:
- As a student, I want to add delay, loss, an allow rule or a block rule in a few clicks so that I can study the effect, not the setup.
- As the lab owner, I want student mistakes contained so that the pod stays online in the Nile Portal.

**Acceptance criteria**:
- **AC-1**: OSPF is `Full` on every uplink with one switch or two, and both service addresses are learned over equal paths. Check the routes, not only the state.
- **AC-2**: When one uplink fails under load, traffic recovers within the dead interval and uses the remaining links.
- **AC-3**: A relayed DHCP request works over each uplink on its own.
- **AC-4**: `employee` gets the right segment on Wi-Fi and on the wired port. A wrong password is rejected.
- **AC-5**: `bob` is accepted by RADIUS without a segment, and Nile refuses him. This is intended.
- **AC-6**: With 100 ms delay on `LAB_IMPAIR`, client to client ping rises by about 200 ms and Internet ping by about 100 ms. Client to client ping needs the student's allow rule from AC-16.
- **AC-7**: With 10% loss, 500 Internet pings lose 6 to 14%. Loss returns to zero when the pipe is disabled.
- **AC-8**: Every step of `docs/04-lab-guide-firewall.md` works as `student`, and other pages are refused.
- **AC-9**: A block everything rule on `SWITCH_ECMP` stops client traffic but not DHCP, DNS, RADIUS, OSPF or Nile's own traffic.
- **AC-10**: Adding users reloads only FreeRADIUS, and they still work after a reset.
- **AC-11**: On `192.168.18.0/24` the first client gets `.11` and the second gets no lease. On `192.168.19.0/24` both get one.
- **AC-12**: New OSPF timers in the config bring neighbours back to `Full` with no change on Nile.
- **AC-13**: With EAP-TLS, `employee` and `contractor` each get their own segment on Wi-Fi and on the wired port, with no password. A certificate from another CA, and a certificate used under another username, are both rejected.
- **AC-14**: A client that disconnects and reconnects gets the same segment again, with EAP-PEAP and with EAP-TLS.
- **AC-15**: On a clean pod, a client reaches the Internet and DNS from every subnet. It reaches no other client, neither in its own subnet nor in another one, and no other private address behind the firewall. Live View shows the blocked packets.
- **AC-16**: After a student allows `NET_SEG19` to `NET_SEG19` on `SWITCH_ECMP`, clients inside `192.168.19.0/24` reach each other in both directions. Traffic to other subnets stays blocked. A reset removes the rule.

## Decision

**Chosen option**: Option 1: Three rule layers with an empty student layer

Configure OPNsense only through its API, with fixed rules above and below an empty group that belongs to students.

## Rationale

See [rationale.md](rationale.md).

## Feature design

**Data model sketch**: OPNsense's own configuration. Nothing about it is cached on `mgmt`.

**API surface**: The OPNsense API, called only by `./labctl apply`.

**Value sourcing**:

| Action | Value produced or used | Source |
|---|---|---|
| API calls | Key and secret | `/etc/labctl/secrets/opnsense-<hash>.json` (spec 0005) |
| Routing | Addresses and timers | `pod_template.opnsense.uplinks` and `.ospf` |
| Internet rule | What counts as private | `LAB_PRIVATE`: `10.0.0.0/8`, `172.16.0.0/12`, `192.168.0.0/16` |
| DNS rule | `HOST_DNS` | `.dhcp.dns`, the servers that clients get by DHCP |
| DHCP | Scopes, DNS, domain | `.dhcp`. Lease time stays at the OPNsense default |
| RADIUS | Users, segments, secret, clients | `.radius` |
| RADIUS | CA and server certificate | The files made or checked in spec 0005 |
| Aliases | Names | `NET_` plus the scope's `name` |
| `NILE_INFRA` | Addresses | Uplink `/30`s plus `nile_infra_subnets`, given by the user |
| Drift check | Current settings | Live OPNsense API |

**Key invariants**:
- Nile's own traffic is never blocked, delayed or dropped by a student setting.
- Traffic between clients passes only when a student rule allows it.
- The one address scope and `bob` are never repaired or reported as faults.
- Generated OPNsense files are never written directly.

**Security model**: Students use a limited account. The admin account and API key are for `labctl` only. The web page is reachable only from `mgmt`.

**Critical test scenarios**: every step in [verify.md](verify.md), each tagged with its AC.

### Detailed design

### 1. Interfaces and routing
1. **Uplinks:** 1, 2 or 4 routed `/30` links to one or two Nile switches. No gateway on these interfaces.
2. **Service addresses:** create two loopback devices and assign them as interfaces: DHCP `172.16.253.2/32` and RADIUS `172.16.254.2/32`. They belong to no single link, so they stay reachable while any uplink is up. No CARP or failover is involved.
3. **OSPF (`os-frr`):** configure per interface (area on the interface entry), not with `network` statements; FRR does not accept both. Uplinks are active, loopbacks passive. `default-information originate always`. Nile reads the timers from the firewall and adopts them, so set them only here. OSPF Hello packets do not carry the network type, so keep the default `broadcast` unless spec 0007's `verify.md` shows neighbours that are `Full` but have no routes.
4. **ECMP:** tunable `net.route.multipath=1`. OSPF installs equal-cost paths to one switch or across two.
5. **Link failure:** a distribution switch in the path hides a cable pull from OPNsense, so OSPF waits for the dead interval (40 s by default). For faster failover, lower the timers in `lab-config.yaml`; Nile follows. Do not enable BFD.
6. **Management interface:** static `10.250.<pod>.1/16`, gateway `10.250.0.1`. Turn off "Block private networks" and disable reply-to, or the UI is unreachable from `mgmt`. Outbound NAT for lab subnets goes here.
7. **Web UI:** Alternate Hostnames contains exactly `<site>-pod<N>-fw.<base_domain>`, or nothing without Cloudflare (spec 0010).

### 2. Services
1. **Kea DHCPv4:** listen on the DHCP loopback only, with **socket type `udp`**. The default raw socket ignores packets whose destination is not an address on the receiving uplink, so relayed requests would be lost. Set `routers` explicitly per subnet. The one-address pool in `SEG18` is deliberate: never widen it, and never warn about it as an error.
2. **FreeRADIUS:**
   - FreeRADIUS already ships the Nile dictionary (vendor 58313). Use the attribute name **`Nile-Netseg`**. Do not install `golden/radius/dictionary.nile.reference`. The short name `netseg` fails to load with the shipped dictionary.
   - Create one AVPair object per segment: name `Nile-Netseg`, operator `=`, value `"Employee"` **including the quotes**. Link it to users.
   - Users with `expect: no_segment` (bob) get no AVPair. RADIUS returns Access-Accept without a segment, and Nile refuses the client on a multi-segment SSID or wired port. This is a lab exercise. Do not "fix" it.
   - Import the CA certificate (without its key) and the server certificate from spec 0005 through System > Trust. Never generate them here: Windows already trusts that CA.
   - **EAP settings:** default type `peap`, "Use own certificates" on with that CA and certificate, lowest TLS version 1.2. This serves both methods: a client set to EAP-TLS asks for it by itself.
   - **"Check TLS Common-Name" must be on.** Without it, a student with the `contractor` certificate can type `employee` as identity and get that segment.
   - **"Enable VLAN assignment" must be on**, although no VLAN is assigned. The plugin copies attributes out of the PEAP tunnel only when it is on. Without it, `Nile-Netseg` never reaches Nile.
   - **Watch for lost segments on reconnect.** The plugin lets clients resume a TLS session for 24 hours, and remembers only the VLAN attribute. A resumed PEAP session skips the inner sign in, so the segment may be missing. If AC-14 fails, add a second small patch to the image that sets `enable = no` under `cache` in the plugin's EAP template.

### 3. What students find ready-made

| Item | Value |
| :--- | :--- |
| Interface group | `SWITCH_ECMP`: all uplinks. Firewall rules go here once, not per uplink |
| Aliases | `NET_<name>` for each DHCP subnet, `NET_LAB` (all), `HOST_DHCP`, `HOST_DNS`, `HOST_RADIUS`, `LAB_PRIVATE`, `NILE_INFRA` (uplink `/30`s plus `nile_infra_subnets`) |
| Pipe | `LAB_IMPAIR`: 1 Gbit/s, no delay, no loss, **disabled** |
| Shaper rules | One per uplink, direction `in`, source **not** `NILE_INFRA`, target `LAB_IMPAIR`, enabled. They do nothing until the pipe is enabled |
| Student login | Pages: Aliases, Rules, Shaper, Shaper status, States, Live View, Packet Capture |

**Shaper rules must be per uplink.** The shaper (`ipfw`) matches real interface names, so a rule on `SWITCH_ECMP` is accepted and never matches. This is why the rules ship ready-made and students only edit the pipe.

**Firewall rules come in three layers.** OPNsense evaluates floating, then group, then interface rules, and the first match wins. This keeps student rules effective without touching sequence numbers. A new rule is added last in its layer, so if the Internet rule were in the same layer, a student's block rule would never match.

| Layer | Contents | Who edits it |
| :--- | :--- | :--- |
| Floating (all uplinks selected; with a single uplink, use "any interface except management", because one interface makes it an interface rule) | `LAB-CORE:` allow OSPF; UDP 67 to `HOST_DHCP`; TCP and UDP 53 to `HOST_DNS`; UDP 1812-1813 to `HOST_RADIUS`; `NILE_INFRA` to any | Nobody |
| Group `SWITCH_ECMP` | Empty at the start | **Students** |
| Interface (one per uplink) | `LAB-CORE:` allow any to **not** `LAB_PRIVATE` (the Internet) | Nobody |

All are direction `in`, quick, state type `sloppy`, because ECMP and hairpinned traffic can be asymmetric. OPNsense cannot lock single rules, so "Nobody" is by convention and a reset restores them.

**Clients cannot reach each other until a student allows it.** Nile sends all client traffic to the firewall, also between two clients in one subnet such as `192.168.19.10` and `192.168.19.20`. No rule allows a private destination, so OPNsense's own default deny drops it and logs it. No block rule is added: a missing permission is what the student has to find and fix. This also keeps clients away from the management network.

**Nile's own traffic must always pass.** The switches and APs reach the Nile cloud through this firewall, and Nile's DHCP service is in the cloud too, over a tunnel straight from the switch. If a student's block rule or packet loss hit that traffic, the whole pod would go offline in the Nile Portal. Hence the `NILE_INFRA` rule and the shaper exclusion. The Internet rule accepts any source, because segments on Nile's DHCP use subnets this firewall does not know. Outbound NAT likewise covers every private source arriving on an uplink.

### 4. Diff-only updates
1. Read the **live** configuration through the API and compare it. Never trust a hash stored on `mgmt`: a reset rolls OPNsense back and the stored hash would be wrong.
2. Apply and reload only changed services.
3. After a successful change, refresh that OPNsense VM's `golden` (spec 0009). Otherwise the next reset removes the change.

### Until later features exist
- Before spec 0008, bind dongles by hand for the checks: run `./20-usb-identity.sh` to find each one, ask the user, then add it to the client's `usb-<client>` profile.
- Before spec 0009, skip the `golden` refresh in step 3 of the section above.


## Build plan

1. [ ] Management interface, uplinks, loopbacks, OSPF and ECMP on pod 1, satisfies **AC-1**, **AC-2**, **AC-12**
2. [ ] DHCP on the loopback, satisfies **AC-3**, **AC-11**
3. [ ] RADIUS, certificates, segments and users, satisfies **AC-4**, **AC-5**, **AC-13**, **AC-14**
4. [ ] Outbound NAT, aliases, the three rule layers and the student account, satisfies **AC-8**, **AC-9**
5. [ ] Impairment pipe and one shaper rule per uplink, satisfies **AC-6**, **AC-7**
6. [x] Internet only rule and the DNS rule instead of allow everything, lab guide in the new order, satisfies **AC-15**, **AC-16**
7. [x] Live comparison, reload only what changed, refresh `golden`, satisfies **AC-10**

## Consequences

**Positive**:
- A student can break only what a reset repairs.

**Negative / tradeoffs**:
- Anything between clients, such as a ping or a file share, fails until the student adds the allow rule. That is the exercise.
- A student's block rule must sit above their own allow rule, or it never matches.
- A cable pull behind the distribution switch is noticed only after the dead interval.
- OPNsense cannot lock single rules, so students can edit the fixed ones. A reset repairs that.

## Follow-up

- [ ] In every pod's Nile Portal, the segment `Employee` must use `192.168.19.0/24`, or the exercise of AC-16 does not work there. In the test lab on 2026-12-30: Pod 1 yes (`employee` got `192.168.19.61`, `contractor` got `192.168.20.60`), Pod 2 no (`192.168.12.x` and `192.168.11.x`).
- [ ] The user types `nile_infra_subnets` into `lab-config.yaml`.
