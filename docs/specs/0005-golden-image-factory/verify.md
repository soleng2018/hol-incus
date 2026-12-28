# Verify: Golden image factory · spec 0005

## UI / manual

- [ ] Boot two Windows clones → different names and SIDs, CA trusted, `C:\LabTools` present, RDP listening → AC-2
- [ ] Attach a wired dongle and open its adapter properties → Authentication tab present → AC-4
- [ ] Edit a pipe as the admin user → Delay and Packet loss visible without advanced mode → AC-6

## Commands

- [ ] Build all images with nobody at the console → completes → AC-1
- [ ] `Test-LabNetwork.ps1` on two clones without dongles → PASS, no route to `8.8.8.8` → AC-3
- [ ] (after feature 6) Change the RDP password, then `apply --dry-run` → a new image is reported, running VMs are not replaced → AC-5
- [ ] `dnctl pipe show` after setting loss 2 → shows `plr 0.02` → AC-6

## Acceptance-criteria coverage

AC-1 command · AC-2 manual · AC-3 command · AC-4 manual · AC-5 command · AC-6 manual

## Also run now

These steps from earlier features were waiting for this one. Tick them in their own `verify.md`.

- spec 0002, AC-7
