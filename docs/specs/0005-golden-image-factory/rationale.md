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

### Wired sign in, settled on 2026-12-29

Found on a real pod: in a remote desktop session, the student saw neither the login window nor the question about the certificate. The remote desktop was session 1, and Windows counted session 3 as the screen of the VM.

| Option | Why it was or was not chosen |
|---|---|
| A window of our own (chosen by the user) | Two fields and one button. Students still sign in themselves |
| Only preset the trusted CA | Students still have to save the login deep inside the adapter settings |
| Save a login in the image | No clicks, but students no longer practise signing in |

A trial on one desktop gave the right result for `employee`, `contractor`, `bob` and a wrong password, in 11 to 24 seconds.

EAP-TLS was added the same day, because the lab tests both methods. The trial showed three things:

- With the certificates only in the student's store, Windows reports that the certificate can't be found.
- With the certificates also in the system account's store, `employee` and `contractor` each got their own segment.
- When the named certificate was missing there, Windows used the other one and still reported success. This is why the window compares the identity.

## Rationale

REQ-12 asks for loss in the UI, and shared machine identities cause faults that are hard to trace.

## References

**Project sources**: `docs/01-requirements.md` · `docs/03-resources-and-mcp.md`
