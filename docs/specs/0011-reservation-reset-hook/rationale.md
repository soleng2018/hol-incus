# 0011. Reset a pod when a lab ends: rationale

## Context

The reservations app knows when a lab ends, but only this server can restore a pod. The app waits at most 5 seconds for an answer, and a reset takes minutes. The app may send a message twice. It cannot sign in through Authentik as a person does.

## Options considered

### Option 1: Signed message from the app

As described.

**Pros**: Starts within a minute, no access to the app's database

**Cons**: A service reachable from the Internet, behind two checks

### Option 2: Check the app on a timer

This server asks which labs ended.

**Pros**: No open service

**Cons**: Needs a new API and credentials in the app

## Rationale

The app already sends signed messages for early endings, so this reuses a tested path. The app also already emails the owner when a Nile Portal reset fails, so it is the right place to report a failed pod reset too.

## References

**Project sources**: `docs/01-requirements.md` · `docs/03-resources-and-mcp.md`
