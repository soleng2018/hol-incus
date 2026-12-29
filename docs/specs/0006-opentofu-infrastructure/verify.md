# Verify: Pod infrastructure · spec 0006

## UI / manual

- [x] On a client with the dongle down, add a default route through `10.250.0.1` and open a web page → fails → AC-4

## Commands

- [x] On every Windows client, read the address of `Lab-Mgmt` → `10.250.<pod>.<octet>/16`, origin `Manual`, no gateway, no DNS → AC-8
- [ ] 3 hours after the last start of a client, open remote desktop from `mgmt` → answers at the same address → AC-8
- [x] (after feature 9) `reset`, then read the address again → unchanged, remote desktop answers → AC-8
- [x] On a client, change the management address by hand, then restart it → the right address is back → AC-8
- [x] From `mgmt`, open TCP 3389 on clients in pod 1 and pod 2 → opens (this control proves the listeners work) → AC-1
- [x] From a pod 1 client, open TCP 3389 on a pod 2 client. Do not use ping, Windows drops it anyway → blocked → AC-2
- [x] From any pod VM, open TCP 8443 on `10.250.0.1` and the host IP → blocked → AC-3
- [x] `apply` twice, then again after editing one `usb-<client>` profile by hand, as the watchdog will → zero changes each time → AC-5
- [x] Add a pod and `apply` → only the new pod is created → AC-6
- [x] From OPNsense, ping the Nile side of each uplink → all answer → AC-7

## Acceptance-criteria coverage

AC-1 command · AC-2 command · AC-3 command · AC-4 manual · AC-5 command · AC-6 command · AC-7 command · AC-8 command

## Also run now

These steps from earlier features were waiting for this one. Tick them in their own `verify.md`.

- spec 0004, AC-3
- spec 0004, AC-5
- spec 0005, AC-5
