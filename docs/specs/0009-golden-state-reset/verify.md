# Verify: Golden state and reset · spec 0009

## UI / manual

- [x] Leave a file, a rule and enabled impairment in pod 1, then `reset --pod pod1` → all gone, under 60 s to restart, time to ready reported → AC-1
- [x] Move a dongle to another port, then reset → Wi-Fi works → AC-2
- [ ] After a reset, connect one client to `192.168.18.0/24` → it gets `.11` → AC-6

## Commands

- [x] Send constant traffic in pod 2 while pod 1 resets → 0% loss → AC-3
- [x] Kill `labctl` between creating `golden-new` and the rename, then run it again → recovers, a valid `golden` exists → AC-4
- [x] Leave a student file, then `apply` a config change → the file is not in the new `golden` → AC-5
- [ ] On the production server with every pod deployed (ask first, it resets them all): `reset --all`, 3 times → every pod ready within 6 minutes each time. Write down the slowest time and the time of one pod alone. Too slow: start the pods in small groups → AC-7

## Acceptance-criteria coverage

AC-1 manual · AC-2 manual · AC-3 command · AC-4 command · AC-5 command · AC-6 manual · AC-7 command

## Also run now

These steps from earlier features were waiting for this one. Tick them in their own `verify.md`.

- spec 0004, AC-4
- spec 0007, AC-10
- spec 0008, AC-5
