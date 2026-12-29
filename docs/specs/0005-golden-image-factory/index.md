# 0005. Golden image factory

**Date**: 2026-12-28
**Status**: Accepted

## Summary

This builds ready made images for Windows, the OPNsense firewall and Linux, with nobody at the keyboard. Windows is set up so that only remote desktop uses the management network. All other traffic must use the Wi-Fi or wired dongle.

## Requirements

Covers REQ-05, REQ-06, REQ-11, REQ-12 in `docs/01-requirements.md`.

**User stories**:
- As the lab owner, I want images built from an ISO and one folder so that a new Windows or firewall version is one command.
- As a student, I want my traffic to use the Wi-Fi or wired connection so that what I see is the real lab.

**Acceptance criteria**:
- **AC-1**: All images build with no console input.
- **AC-2**: Two Windows clones have different names and SIDs, trust the lab CA, and have the tools folder.
- **AC-3**: `Test-LabNetwork.ps1` passes on every clone. With no dongle, `8.8.8.8` has no route.
- **AC-4**: With a wired dongle attached, the adapter shows the Authentication tab.
- **AC-5**: Changing any input, even only a password, produces a new image and leaves running VMs alone.
- **AC-6**: In OPNsense, Delay and Packet loss are both visible on a pipe, and a loss of 2 appears as `plr 0.02`.
- **AC-7**: On every clone, the lab user has one client certificate with its private key for each RADIUS user marked `client_cert`. No client certificate is a trusted root, and no `.pfx` file is left on the disk.
- **AC-8**: A clone with a lab MAC sets its own static management address at every start, with no gateway and no DNS. A clone with any other MAC keeps using DHCP.

## Decision

**Chosen option**: Option 1: Sysprep image plus a small OPNsense patch

Repack Windows with distrobuilder from a pinned commit, generalise with Sysprep, and build OPNsense from FreeBSD plus a small pinned patch.

## Rationale

See [rationale.md](rationale.md).

## Feature design

**Data model sketch**: Incus images in the `default` project, named `<name>-<hash>`. API key in `/etc/labctl/secrets/opnsense-<hash>.json`.

**API surface**: `./labctl apply [--rebuild-images]`.

**Value sourcing**:

| Action | Value produced or used | Source |
|---|---|---|
| Windows build | ISO, edition, drivers, files, user | `images.windows` in `lab-config.yaml` |
| OPNsense build | Release and FreeBSD image | `images.opnsense` |
| OPNsense build | API key and secret | Generated during the build, stored in `/etc/labctl/secrets/opnsense-<hash>.json` |
| Publish | Image alias | `<name>-<hash>`, hash of every input listed under Caching |
| Certificates | CA, server and client certificates | `radius.tls_certs` if given, otherwise generated once and kept in `/etc/labctl/secrets/radius/` |
| Certificates | Who gets a client certificate | `radius.users` with `client_cert: true` |
| Certificates | Password of the `.pfx` files | `images.windows.password` |
| Clone | Computer name | Random, from `clone-unattend.xml` |
| Clone | Management address | The last two numbers from its MAC (`02:4c:42:<pod>:01:<octet>`, in hex), the first two from `mgmt_vm_ip` |

**Key invariants**:
- OPNsense is never updated in place, because an update removes the packet loss patch.
- No layer of the traffic separation relies on another.

**Security model**: Images contain the lab user's password and the firewall API key. They stay in the server's `default` project and are never exported. The Windows image also holds the client certificates with their keys, which students can copy. So the CA must be used for this lab only. The CA key and the server key never leave `mgmt` and the firewall.

**Critical test scenarios**: every step in [verify.md](verify.md), each tagged with its AC.

### Detailed design

### Certificates for 802.1X (before any image)
The lab tests two sign in methods. **EAP-PEAP**: the client checks the server certificate, then sends a username and password. **EAP-TLS**: both sides show a certificate, and there is no password. Windows needs the CA for both, and a client certificate for EAP-TLS. So the certificates come first, and spec 0007 imports the same files.

1. If `radius.tls_certs` is empty, generate a lab CA and a server certificate with `openssl`. Generate once and reuse: new ones would mean a new Windows image. RSA 2048, 10 years. The server certificate has the usage Server Authentication and the DNS name `radius.<dhcp.domain>`.
2. For each RADIUS user with `client_cert: true`, make a client certificate from that CA with the usage Client Authentication. **The common name is exactly the username**, because RADIUS looks up the segment by it.
3. Put the CA certificate (never its key) in `<files_dir>/certs/`, and the client certificates in `<files_dir>/client-certs/<username>.pfx`.
4. If the user supplies `tls_certs`, there is no CA key to sign with. They then supply the `.pfx` files too, protected with `images.windows.password`. Stop with a clear message if one is missing.

### Windows (`win11-golden`)
1. **Repack.** Put a copy of the ISO's `efi/microsoft/boot/efisys_noprompt.bin` at `overlay/efi/microsoft/boot/efisys.bin`. Without this, Setup waits for "press any key".
   `distrobuilder repack-windows --drivers <virtio_iso> --unattend Autounattend.xml --add-dir <files_dir>:LabAssets --add-dir golden/windows:LabScripts --add-dir overlay: <iso> win11-repacked.iso`
2. **Build VM.** `image.os=Windows`, 64 GiB root, a `tpm` device, an `agent:config` disk (permanent: the Windows agent needs it at every boot) and **no NIC**. A NIC lets Store apps update, which breaks Sysprep.
3. **`Autounattend.xml`** installs the configured edition and enters **audit mode**. A provisioning script then:
   - finds the media by looking for a `\LabAssets` folder on every drive. Never assume `D:`.
   - imports `certs/` into `LocalMachine\Root`, runs `pnputil /add-driver drivers\*.inf /subdirs /install`, and copies the rest to `C:\LabTools`
   - copies `client-certs/` to `C:\LabTools\system`, never into a trusted root store
   - copies `golden/windows/*.ps1` to `C:\LabTools\system` and registers `Set-LabNetwork.ps1` as an at-startup SYSTEM task named `Lab Network`
   - runs the agent's `install.ps1`, and sets `HKLM\SYSTEM\CurrentControlSet\Control\BitLocker\PreventDeviceEncryption=1`
   - turns off sleep, and turns off random hardware addresses for Wi-Fi (the watchdog identifies dongles by MAC)
   - runs `sysprep /generalize /oobe /shutdown /unattend:clone-unattend.xml`
4. **`clone-unattend.xml`** gives each clone a random computer name, creates the user, enables autologon, skips OOBE, imports the client certificates at first sign in to the user's own store (`CurrentUser\My`), deletes the `.pfx` files, and writes `C:\LabTools\system\ready.txt` last.
5. Publish the stopped VM.

### Traffic separation (required)
RDP uses the management NIC. **Everything else uses the Wi-Fi or wired dongle.** Three independent layers:

| Layer | What it does | Where |
| :--- | :--- | :--- |
| DHCP | Until the Windows script has run for the first time, the management NIC uses DHCP, which gives no gateway and no DNS | spec 0003 |
| Windows | Management NIC has a static address, refuses default routes, has metric 9000, no IPv6, no DNS registration. RDP is allowed only there, only from `10.250.0.2` | `Set-LabNetwork.ps1` |
| Hypervisor | NIC ACL allows only RDP from `mgmt`. A student who adds a gateway by hand still gets nowhere | spec 0006 |

**Static address.** At every start, `Set-LabNetwork.ps1` reads the MAC of the management NIC. If it has the form `02:4c:42:<pod>:01:<octet>`, the script:
- works out the address: `02:4c:42:01:01:0b` with `mgmt_vm_ip` `10.250.0.2` gives `10.250.1.11/16`
- turns DHCP off on this NIC, removes any other IPv4 address and any DNS server, and sets the address in the persistent store, so it is also part of `golden`
- changes nothing if all of this is already right

`Test-LabNetwork.ps1` checks the same. With a lab MAC: DHCP off, exactly one IPv4 address, the right one with `/16`. With any other MAC: DHCP on.

With any other MAC the script leaves DHCP on. The Windows image build and temporary test VMs need that. `V70` tests both: one clone with a lab MAC and one without. No pod number or address is stored in the image, so one image serves every pod.

RDP needs no gateway because `mgmt` is on the same subnet. With the dongle down, the client has no Internet at all. That is correct.

### OPNsense (`opnsense-golden`)
1. Launch `images:freebsd/15.1` as a VM with `security.secureboot=false`. Install the FreeBSD Incus agent.
2. Run `opnsense-bootstrap -y -f -r 26.7`. It reboots by itself; wait for it to return.
3. **Second phase:** install `os-frr` and `os-freeradius`. Do not install `os-qemu-guest-agent`; Incus does not use it.
4. Apply `golden/opnsense/shaper-packet-loss.patch` with `patch -p1 -d /usr/local/opnsense`. Fail the build on any reject. This adds **Packet loss (%)** next to **Delay (ms)** in Firewall > Shaper > Pipes.
5. Install a `config.xml` with `vtnet0` as the management interface (static IP is set per pod in spec 0007), the API key and the admin user. The stock file has placeholder interfaces and waits at a console prompt.
6. Never update OPNsense in place. An update removes the patch. Change `release` and rebuild.

### Linux (`linux-golden`)
Copy `images:ubuntu/26.04/cloud`.

### Caching
Publish as `<name>-<hash>`. The hash covers every input: ISO checksum, `files_dir`, certificates, credentials, unattend files, scripts, patch, OPNsense release and distrobuilder commit. OpenTofu references the exact alias, so a new image never replaces running VMs unless `--full-rebuild --confirm` is given.

## Build plan

1. [x] Hashing and alias scheme, satisfies **AC-5**
2. [x] CA, server and client certificates, satisfies **AC-2**, **AC-7**
3. [x] Windows: repack, audit mode provisioning, Sysprep, publish, satisfies **AC-1**, **AC-2**, **AC-7**
4. [x] Windows: `Lab Network` startup task and wired 802.1X service, satisfies **AC-3**, **AC-4**
5. [x] OPNsense: bootstrap, plugins, patch, starting config, publish, satisfies **AC-1**, **AC-6**
6. [x] Linux: copy the source image, satisfies **AC-1**
7. [x] Windows: static management address from the MAC, in `Set-LabNetwork.ps1`, and a check of it in `Test-LabNetwork.ps1`, satisfies **AC-8**

## Consequences

**Positive**:
- Every pod starts from identical, tested images.

**Negative / tradeoffs**:
- The distrobuilder options we need are newer than its last release, so we build from source.
- A new OPNsense release means checking the patch again.
- Adding or removing a user with `client_cert: true` means a new Windows image.
