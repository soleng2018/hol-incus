# Verify: Reset when a lab ends · spec 0011

## UI / manual

- [ ] Book a 1 hour lab, leave files and a rule, let it end. Repeat with a cancelled lab → reset starts 5 to 7 minutes after the end, ready within 11, everything gone → AC-2
- [ ] Check the app's Nile Portal reset run, which ran at the same time as the pod reset → completed → AC-9

## Commands

- [ ] Send the test vector, then with one byte changed, then unsigned → signature valid but refused for its old time, then `401`, `401` → AC-1
- [ ] Send the same delivery twice → one reset → AC-3
- [ ] Send an unknown domain → `404`, no reset → AC-4
- [ ] Call `/health` without the service token, then with it but unsigned, then with both → refused by Cloudflare, `401`, `200` → AC-1
- [ ] Ask for the state before, during and after a reset → `waiting` or `running`, then `done` → AC-10
- [ ] Send `resetBy` 3 minutes ahead → no reset, state `skipped`, reason `no_time` → AC-5
- [ ] Stop the pod from becoming ready, then send a message → one retry, then state `failed`, reason `not_ready` → AC-6
- [ ] Restart `mgmt` with a job waiting → the job runs → AC-7
- [ ] Send messages for two pods together → both reset, neither affects the other → AC-8

## Acceptance-criteria coverage

AC-1 command · AC-2 manual · AC-3 command · AC-4 command · AC-5 command · AC-6 command · AC-7 command · AC-8 command · AC-9 manual · AC-10 command
