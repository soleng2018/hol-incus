# Verify: Config file and labctl · spec 0004

## UI / manual

None.

## Commands

- [ ] `./labctl validate` on the filled example → passes → AC-1
- [x] `validate` with each bad config: duplicate MAC, VLAN count, 3 uplinks, duplicate octet, overlap, missing `usb_macs`, user with neither `netseg` nor `expect` → own message each, no API writes → AC-2
- [x] `validate` with `trunk_mac` missing, then equal to a client's dongle, then equal to the management NIC → own message each, no API writes → AC-2
- [x] (after feature 6) `apply --dry-run` on an empty server, then on a deployed one → both succeed, nothing changes → AC-3
- [ ] (after feature 9) Two `apply` runs at once, then resets of two pods at once → the second `apply` waits, the resets overlap → AC-4
- [x] (after feature 6) Remove a pod from the config and `apply` → stops, lists VMs, asks for `--confirm` → AC-5

## Acceptance-criteria coverage

AC-1 command · AC-2 command · AC-3 command · AC-4 command · AC-5 command
