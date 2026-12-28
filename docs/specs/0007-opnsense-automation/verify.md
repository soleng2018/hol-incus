# Verify: Student ready firewall · spec 0007

## UI / manual

- [ ] Sign in as `employee` on Wi-Fi, then on the wired port, then with a wrong password → right segment twice, then rejected → AC-4
- [ ] Sign in as `bob` with the right password → RADIUS accepts without a segment, Nile refuses → AC-5
- [ ] Complete the lab guide as `student`, then open a page outside the list → every step works, the page is refused → AC-8
- [ ] Add a block everything rule on `SWITCH_ECMP` → clients blocked, pod stays online in the Nile Portal → AC-9
- [ ] With no leases held, connect two clients to each scope → one lease on `.18`, two on `.19` → AC-11

## Commands

- [ ] OSPF neighbours and routes, with one switch and with two → `Full` everywhere, equal next hops on both sides → AC-1
- [ ] Shut one uplink during a 100 flow test → recovers within the dead interval, other links carry flows → AC-2
- [ ] Take a DHCP lease with each uplink as the only one up → works every time → AC-3
- [ ] Ping before and after 100 ms delay → about +200 ms client to client, +100 ms to `8.8.8.8` → AC-6
- [ ] 500 pings to `8.8.8.8` at 10% loss, then with the pipe disabled → 6 to 14%, then 0% → AC-7
- [ ] (after feature 9) Add 5 users and `apply`, then `reset` → only FreeRADIUS reloads, users still work → AC-10
- [ ] Set timers to 5 s and 20 s and `apply` → `Full` again, nothing changed on Nile → AC-12

## Acceptance-criteria coverage

AC-1 command · AC-2 command · AC-3 command · AC-4 manual · AC-5 manual · AC-6 command · AC-7 command · AC-8 manual · AC-9 manual · AC-10 command · AC-11 manual · AC-12 command
