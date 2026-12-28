# Verify: Host and mgmt VM bootstrap · spec 0003

## UI / manual

- [x] Reboot the host (ask first) → management IP and `mgmt` return → AC-5
- [x] Replug the trunk adapter while pinging the management IP → no ping is lost, and `V30` passes again afterwards → AC-6

## Commands

- [x] `incus admin os system security show` and `... storage show` → Secure Boot on, `local` online → AC-1
- [x] `cloud-init status --wait` on `mgmt` → exit 0 → AC-2
- [x] `incus info` on `mgmt` → shows the IncusOS server, no local daemon error → AC-3
- [x] Request DHCP on `mgmt-net` from a test VM → address only, no gateway, no DNS → AC-4

## Acceptance-criteria coverage

AC-1 command · AC-2 command · AC-3 command · AC-4 command · AC-5 manual · AC-6 manual
