# Verify: USB dongle watchdog · spec 0008

## UI / manual

- [x] Replug pod 1's hub → all clients back within 90 s, no reboots, other pods untouched → AC-1
- [x] Swap two dongles between ports → each returns to its own client → AC-2
- [ ] Reboot the host (ask first) → every client has its own MAC → AC-3
- [x] Replug the wired dongle → 802.1X signs in again → AC-6
- [x] Unplug the trunk adapter, replug one Wi-Fi dongle, wait 60 s, then return the trunk → nothing is attached while the trunk is away, the trunk is never in a `usb-<client>` profile, the client recovers afterwards → AC-7

## Commands

- [x] `./labctl usb list` after unplugging one dongle for 10 minutes → `missing`, one log line, the rest healthy → AC-4
- [ ] (after feature 9) Replug during `reset` → the reset completes, then the binding is repaired → AC-5

## Acceptance-criteria coverage

AC-1 manual · AC-2 manual · AC-3 manual · AC-4 command · AC-5 command · AC-6 manual · AC-7 manual
