# 0003. IncusOS host and mgmt VM bootstrap: rationale

## Context

OpenTofu needs a machine to run on, and that machine needs the network OpenTofu would otherwise create. IncusOS has no shell, so nothing can run on the host itself.

## Options considered

### Option 1: Bootstrap `mgmt` and its network by hand once

A short documented step before OpenTofu.

**Pros**: Breaks the circle

**Cons**: Two things live outside OpenTofu

### Option 2: Run OpenTofu from a laptop

No management VM.

**Pros**: Fewer VMs

**Cons**: The watchdog, tunnel and reset service need an always on home

## Rationale

The watchdog, tunnel and reset service need a permanent home, so the VM is needed anyway.

## References

**Project sources**: `docs/01-requirements.md` · `docs/03-resources-and-mcp.md`
