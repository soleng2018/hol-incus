# Verify: Automatic tests on a fresh install · spec 0012

## UI / manual

- [ ] Read the report → results, failures and reset times are clear without other files. Every test that needs a person is listed as NOT RUN with its reason → AC-4

## Commands

- [x] Remove all pods (ask first), set `after_fresh_install: true`, then `apply` → the series runs by itself and a report exists → AC-1
- [x] Stop `apply` half way through that first install, then run it again → the series still runs, once → AC-1
- [ ] `apply` again, then add a pod and `apply` → no series either time → AC-2
- [ ] `./labctl selftest` without `--confirm` → nothing changes, and it says that every pod will be reset. With `--confirm` → it runs → AC-3
- [ ] Break one thing on purpose (stop DHCP on one firewall), then `selftest --confirm` → FAIL with expected and found, the other tests still run, exit code `5`, all pods end in `golden` → AC-4, AC-7
- [ ] Block remote desktop from `mgmt` to one client, then `selftest --confirm` → A4 fails, and A5 does not report PASS for that target → AC-5
- [ ] Pull the cable of a wired client (ask first), then `selftest --confirm` → B4 and B5 are NOT RUN for that pod, with the reason → AC-4
- [ ] On the production server with every pod deployed: read A13 → 3 rounds, every pod ready within 6 minutes, times shown beside one pod alone → AC-6
- [ ] Search the report and the journal for every secret in the config → not found → AC-8
- [ ] Compare the server's start time, `incus admin os system network show` and the USB devices outside `usb_macs` before and after → identical → AC-9

## Acceptance-criteria coverage

AC-1 command · AC-2 command · AC-3 command · AC-4 manual and command · AC-5 command · AC-6 command · AC-7 command · AC-8 command · AC-9 command
