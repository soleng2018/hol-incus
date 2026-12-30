# Verify: Remote access · spec 0010

## UI / manual

- [x] As a pod 1 student, open a desktop and the firewall page → valid certificate, both logins work, no DNS rebind or HTTP_REFERER error → AC-1
- [x] As the same student, open pod 2 → refused → AC-2
- [x] As a user in no group, open pod 1 → refused → AC-3
- [x] Switch off Wi-Fi inside the lab desktop during the session (not on your own computer) → the desktop stays up → AC-4
- [ ] From a device enrolled in the account's WARP client, with the lab's virtual network selected, connect to a desktop's address on port 3389 → refused. The same desktop opens in the browser (control) → AC-2, AC-3
- [x] As the pod 1 student, change the address in the desktop link to a pod 2 desktop → refused. The instructor opens that desktop (control) → AC-2
- [x] As an instructor, open a desktop and the firewall page of every pod → all open → AC-6
- [ ] With a desktop open, let the reservations system end the student's sign in → the desktop and the firewall page are refused, and signing in again is refused too → AC-2. Write down whether the open desktop closes. If not: it closes with the pod reset
- [x] Copy text and a small file in both directions → both arrive → AC-7

## Commands

- [x] List every Cloudflare object that is not ours before and after `apply`, then after removing a pod → identical → AC-5
- [x] Make a DNS record named like one of ours, without our comment, then `apply` → stops, names it, record unchanged → AC-5
- [x] `apply` twice, then `apply --dry-run` → no Cloudflare changes → AC-8
- [x] Change a group in the config, then `apply --dry-run` → lists that change, Cloudflare is unchanged. Then `apply` → changed → AC-8
- [x] Kill `apply` after each Cloudflare step on a new pod, and open its host names without signing in → never reaches a lab VM. After a full `apply`, a signed in student does (control) → AC-3
- [x] Add a second policy by hand to one of our applications, then `apply` → removed → AC-2, AC-5
- [x] Remove a client, then a pod, from the config and `apply` → their names, applications, routes and targets are gone, all others still work → AC-5
- [x] Change one pod and run `apply --pod` for it → the other pod's pages stay reachable → AC-5
- [x] Change `site`, then `apply` → no object with the old name is left. Set `enabled: false`, then `apply` → nothing of ours is left and `cloudflared` is stopped → AC-5
- [x] `reset` a pod → its firewall page still opens under its host name → AC-1
- [x] Search `ps`, the journal and the output of `apply` for both tokens → not found → AC-3

## Acceptance-criteria coverage

AC-1 manual and command · AC-2 manual and command · AC-3 manual and command · AC-4 manual · AC-5 command · AC-6 manual · AC-7 manual · AC-8 command
