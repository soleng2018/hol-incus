# 0002. Validation gate on the real server: rationale

## Context

Several choices rest on behaviour that documentation does not settle: whether a dongle shows its MAC, whether tagged traffic crosses the IncusOS bridge, and whether relayed DHCP reaches a loopback address. Each one could change the design.

## Options considered

### Option 1: Test on the real server first

Small scripts, run before building.

**Pros**: Finds design faults cheaply

**Cons**: Needs hardware access early

### Option 2: Build, then test

Rely on the final acceptance tests.

**Pros**: Faster start

**Cons**: A fault found late means rebuilding several features

## Rationale

The three open questions affect most later specs, so an early answer is worth more than an early start.

## References

**Project sources**: `docs/05-validation.md` · `docs/03-resources-and-mcp.md`
