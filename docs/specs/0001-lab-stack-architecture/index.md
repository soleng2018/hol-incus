# 0001. Lab stack and architecture

**Date**: 2026-12-28
**Status**: Accepted

## Summary

The lab is run by one Python command called labctl. It uses OpenTofu for the virtual machines and talks to the firewall and Cloudflare through their APIs. This spec fixes the tools and creates an empty project that later features fill in.

## Requirements

Covers REQ-01, REQ-02 and REQ-09 in `docs/01-requirements.md`.

**User stories**:
- As the lab owner, I want few and common tools so that anyone on the team can maintain the lab.

**Acceptance criteria**:
- **AC-1**: `./labctl --help` lists `apply`, `reset`, `status`, `validate` and `usb list`. Each exits with "not built yet" and a non zero code until its feature lands.
- **AC-2**: Lint, unit tests and `tofu validate` pass on the empty project.
- **AC-3**: `labctl` runs on a clean Ubuntu 26.04 with only the packages in `bootstrap/mgmt-cloud-init.yaml`.
- **AC-4**: No secret, state file or image can be committed.

## Decision

**Chosen option**: Option 1: Python CLI around OpenTofu

The topology and data flow are in `docs/02-architecture.md`. Each later spec owns its own details.

## Rationale

See [rationale.md](rationale.md).

## Proposed stack

| Layer | Choice | Reason |
|---|---|---|
| Host | IncusOS | Given. No shell, so everything goes through the API |
| Language | Python 3.14, the Ubuntu 26.04 system version | Already on `mgmt`, no virtual environment to maintain there |
| Python packages | `yaml`, `requests`, `jsonschema`, from Ubuntu | Installed by the bootstrap. No others at run time |
| Infrastructure | OpenTofu with the `lxc/incus` provider | Plans show what will change before it does |
| Firewall | OPNsense 26.7 through its API | Students use its web page |
| Images | distrobuilder at a pinned commit | Repacks Windows for unattended setup |
| Background work | systemd services and timers on `mgmt` | Built in, restarts by itself |
| Access | Cloudflare Tunnel and Access, with Authentik | Already in use |
| State | Files on `mgmt`, live APIs for everything else | No database to run |
| Development tools | pytest and ruff, installed by `uv` on the Claude Code machine only | Never needed on `mgmt`. `uv.lock` pins them, and pins the Python packages to the versions Ubuntu 26.04 ships |

**Where code runs**: Claude Code edits this repository on your machine. `bootstrap/push.sh` (spec 0003) copies it to `/opt/lab` on `mgmt`, and `labctl` always runs there.

**Project layout**:

| Path | Contents |
|---|---|
| `labctl` | Small executable that calls the `lab` package |
| `lab/` | Python package, one module per feature |
| `tofu/` | OpenTofu module. `.terraform.lock.hcl` is committed |
| `units/` | systemd services and timers |
| `bootstrap/`, `golden/`, `validation/` | Already here |
| `tests/` | pytest files. Tests that need the real server carry the marker `lab` and are skipped by default |

**Versions**: at scaffold time, pin the current stable OpenTofu release and the exact `lxc/incus` provider version, and commit the lock file.

## Build plan

1. [x] Create the layout, `pyproject.toml` and the `labctl` command skeleton, satisfies **AC-1**, **AC-3**
2. [x] Add ruff, pytest with the `lab` marker, and an empty valid `tofu/` module, satisfies **AC-2**
3. [x] Check `.gitignore` against every generated and secret file, satisfies **AC-4**

## Consequences

**Positive**:
- Everything on `mgmt` comes from Ubuntu packages or a pinned source.

**Negative / tradeoffs**:
- Code must be pushed to `mgmt` before it can run against the lab.
- Two tools change the lab, OpenTofu and Python, so the border between them must stay clear: OpenTofu creates, Python configures, resets and repairs.
