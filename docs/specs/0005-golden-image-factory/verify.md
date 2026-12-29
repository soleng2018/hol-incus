# Verify: Golden image factory · spec 0005

## UI / manual

- [x] Boot two Windows clones → different names and SIDs, CA trusted, `C:\LabTools` present, RDP listening → AC-2
- [x] Attach a wired dongle and open its adapter properties → Authentication tab present → AC-4
- [x] On two clones, open the lab user's personal certificates and search the disk for `.pfx` → one certificate with a private key per `client_cert` user, none of them under trusted roots, no `.pfx` left → AC-7
- [x] Edit a pipe as the admin user → Delay and Packet loss visible without advanced mode → AC-6

## Commands

- [x] `Test-LabNetwork.ps1` on every pod client → PASS, and it fails after DHCP is switched on by hand → AC-8
- [x] Run `V70`, where one clone has a lab MAC and one does not → the first is static, the second uses DHCP, both pass → AC-8
- [x] Build all images with nobody at the console → completes → AC-1
- [x] `Test-LabNetwork.ps1` on two clones without dongles → PASS, no route to `8.8.8.8` → AC-3
- [x] (after feature 6) Change the RDP password, then `apply --dry-run` → a new image is reported, running VMs are not replaced → AC-5
- [x] `dnctl pipe show` after setting loss 2 → shows `plr 0.02` → AC-6

## Acceptance-criteria coverage

AC-1 command · AC-2 manual · AC-3 command · AC-4 manual · AC-5 command · AC-6 manual · AC-7 manual · AC-8 command

## Also run now

These steps from earlier features were waiting for this one. Tick them in their own `verify.md`.

- spec 0002, AC-7
