# Verify: Remote access · spec 0010

## UI / manual

- [ ] As a pod 1 student, open a desktop and the firewall page → valid certificate, both logins work, no DNS rebind or HTTP_REFERER error → AC-1
- [ ] As the same student, open pod 2 → refused → AC-2
- [ ] As a user in no group, open pod 1 → refused → AC-3
- [ ] Disconnect the client's Wi-Fi during the session → the desktop stays up → AC-4

## Commands

None. These checks need a real browser session.

## Acceptance-criteria coverage

AC-1 manual · AC-2 manual · AC-3 manual · AC-4 manual
