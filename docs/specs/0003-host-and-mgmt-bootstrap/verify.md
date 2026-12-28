# Verify: Host and mgmt VM bootstrap · spec 0003

## UI / manual

- [ ] Reboot the host (ask first) → management IP and `mgmt` return → AC-5

## Commands

- [ ] `incus admin os system security show` and `... storage show` → Secure Boot on, `local` online → AC-1
- [ ] `cloud-init status --wait` on `mgmt` → exit 0 → AC-2
- [ ] `incus info` on `mgmt` → shows the IncusOS server, no local daemon error → AC-3
- [ ] Request DHCP on `mgmt-net` from a test VM → address only, no gateway, no DNS → AC-4

## Acceptance-criteria coverage

AC-1 command · AC-2 command · AC-3 command · AC-4 command · AC-5 manual
