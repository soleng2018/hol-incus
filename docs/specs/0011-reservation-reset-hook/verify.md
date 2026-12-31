# Verify: Reset when a lab ends · spec 0011

## UI / manual

- [ ] Book a 1 hour lab, leave files and a rule, let it end. Repeat with a cancelled lab → reset starts 5 to 7 minutes after the end, ready within 11, everything gone → AC-2
- [ ] Check the app's Nile Portal reset run, which ran at the same time as the pod reset → completed → AC-9
- [ ] Make a reset fail, and one be skipped → the admin gets one email for each, with the reason → AC-6

## Commands

- [x] Send the test vector, then with one byte changed, then unsigned → signature valid but refused for its old time, then `401`, `401` → AC-1
- [x] Send the same delivery twice → one reset → AC-3
- [x] Send an unknown domain → `404`, no reset → AC-4
- [x] Call `/health` without the service token, then with it but unsigned, then with both → refused by Cloudflare, `401`, `200` → AC-1
- [x] Ask for the state before, during and after a reset → `waiting` or `running`, then `done` → AC-10
- [x] Send `resetBy` 3 minutes ahead → no reset, state `skipped`, reason `no_time` → AC-5
- [x] Send `resetBy` null while the pod is busy → the saved limit is 20 minutes later. Stop the service, move the saved limit into the past as after a long outage, start it → no reset, state `skipped`, reason `no_time` → AC-5
- [x] Restart the service in the middle of a reset, with no time left afterwards → state `failed`, not `skipped` → AC-5, AC-7
- [x] Remove the `reset_hook` section, push, then `labctl apply` → the service is off and stays off → AC-1
- [x] Stop the pod from becoming ready, then send a message → one retry, then state `failed`, reason `not_ready` → AC-6
- [x] Restart `mgmt` with a job waiting → the job runs → AC-7
- [x] Send messages for two pods together → both reset, neither affects the other → AC-8

## Acceptance-criteria coverage

AC-1 command · AC-2 manual · AC-3 command · AC-4 command · AC-5 command · AC-6 command · AC-7 command · AC-8 command · AC-9 manual · AC-10 command
