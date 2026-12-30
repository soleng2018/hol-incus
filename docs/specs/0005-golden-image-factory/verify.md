# Verify: Golden image factory · spec 0005

## UI / manual

- [x] Boot two Windows clones → different names and SIDs, CA trusted, `C:\LabTools` present, RDP listening → AC-2
- [x] Attach a wired dongle and open its adapter properties → Authentication tab present → AC-4
- [x] On two clones, open the lab user's personal certificates and search the disk for `.pfx` → one certificate with a private key per `client_cert` user, none of them under trusted roots, no `.pfx` left → AC-7
- [x] Edit a pipe as the admin user → Delay and Packet loss visible without advanced mode → AC-6
- [ ] In a remote desktop session on each pod's wired client, open **Wired sign in** → no administrator question. `employee` and `contractor` each get an address of their own segment. A wrong password and `bob` are refused with a reason → AC-9
- [ ] In the same window choose **Certificate** → `employee` and `contractor` each get an address of their own segment, and RADIUS logs that user. A certificate from another CA is refused → AC-9
- [x] Restart a wired client after a sign in → it connects again by itself → AC-9
- [ ] After a reset, open **Wired sign in** again → the shortcut is there and no login is saved → AC-9
- [ ] Open **Wired sign in** on a new clone after its first start → `ready.txt` is written, and the window opens in the remote desktop session → AC-9
- [x] Open **Wired sign in** on a Wi-Fi client → it says that no wired adapter was found → AC-9

## Commands

- [x] `Test-LabNetwork.ps1` on every pod client → PASS, and it fails after DHCP is switched on by hand → AC-8
- [x] Run `V70`, where one clone has a lab MAC and one does not → the first is static, the second uses DHCP, both pass → AC-8
- [x] Sign in with a wrong password that contains `&<>"` → refused with a reason, not with an error about the file → AC-9
- [ ] Set `tls_certs.ca_cert` to an intermediate certificate, then to a file with two certificates → `apply` stops and says why → AC-9
- [x] After a sign in, search `C:\LabTools`, the temporary folders and the logs for the typed password → not found → AC-9
- [x] Build all images with nobody at the console → completes → AC-1
- [x] `Test-LabNetwork.ps1` on two clones without dongles → PASS, no route to `8.8.8.8` → AC-3
- [x] (after feature 6) Change the RDP password, then `apply --dry-run` → a new image is reported, running VMs are not replaced → AC-5
- [x] `dnctl pipe show` after setting loss 2 → shows `plr 0.02` → AC-6
- [x] `V70` on the new image → both clones answer ping → AC-10
- [x] (after feature 6) From `mgmt`, ping a pod's client on its management address → no answer, while its remote desktop port answers (control) → AC-10

## Acceptance-criteria coverage

AC-1 command · AC-2 manual · AC-3 command · AC-4 manual · AC-5 command · AC-6 manual · AC-7 manual · AC-8 command · AC-9 manual and command · AC-10 command

## Also run now

These steps from earlier features were waiting for this one. Tick them in their own `verify.md`.

- spec 0002, AC-7
