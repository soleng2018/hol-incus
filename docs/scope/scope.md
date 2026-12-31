# Scope: IncusOS remote lab

A networking hands on lab with several identical student pods, each with real Nile switches, Wi-Fi and wired clients and its own firewall. It serves Nile's workshop students and the team that runs the workshops.

**Build approach:** Tracer Bullet (get one pod working through every layer first, then widen to all pods).
**Workflow:** Beta (after develop: check verify, then test). Features marked GA also get a review and documentation, because they face students or the Internet.

_These are recommendations to keep the build orderly. Two things are not optional: the validation gate runs before feature 3, and steps that touch hardware or host networking need your yes (see `AGENTS.md`)._

## At a glance

| # | Feature | Phase | Status |
|---|---------|-------|--------|
| 1 | Stack and architecture | Foundation | done |
| 2 | Validation gate | Foundation | in-progress |
| 3 | Host and mgmt VM bootstrap | Foundation | done |
| 4 | Config file and labctl | Foundation | in-progress |
| 5 | Golden image factory | Slice 1 | in-progress |
| 6 | Pod infrastructure | Slice 1 | in-progress |
| 7 | Student ready firewall | Slice 1 | in-progress |
| 8 | USB dongle watchdog | Slice 2 | in-progress |
| 9 | Golden state and reset | Slice 2 | in-progress |
| 10 | Remote access | Slice 3 | in-progress |
| 11 | Reset when a lab ends | Slice 3 | in-progress |
| 12 | Automatic tests on a fresh install | Slice 4 | in-progress |

## Foundations

### 1. Stack and architecture · done
Fix the tools and create an empty project that runs.
**Done when:** `./labctl --help` works, and lint, tests and `tofu validate` pass.
- [x] Decide the stack (spec): `/architect stack and architecture`
- [x] Build it: `/develop stack and architecture`
   - [x] Layout and command skeleton (AC-1, AC-3)
   - [x] Lint, tests, empty OpenTofu module, ignore rules (AC-2, AC-4)
- [x] Verify it: `/check verify stack and architecture`
Spec [0001](../specs/0001-lab-stack-architecture/index.md) · code in `labctl`, `lab/`, `tofu/`, `tests/`

### 2. Validation gate · in-progress
Before any lab feature is built, a set of small scripts checks the ideas this lab depends on against your real IncusOS server.
**Done when:** every check passes, or you have approved a fallback, and you have a plain summary of the results.
- [x] Design it (spec): `/architect validation gate`
- [ ] Build it: `/develop validation gate`
   - [x] Checks that need no hardware (AC-1..3)
   - [ ] Trunk and dongle checks, each after your yes (AC-4..6)
   - [x] OPNsense checks, after feature 5 (AC-7)
   - [ ] Summary of results (AC-8)
- [ ] Verify it: `/check verify validation gate`
Spec [0002](../specs/0002-validation-gate/index.md) · code in `validation/`

### 3. Host and mgmt VM bootstrap · done
This prepares the IncusOS server and creates one management VM called mgmt.
**Done when:** `mgmt` controls the server and returns by itself after a host reboot.
- [x] Design it (spec): `/architect host and mgmt vm bootstrap`
- [x] Build it: `/develop host and mgmt vm bootstrap`
   - [x] Host storage and trunk adapter (AC-1, 6)
   - [x] Management network, `mgmt` VM and trust (AC-2..4)
   - [x] Reboot proof (AC-5)
- [x] Verify it: `/check verify host and mgmt vm bootstrap`
- [ ] Test it: `/test host and mgmt vm bootstrap` (skipped: shell scripts only, checked on the real server)
Spec [0003](../specs/0003-host-and-mgmt-bootstrap/index.md) · code `bootstrap/`

### 4. Config file and labctl · in-progress
One file describes the whole lab, and one command called labctl applies it.
**Done when:** bad settings are refused before anything changes, and deletions need a yes.
- [x] Design it (spec): `/architect config file and labctl`
- [x] Build it: `/develop config file and labctl`
   - [x] Schema and validation rules (AC-1, 2)
   - [x] Commands, dry run and locks (AC-3, 4)
   - [x] Deletion guard (AC-5)
- [ ] Verify it: `/check verify config file and labctl`
- [x] Test it: `/test config file and labctl`
Spec [0004](../specs/0004-config-and-labctl/index.md) · code in `lab/`, tests in `tests/`

## Slice 1: One working pod

### 5. Golden image factory · in-progress
This builds ready made images for Windows, the OPNsense firewall and Linux, with nobody at the keyboard.
**Done when:** all images build unattended, and a Windows clone has no route out without its dongle.
- [x] Design it (spec): `/architect golden image factory`
- [x] Build it: `/develop golden image factory`
   - [x] Image names from input hashes (AC-5)
   - [x] Certificates and Windows image (AC-1..4, 7)
   - [x] OPNsense and Linux images (AC-1, 6)
   - [x] Windows sets its own static management address (AC-8)
   - [x] Wired sign in window for students (AC-9)
- [ ] Verify it: `/check verify golden image factory`
- [ ] Test it: `/test golden image factory`
Spec [0005](../specs/0005-golden-image-factory/index.md) · code in `lab/images.py`, `lab/certs.py`, `golden/`

### 6. Pod infrastructure · in-progress
This creates each student pod: one firewall VM and its client VMs, in their own project.
**Done when:** pods run, cannot reach each other or the server, and a second `apply` changes nothing.
- [x] Design it (spec): `/architect pod infrastructure`
- [x] Build it: `/develop pod infrastructure`
   - [x] Pod 1: project, network rules, firewall VM (AC-2..4, 7)
   - [x] Pod 1: clients and USB profiles (AC-1, 5)
   - [x] All pods (AC-6)
   - [x] Fixed client addresses without DHCP (AC-8)
- [ ] Verify it: `/check verify pod infrastructure`
- [ ] Test it: `/test pod infrastructure`
Spec [0006](../specs/0006-opentofu-infrastructure/index.md) · code in `tofu/`, `lab/tofu.py`

### 7. Student ready firewall · in-progress · GA
Each pod gets a firewall that arrives fully configured.
**Done when:** the student lab guide works from start to finish, and a student cannot take the pod offline.
- [x] Design it (spec): `/architect student ready firewall`
- [ ] Build it: `/develop student ready firewall`
   - [x] Routing and ECMP on pod 1 (AC-1, 2, 12)
   - [x] DHCP and RADIUS (AC-3..5, 11, 13, 14)
   - [x] NAT, rule layers, student account (AC-8, 9)
   - [x] Delay and packet loss (AC-6, 7)
   - [ ] Updates that touch only what changed (AC-10)
- [ ] Verify it: `/check verify student ready firewall`
- [x] Test it: `/test student ready firewall`
- [ ] Review it: `/check review student ready firewall`
- [ ] Document it: `/document student ready firewall`
Spec [0007](../specs/0007-opnsense-automation/index.md) · code (filled by /develop)

## Slice 2: Pods that look after themselves

### 8. USB dongle watchdog · in-progress
Each client VM owns one Wi-Fi or Ethernet dongle.
**Done when:** a replugged, swapped or rebooted dongle returns to its own VM without help.
- [x] Design it (spec): `/architect usb dongle watchdog`
- [x] Build it: `/develop usb dongle watchdog`
   - [x] Detect and report only (AC-4)
   - [x] Rebind, never the trunk (AC-1, 2, 6, 7)
   - [x] Host reboot and locks (AC-3, 5)
- [ ] Verify it: `/check verify usb dongle watchdog`
- [x] Test it: `/test usb dongle watchdog`
Spec [0008](../specs/0008-usb-watchdog/index.md) · code in `lab/usb.py`, `bootstrap/systemd/`

### 9. Golden state and reset · in-progress
Each pod has a saved clean state, taken before any student uses it.
**Done when:** a used pod is clean and ready within minutes, and config changes survive resets.
- [x] Design it (spec): `/architect golden state and reset`
- [x] Build it: `/develop golden state and reset`
   - [x] First clean snapshot (AC-1, 6)
   - [x] Reset (AC-1..3)
   - [x] Safe refresh (AC-4, 5)
- [ ] Verify it: `/check verify golden state and reset`
- [ ] Test it: `/test golden state and reset`
Spec [0009](../specs/0009-golden-state-reset/index.md) · code in `lab/golden.py`

## Slice 3: Remote students

### 10. Remote access · in-progress · GA
Students open their Windows desktop and firewall page in a browser, from anywhere.
**Done when:** a student reaches their own pod from a browser, and no other.
- [x] Design it (spec): `/architect remote access`
- [ ] Build it: `/develop remote access`
   - [x] Settings, and a read only comparison with the account (AC-5, 8)
   - [ ] Pod 1: tunnel, firewall page, desktop (AC-1, 3, 4, 7)
   - [ ] No way around the sign in (AC-2, 3)
   - [ ] All pods, instructors and removal (AC-2, 5, 6, 8)
- [ ] Verify it: `/check verify remote access`
- [ ] Test it: `/test remote access`
- [ ] Review it: `/check review remote access`
- [ ] Document it: `/document remote access`
Spec [0010](../specs/0010-cloudflare-access/index.md) · code in `lab/cloudflare.py`, `lab/opnsense.py`

### 11. Reset when a lab ends · in-progress · GA
When a lab ends in the reservations app, the app sends a signed message to this lab.
**Done when:** a lab that ends in the app leads to a clean pod within 11 minutes, or the app can see that it failed.
- [x] Design it (spec): `/architect reset when a lab ends`
- [ ] Build it: `/develop reset when a lab ends`
   - [x] Verify, match and save messages (AC-1, 3, 4, 7)
   - [x] Run resets, retry and report the state (AC-2, 5, 6, 8, 10)
   - [ ] Service token, then go live with the app (AC-1, 9)
- [ ] Verify it: `/check verify reset when a lab ends`
- [x] Test it: `/test reset when a lab ends`
- [x] Review it: `/check review reset when a lab ends`
- [ ] Document it: `/document reset when a lab ends`
Spec [0011](../specs/0011-reservation-reset-hook/index.md) · code in `lab/hook.py`, `lab/cloudflare.py`, `bootstrap/systemd/reset-hook.service`

## Slice 4: Moving to a bigger server

### 12. Automatic tests on a fresh install · in-progress
One line in the config makes the lab test itself after a fresh install, including a reset of all pods at once.
**Done when:** a new server ends its first install with a report of what passed, failed and did not run.
- [x] Design it (spec): `/architect automatic tests on a fresh install`
- [ ] Build it: `/develop automatic tests on a fresh install`
   - [x] Config line, command and report (AC-1..4)
   - [x] Tests without Nile, and all resets (AC-5..7, 9)
   - [x] Tests with Nile and Cloudflare (AC-4, 5, 8)
- [ ] Verify it: `/check verify automatic tests on a fresh install`
- [ ] Test it: `/test automatic tests on a fresh install`
Spec [0012](../specs/0012-automatic-lab-tests/index.md) · code in `lab/selftest.py`, `lab/labtests.py`

## Deferred
Out of scope for the current build, kept so the plan stays honest.
- **macOS clients**: no build procedure exists · needs a decision

## Legend

- **Next step** is the first unticked box.
- `in-progress` means designed or being built. Nothing is built yet, except the validation scripts.
- Detailed build tasks live in each spec's `## Build plan`. Acceptance checks live in the `verify.md` beside it.
- A feature becomes `done` when you say so.
