# 0007. Student ready OPNsense firewall: rationale

## Context

Students learn by changing a firewall, but the same firewall carries Nile's link to its cloud. OPNsense adds new rules last and stops at the first match, so a student's rule can easily end up having no effect. Traffic can leave and return on different uplinks.

## Options considered

### Option 1: Three rule layers with an empty student layer

Fixed floating rules, student group rules, fixed interface rules.

**Pros**: Student rules always take effect, essentials always pass

**Cons**: Three places to look

### Option 2: One rule list with reserved sequence numbers

Students choose a number in a range.

**Pros**: One place to look

**Cons**: Students must set a hidden field, or their rule does nothing

## Rationale

A rule that silently does nothing teaches the wrong lesson, so the layout must make the easy action the correct one.

The EAP settings come from reading the `os-freeradius` 1.10.3 templates and FreeRADIUS 3.2 (`rlm_eap`) on 2026-12-28. They have not been run on a live firewall yet: AC-13 and AC-14 prove them.

## References

**Project sources**: `docs/02-architecture.md` · `docs/04-lab-guide-firewall.md` · `docs/03-resources-and-mcp.md`
