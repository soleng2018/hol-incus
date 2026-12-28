# Verify: Validation gate · spec 0002

## UI / manual

- [ ] (after feature 5) Follow `V60` in `docs/05-validation.md` → every row passes → AC-7
- [ ] Read the summary given to the user → it separates passed, failed and not run → AC-8

## Commands

- [x] `./00-detect.sh` → every check passes, server is IncusOS → AC-1
- [x] `./10-isolation.sh` → `V10: passed` → AC-2
- [x] `./40-usb-profile-restore.sh` → `V40: passed` → AC-3
- [x] `./30-trunk-vlan.sh <nic> <vlan> <ip/30> <switch ip>` → `V30: passed` → AC-4
- [ ] `./20-usb-identity.sh <bus:dev> [vm] --yes`, once per dongle model → the MAC matches the label or `lab-config.yaml` → AC-5
- [ ] `./50-wired-dot1x.sh <bus:dev> <network> --yes` → `V50: passed` → AC-6

## Acceptance-criteria coverage

AC-1 command · AC-2 command · AC-3 command · AC-4 command · AC-5 command · AC-6 command · AC-7 manual · AC-8 manual
