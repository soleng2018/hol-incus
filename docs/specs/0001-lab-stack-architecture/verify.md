# Verify: Stack and architecture · spec 0001

## UI / manual

None.

## Commands

- [ ] `./labctl --help`, then `./labctl status` → all five commands listed, then "not built yet" with a non zero exit code → AC-1
- [ ] `ruff check . && pytest && tofu -chdir=tofu init -backend=false && tofu -chdir=tofu validate` → all pass → AC-2
- [ ] Run `./labctl --help` in a clean Ubuntu 24.04 with the bootstrap's Python packages only → works → AC-3
- [ ] `git check-ignore lab-config.yaml certs/x isos/x windows-assets/x tofu/terraform.tfstate validation/RESULTS.md .venv/x` → every path is printed → AC-4

## Acceptance-criteria coverage

AC-1 command · AC-2 command · AC-3 command · AC-4 command
