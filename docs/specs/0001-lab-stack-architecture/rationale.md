# 0001. Lab stack and architecture: rationale

## Context

The lab replaces an Ubuntu and Docker setup with virtual machines on IncusOS. IncusOS runs no custom software, so the tools need a VM of their own. The work is partly creating things, and partly tasks that OpenTofu does not do: snapshots, dongle repair and firewall settings.

## Options considered

### Option 1: Python CLI around OpenTofu

OpenTofu creates projects and VMs. Python does the rest and is the only entry point.

**Pros**: Clear plans before changes, one command, few tools

**Cons**: Two tools to understand

### Option 2: Python only

Python calls the Incus API for everything.

**Pros**: One language

**Cons**: We would have to write our own planning and drift detection

### Option 3: Ansible

Playbooks for everything.

**Pros**: Well known

**Cons**: Slow for resets, awkward for a service that runs every 15 seconds, and no plan step that lists deletions

## Rationale

A wrong change can delete a VM during a class, so the plan step matters most, and OpenTofu gives it for free. Resets and dongle repair are ordinary programs, which Python on the system packages handles without extra parts.

## References

**Project sources**: `docs/01-requirements.md` · `docs/02-architecture.md` · `docs/03-resources-and-mcp.md`
