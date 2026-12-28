# 0005. Golden image factory

**Date**: 2026-12-28
**Status**: Proposed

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
| Clone | Computer name | Random, from `clone-unattend.xml` |

**Key invariants**:
- OPNsense is never updated in place, because an update removes the packet loss patch.
- No layer of the traffic separation relies on another.

**Security model**: Images contain the lab user's password and the firewall API key. They stay in the server's `default` project and are never exported.

**Critical test scenarios**: every step in [verify.md](verify.md), each tagged with its AC.

### Detailed design

### Windows (`win11-golden`)
1. **Repack.** Put a copy of the ISO's `efi/microsoft/boot/efisys_noprompt.bin` at `overlay/efi/microsoft/boot/efisys.bin`. Without this, Setup waits for "press any key".
   `distrobuilder repack-windows --drivers <virtio_iso> --unattend Autounattend.xml --add-dir <files_dir>:LabAssets --add-dir golden/windows:LabScripts --add-dir overlay: <iso> win11-repacked.iso`
2. **Build VM.** `image.os=Windows`, 64 GiB root, a `tpm` device, an `agent:config` disk (permanent: the Windows agent needs it at every boot) and **no NIC**. A NIC lets Store apps update, which breaks Sysprep.
3. **`Autounattend.xml`** installs the configured edition and enters **audit mode**. A provisioning script then:
   - finds the media by looking for a `\LabAssets` folder on every drive. Never assume `D:`.
   - imports `certs/` into `LocalMachine\Root`, runs `pnputil /add-driver drivers\*.inf /subdirs /install`, and copies the rest to `C:\LabTools`
   - copies `golden/windows/*.ps1` to `C:\LabTools\system` and registers `Set-LabNetwork.ps1` as an at-startup SYSTEM task named `Lab Network`
   - runs the agent's `install.ps1`, and sets `HKLM\SYSTEM\CurrentControlSet\Control\BitLocker\PreventDeviceEncryption=1`
   - turns off sleep, and turns off random hardware addresses for Wi-Fi (the watchdog identifies dongles by MAC)
   - runs `sysprep /generalize /oobe /shutdown /unattend:clone-unattend.xml`
4. **`clone-unattend.xml`** gives each clone a random computer name, creates the user, enables autologon, skips OOBE and writes `C:\LabTools\system\ready.txt` last.
5. Publish the stopped VM.

### Traffic separation (required)
RDP uses the management NIC. **Everything else uses the Wi-Fi or wired dongle.** Three independent layers:

| Layer | What it does | Where |
| :--- | :--- | :--- |
| DHCP | Management NIC gets an address but no gateway and no DNS | spec 0003 |
| Windows | Management NIC refuses default routes, has metric 9000, no IPv6, no DNS registration. RDP is allowed only there, only from `10.250.0.2` | `Set-LabNetwork.ps1` |
| Hypervisor | NIC ACL allows only RDP from `mgmt`. A student who adds a gateway by hand still gets nowhere | spec 0006 |

RDP needs no gateway because `mgmt` is on the same subnet. With the dongle down, the client has no Internet at all. That is correct.

### OPNsense (`opnsense-golden`)
1. Launch `images:freebsd/15.1` as a VM with `security.secureboot=false`. Install the FreeBSD Incus agent.
2. Run `opnsense-bootstrap -y -f -r 26.7`. It reboots by itself; wait for it to return.
3. **Second phase:** install `os-frr` and `os-freeradius`. Do not install `os-qemu-guest-agent`; Incus does not use it.
4. Apply `golden/opnsense/shaper-packet-loss.patch` with `patch -p1 -d /usr/local/opnsense`. Fail the build on any reject. This adds **Packet loss (%)** next to **Delay (ms)** in Firewall > Shaper > Pipes.
5. Install a `config.xml` with `vtnet0` as the management interface (static IP is set per pod in spec 0007), the API key and the admin user. The stock file has placeholder interfaces and waits at a console prompt.
6. Never update OPNsense in place. An update removes the patch. Change `release` and rebuild.

### Linux (`linux-golden`)
Copy `images:ubuntu/24.04/cloud`.

### Caching
Publish as `<name>-<hash>`. The hash covers every input: ISO checksum, `files_dir`, credentials, unattend files, scripts, patch, OPNsense release and distrobuilder commit. OpenTofu references the exact alias, so a new image never replaces running VMs unless `--full-rebuild --confirm` is given.

## Build plan

1. [ ] Hashing and alias scheme, satisfies **AC-5**
2. [ ] Windows: repack, audit mode provisioning, Sysprep, publish, satisfies **AC-1**, **AC-2**
3. [ ] Windows: `Lab Network` startup task and wired 802.1X service, satisfies **AC-3**, **AC-4**
4. [ ] OPNsense: bootstrap, plugins, patch, starting config, publish, satisfies **AC-1**, **AC-6**
5. [ ] Linux: copy the source image, satisfies **AC-1**

## Consequences

**Positive**:
- Every pod starts from identical, tested images.

**Negative / tradeoffs**:
- The distrobuilder options we need are newer than its last release, so we build from source.
- A new OPNsense release means checking the patch again.
