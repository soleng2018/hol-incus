# 0012. Automatic tests on a fresh install

**Date**: 2026-12-30
**Status**: In Progress

## Summary

One line in `lab-config.yaml` makes `labctl` test the whole lab by itself after a fresh install. Nobody has to be present. It includes a reset of all pods at the same moment, which shows whether a bigger server is fast enough for a full class. Tests that need hands, a person or missing hardware are listed as NOT RUN, never as passed.

## Requirements

Covers REQ-17 in `docs/01-requirements.md`.

**User stories**:
- As the lab owner, I want a new server to prove itself so that I find problems before students do.

**Acceptance criteria**:
- **AC-1**: With `self_test.after_fresh_install: true`, an `apply` that starts on a server without pods runs the whole series at its end, with no question and no extra command.
- **AC-2**: An `apply` on a lab that already has pods never starts the series, also when it adds a pod.
- **AC-3**: `./labctl selftest --confirm` runs the same series by hand. Without `--confirm` it changes nothing and says that every pod will be reset.
- **AC-4**: Every test ends as PASS, FAIL or NOT RUN. NOT RUN always has a reason. A FAIL shows what was expected and what was found.
- **AC-5**: Every "blocked" result has a control in the same run that reaches the same target from an allowed place. If the control fails, the result is FAIL.
- **AC-6**: All pods are reset at the same moment, 3 times. Each pod is ready within 6 minutes every time. The report shows each pod's time beside the time of one pod alone.
- **AC-7**: A failed test does not stop the others. At the end every pod is back in `golden`, also after a failure.
- **AC-8**: The report has no password, token or key in it.
- **AC-9**: The series never reboots the server, never changes host networking, and touches only USB devices listed in `usb_macs`.

## Decision

**Chosen option**: Option 1: Built into `labctl`

A `selftest` command in `labctl`, started by `apply` when the config line asks for it.

## Rationale

See [rationale.md](rationale.md).

## Feature design

### The config line

```yaml
self_test:
  after_fresh_install: true               # Tests the whole lab after the first apply on an empty server. Resets every pod several times
```

Without the section, nothing runs. `labctl` refuses settings that it does not know, so this line is added to both example files together with the code (build plan, step 1).

### Data model

| File on `mgmt` | Holds |
|---|---|
| `/var/lib/labctl/selftest/pending` | Exists from the start of a fresh `apply` until its series ends. An `apply` that broke off half way still runs the series next time |
| `/var/lib/labctl/selftest/<time>.md` | The report for people |
| `/var/lib/labctl/selftest/<time>.json` | The same results for programs: test, pod, result, reason, seconds |

### API surface

`./labctl selftest [--confirm] [--list]`. `--list` prints the tests below and what each needs, and changes nothing. Exit code `0`: no FAIL. `5`: at least one FAIL. `apply` returns the same code when it ran the series, and says that the pods themselves were built.

### The tests

**Group A. Always run**

| ID | Test | Passes when | Comes from |
|---|---|---|---|
| A1 | Plan the configuration again | No changes | 0006 AC-5 |
| A2 | Look at every VM and its snapshots | All run, each has one `golden` | 0009 AC-1 |
| A3 | Compare all Windows clients | Different names and SIDs, `Test-LabNetwork.ps1` passes, right static address | 0005 AC-2, AC-3, AC-8 |
| A4 | Open remote desktop on every client from `mgmt` | All answer | 0006 AC-1 |
| A5 | From one client per pod, open TCP 3389 on a client of another pod | Blocked. Control: A4. Needs 2 pods | 0006 AC-2 |
| A6 | From one VM per pod, open TCP 8443 on the server | Blocked. Control: `mgmt` reaches it | 0006 AC-3 |
| A7 | Compare each client's dongle with `usb_macs`, and look for the trunk in every USB profile | Every client has its own, the trunk is in none | 0008 AC-1, AC-7 |
| A8 | Detach one client's dongle in software | The watchdog returns it within 90 s | 0008 AC-1, software only |
| A9 | As `student`, open the allowed firewall pages, then one outside the list | Allowed ones open, the other is refused | 0007 AC-8, pages only |
| A10 | Leave a file, a firewall rule and delay in one pod, then reset it | All gone, restarted within 60 s. Its time to ready is the baseline for A13 | 0009 AC-1 |
| A11 | Send steady traffic in another pod during A10 | No loss. Needs 2 pods | 0009 AC-3 |
| A12 | Detach a dongle in software at the start of a reset, with the pod already locked | The reset completes, then the dongle returns | 0008 AC-5, software only |
| A13 | **Reset all pods at the same moment, 3 times** | Every pod is ready within 6 minutes each time. Reports the slowest pod, and the CPU load and free memory of the server | 0009 AC-7 |
| A14 | Read addresses and open remote desktop after A13 | Same addresses, all answer | 0006 AC-8 |
| A15 | Search the process list, the journal and the report for every secret in the config | None found | 0010 AC-3 |

**Group B. Needs the Nile switches online and set up in the Nile Portal**

| ID | Test | Passes when | Comes from |
|---|---|---|---|
| B1 | Read OSPF neighbours and routes on the firewall | `Full` on every uplink, equal next hops | 0007 AC-1, firewall side |
| B2 | Take a DHCP lease with each uplink as the only one up | Works every time | 0007 AC-3 |
| B3 | Take one uplink down on the firewall during a 100 flow test | Recovers within the dead interval, other uplinks carry flows | 0007 AC-2 |
| B4 | On the wired client, sign in as `employee` and `contractor`, by password and by certificate, twice each | Right segment every time | 0007 AC-4, AC-13, AC-14, wired half |
| B5 | On the wired client, use a wrong password, then `bob` | Both refused. Control: B4 | 0007 AC-4, AC-5, wired half |
| B6 | From the wired client, open a web page by name, then reach an address in another lab subnet | The page opens, the other is dropped and is in the firewall's log | 0007 AC-15, partly |
| B7 | 500 pings to `8.8.8.8` at 10% loss, then without | 6 to 14%, then no ping lost inside the firewall, counted on both sides of it. At least 475 of the 500 must reach it. Pings lost elsewhere are reported, not failed (decided by the user on 2026-12-31) | 0007 AC-7 |
| B8 | Ping `8.8.8.8` before and during 100 ms delay | About 100 ms more | 0007 AC-6, partly |

**Group C. Needs Wi-Fi from a Nile access point**

| ID | Test | Passes when | Comes from |
|---|---|---|---|
| C1 | B4 and B5 on a Wi-Fi client | Same results | 0007 AC-4, AC-5, AC-13, AC-14 |
| C2 | Two clients of one pod in `192.168.19.0/24`: ping and TCP both ways, then with the allow rule, then after a reset | Blocked, open, blocked | 0007 AC-15, AC-16 |
| C3 | Ping between two clients before and during 100 ms delay | About 200 ms more, by the fastest of 60 pings, because Wi-Fi itself adds 0 to 300 ms to each | 0007 AC-6 |
| C4 | Two clients on `192.168.18.0/24` | The first gets `.11`, the second gets no address | 0007 AC-11, 0009 AC-6 |

**Group D. Needs the `cloudflare` or `reset_hook` section**

| ID | Test | Passes when | Comes from |
|---|---|---|---|
| D1 | Open every published address without signing in | Always the sign in page. Control: A4 | 0010 AC-3 |
| D2 | Compare the Cloudflare settings with the account | No changes | 0010 AC-8 |
| D3 | Send the test vector, an unsigned call, an unknown domain and the same delivery twice | The answers in spec 0011. One reset | 0011 AC-1, AC-3, AC-4. Written with feature 11 |

**Always listed as NOT RUN: needs a person**

| What | Why |
|---|---|
| Unplug and move dongles, unplug the trunk | Needs hands at the server. A8 and A12 only imitate it |
| Reboot the server | `mgmt` runs on it, so the series would end itself. It also needs your yes |
| Click through **Wired sign in** in a remote desktop session | The scripted sign in does not prove the window |
| Follow the whole student lab guide | A person must judge it |
| Sign in through Cloudflare, copy files, WARP refused | Needs real accounts and devices |
| Pod stays online in the Nile Portal | Read by eye in the portal |
| Loss of a whole Nile switch | Needs hands at the switch |
| Remote desktop after 3 hours | Too long for an install. Run it once by hand |

**Value sourcing**:

| Action | Value produced or used | Source |
|---|---|---|
| Start | Fresh install | No instance in any project of this lab when `apply` begins |
| A13 | Limit of 6 minutes | The same limit as `reset --by` (`RESET_MINUTES`) |
| A13 | Time to ready | The same readiness check as `reset` (spec 0009, step 5) |
| A13 | CPU load and free memory | The Incus API of the server |
| Group B | Is Nile online | OSPF `Full` on at least one uplink of the pod |
| B4, B5 | Is the wired port cabled | Link state of the wired dongle inside Windows |
| B4, C1 | Expected segment | The DHCP scope that the Nile Portal gives that segment. Read from the lease: `employee` and `contractor` must get two different scopes of `dhcp.subnets`, always the same one per user |
| Group C | Name of the Wi-Fi network | `wifi_ssid` of the pod in `lab-config.yaml`. Without it, group C is NOT RUN |
| Group C | Is there Wi-Fi | The first sign in gets an answer from the network. A scan is not possible: Windows refuses it without the location permission |
| C4 | Which user reaches the subnet with one address | The user that ended there in B4 or C1. None: NOT RUN |
| Logins | Passwords, certificates | `lab-config.yaml` and the secrets that `labctl` made |

**Key invariants**:
- The series starts by itself only on pods that no student has used.
- Before any of our pods is touched, `labctl` holds the same locks as a normal reset, so an `apply` never runs in between.
- A test that cannot run is NOT RUN. It is never skipped in silence.

**Security model**: Only root on `mgmt` can run it. Passwords go to VMs over standard input, never on a command line. The config line is your yes for detaching and returning the lab's own dongles during the series. Everything else in the safety rules of `AGENTS.md` still needs a yes each time.

**Critical test scenarios**: every step in [verify.md](verify.md), each tagged with its AC.

### Rules for the series

1. **Order:** A1 to A9, then B, C and D, then A10 to A15. C2 resets its pod itself, so it comes last in group C. Resets come last because they clean up after the others.
2. **Pods:** tests of one pod run in all pods at the same time where they do not share anything. A10 to A13 run alone, so that nothing disturbs the times.
3. **Every test has a time limit.** Reaching it is a FAIL.
4. **The report starts with the answer:** how many passed, failed and did not run, then the failures, then the times of A13, then the rest.
5. **The first test waits for the VMs:** `apply` restarts a client to save its clean state. The series waits, up to 10 minutes, until each pod is ready and the Incus agent of each client answers. Then it starts in any case.
6. **The report is evidence, not a tick.** A person still ticks `verify.md`. A test marked "partly", "wired half", "firewall side" or "software only" never ticks the whole step.
7. **If A13 is too slow:** the fallback is to start the pods in small groups. That is a change to spec 0009, made only if the measured times ask for it.

## Build plan

1. [x] The config line in the schema and both example files, `selftest --list`, the fresh install check and the report, satisfies **AC-1**, **AC-2**, **AC-3**, **AC-4**
2. [x] One pod, group A without the resets, satisfies **AC-4**, **AC-5**, **AC-9**
3. [x] Resets, with all pods at once, and the final clean up, satisfies **AC-6**, **AC-7**
4. [x] Group B, with the sign in scripts moved into this repository, satisfies **AC-4**, **AC-5**, **AC-8**
5. [x] Group D. D3 needs the `reset_hook` section, satisfies **AC-4**, **AC-5**
6. [x] Group C. A pod without `wifi_ssid` reports NOT RUN. C4 also needs a Nile segment on `192.168.18.0/24` and a user for it, satisfies **AC-4**

## Consequences

**Positive**:
- Moving to a bigger server ends with a report instead of a day of manual checks.
- The time for a full class is measured, not guessed.

**Negative / tradeoffs**:
- The first `apply` takes longer.
- The series must be kept up to date when the lab changes.

## Follow-up

- [ ] Run it on the production server with all pods, and write the times of A13 into spec 0009.
- [ ] `/sync` adds `selftest` to the commands in `AGENTS.md` once it is built.
