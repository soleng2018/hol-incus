# 0012. Automatic tests on a fresh install: rationale

## Context

The lab was built on a small development server with two pods. It will move to a bigger one with more pods. Most checks so far were run by hand or with helper scripts that are not in this repository. One pod alone was ready about 85 seconds after a reset, and two together took about 130. Nobody knows the time for ten. It matters most when a whole class ends at the same moment.

## Options considered

### Option 1: Built into `labctl`

A `selftest` command on `mgmt`, started by a line in the config.

**Pros**: One entry point, runs without a person, has access to everything it must test

**Cons**: Test code ships with the tool

### Option 2: pytest with the `lab` marker

Real server tests in `tests/`, started from a developer's computer.

**Pros**: Usual tool, good reports

**Cons**: `mgmt` has only system packages and no pytest, so a fresh install could not test itself

### Option 3: More scripts in `validation/`

**Pros**: Same style as the validation gate

**Cons**: Shell scripts would have to repeat what `labctl` already knows about pods, resets and secrets

## Rationale

You asked for a line in the config, so the tool that reads the config must do the work. `labctl` already has the reset, the readiness check and the connections to the firewall and the VMs.

The series starts by itself only when there were no pods before. It resets pods, so it must never surprise a student.

All pods are reset 3 times, because one run could be lucky. The 6 minute limit is the one that the reset hook already uses.

## References

**Project sources**: `verify.md` of specs 0005 to 0011 · `docs/01-requirements.md`
