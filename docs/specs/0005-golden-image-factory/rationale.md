# 0005. Golden image factory: rationale

## Context

Students must see real Wi-Fi and wired behaviour, but we reach their desktops over a separate network. Windows happily uses any network that offers a gateway. OPNsense has a delay setting but no packet loss setting.

## Options considered

### Option 1: Sysprep image plus a small OPNsense patch

As described.

**Pros**: Unique clones, loss control in the UI

**Cons**: Patch tied to one release

### Option 2: Clone a configured VM and add loss by script

No Sysprep, no patch.

**Pros**: Less build work

**Cons**: Clones share an identity, and students cannot set loss in the UI

## Rationale

REQ-12 asks for loss in the UI, and shared machine identities cause faults that are hard to trace.

## References

**Project sources**: `docs/01-requirements.md` · `docs/03-resources-and-mcp.md`
