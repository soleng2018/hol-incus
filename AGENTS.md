# IncusOS Remote Lab

Builds a multi pod Nile networking lab on **IncusOS**, driven by one command, `./labctl`.

**Your access:** the server has no shell and no SSH. Do everything through the `incus` client, including host settings: `incus admin os ...`. Setup steps are in `docs/05-validation.md`.

## Stack

- **Language / Runtime**: Python 3.14 (on `mgmt`: Ubuntu 26.04 system packages only)
- **Infrastructure**: OpenTofu with the `lxc/incus` provider
- **Runs on**: the `mgmt` VM, from `/opt/lab`. Never on the IncusOS host
- Full decision: [docs/specs/0001-lab-stack-architecture/index.md](docs/specs/0001-lab-stack-architecture/index.md)

## Build approach

Tracer Bullet (get one pod working through every layer first, then widen to all pods).

## Commands

```bash
uv sync                             # development tools, pinned in uv.lock. Not used on mgmt
uv run ruff check .
uv run pytest                       # unit tests, no server needed
uv run pytest -m lab                # needs the real server. Ask first
tofu -chdir=tofu validate
cd validation && ./00-detect.sh     # needs LAB_REMOTE
bootstrap/host-setup.sh --dry-run   # prepares the server and mgmt. Needs LAB_REMOTE. A real run asks first
bootstrap/push.sh                   # copies the code to mgmt:/opt/lab. Run after every change
bootstrap/push.sh --watchdog        # also switches the USB watchdog on. It attaches dongles by itself. Ask first
bootstrap/open-firewall.py          # opens pod N's firewall page on https://localhost:844N. Needs LAB_REMOTE
./labctl usb list                   # on mgmt: which client has its own dongle
./labctl usb check --dry-run        # on mgmt: what the watchdog would do
```

## Git

- integration: off

## Order of work

1. `docs/scope/scope.md` is the plan. Read `docs/01` and `docs/02` once before starting.
2. Build feature 1, then run **feature 2, the validation gate**. It checks the design on the user's real server. Its scripts already exist: run them, do not rewrite them. Build nothing else before it.
3. Then one feature at a time, in order. Finish every step in its `verify.md` before the next.
4. A step marked `(after feature N)` needs something built later. Report it as NOT RUN, leave it unticked and move on. Feature N's `verify.md` lists it again under "Also run now". A feature is not `done` until its waiting steps have passed.

## Specs

- Stored in `docs/specs/NNNN-title/`: `index.md` (what to build), `rationale.md` (why), `verify.md` (acceptance checks).
- The specs are finished and agreed. Do not run `/scope`, `/architect` or `/audit` to recreate them. Use `/architect` only to change one.
- Each `verify.md` already exists. Add steps if something is missing. Never replace, remove or loosen one.
- `/check verify` runs `verify.md` against the real lab. `/test` writes pytest files in `tests/`, for our own Python code. A mocked test never counts as a passed `verify.md` step.

## Ask before starting (offer the default each time)
| Question | Default |
| :--- | :--- |
| IncusOS address and Incus remote name? | None. Required |
| Which USB dongles, VLANs and switch ports may tests use? | None. Required |
| One Nile switch or two, and how many uplinks? | One switch, two uplinks |
| Windows and firewall passwords? | Generate, write to `lab-config.yaml`, and say so |
| Windows ISO path, `files_dir`, dongle drivers? | `./isos`, `./windows-assets` |
| RADIUS certificates? | Generate |
| Which subnet maps to which Nile segment? | Keep `SEG18-20` |
| Testbed domain of each pod, hook secret, service token ID? | Skip spec 0011 until supplied |
| Cloudflare IDs and API token? | Skip spec 0010 until supplied |

**Subnets are never asked for or guessed.** The user types them into `lab-config.yaml`: uplinks, DHCP scopes and `nile_infra_subnets`. If one still says `REPLACE`, stop and name the setting.

## Safety on the user's server
- Assume it is in use. Touch only resources this repository creates.
- Before anything that attaches USB devices, changes host networking, reboots the host or deletes VMs: show the exact command and wait for a yes.
- Change host networking only with IncusOS `confirmation_timeout` set.
- These yes rules apply to every skill and command, including `/develop`, `/check verify` and `/test`.
- Never put secrets in tracked files, command output or reports.

## Verify honestly
- Run tests. Do not infer a pass from reading code.
- Every "blocked" check needs a positive control showing that the same target is reachable from an allowed source.
- On a failure: stop, report the output, give the likely cause and the documented fallback. Never weaken a test to make it pass.
- After the validation gate, summarise `validation/RESULTS.md` for the user in plain language: what passed, what failed, what it means for the lab, and what you need from them.
- Report as PASS, FAIL or NOT RUN. Never merge the last two.

## Do not "fix" these
| Looks wrong | Reason |
| :--- | :--- |
| `bob` has no segment | Deliberate failure scenario (REQ-13) |
| `192.168.18.0/24` has one address | Students must see the DHCP failure (REQ-14) |
| OSPF is not configured on Nile | Nile adopts the firewall's values (REQ-15) |
| Management NIC has no gateway | Keeps lab traffic on the dongles (REQ-11) |
| Wired clients are not on the trunk | 802.1X cannot cross a switch (`docs/02`, section 2) |
| Shaper rules are repeated per uplink | A rule on the group never matches (spec 0007) |
| The trunk adapter is not in `usb_macs` | It carries every pod's uplinks and must never go to a VM (spec 0008) |
| USB devices live on profiles | Instance devices are reverted by resets (spec 0008) |
| `mgmt-net` has `dns.mode=none` | Otherwise VMs with the same name in two pods cannot run together (`bootstrap/host-setup.sh`) |
| Kea uses UDP sockets | Raw sockets lose relayed requests to the loopback (spec 0007) |
| RADIUS attribute is `Nile-Netseg` | Name in FreeRADIUS's built-in dictionary (spec 0007) |

## Rules

- Scripts can be run again safely, support `--dry-run`, and check everything before writing.
- One entry point: `./labctl`. Pinned versions only.
