# 0011. Reset a pod when a lab ends

**Date**: 2026-12-28
**Status**: In Progress

## Summary

When a lab ends in the reservations app, the app sends a signed message to this lab. Five minutes after the lab ends, at the same time as the app's Nile Portal reset, the pod is reset. It is ready before the next student is let in. The app then asks how the reset went, and emails the lab owner if it failed.

## Requirements

Covers REQ-16 in `docs/01-requirements.md`.

**User stories**:
- As the lab owner, I want pods to reset themselves so that nobody has to be on duty between classes.

**Acceptance criteria**:
- **AC-1**: The test vector verifies. A changed byte, a missing signature or an old timestamp gets `401` and does nothing. A call without the Cloudflare service token never reaches the service.
- **AC-2**: A lab that ends, or is cancelled while running, starts a reset between 5 and 7 minutes after it ends, and has a clean, ready pod within 11.
- **AC-3**: A repeated delivery causes one reset.
- **AC-4**: An unknown domain gets `404` and no reset.
- **AC-5**: With too little time before the next student, no reset starts and the state is `skipped`.
- **AC-6**: A failed reset is tried once more. The state is then `failed`, with a reason the app can read.
- **AC-7**: A waiting job survives a restart of `mgmt`.
- **AC-8**: Two pods can reset at the same time without affecting each other.
- **AC-9**: The app's own Nile Portal reset still completes while the pod resets at the same time.
- **AC-10**: The status call returns the true state while a reset waits, runs and ends.

## Decision

**Chosen option**: Option 1: Signed message from the app

A small signed web service on `mgmt`, behind a Cloudflare service token. It saves the job, answers at once, runs `labctl reset` and reports the state when asked.

## Rationale

See [rationale.md](rationale.md).

## Feature design

**Data model sketch**: One file per delivery in `/var/lib/labctl/reset-jobs/`: pod, `resetBy`, state (`waiting`, `running`, `done`, `failed`, `skipped`), reason, times and attempts.

**API surface**: `POST /resets`, `GET /resets/<delivery id>` and `GET /health`. Answers are listed under Endpoints.

**Value sourcing**:

| Action | Value produced or used | Source |
|---|---|---|
| Verify | Secret | `reset_hook.signing_secret`, the same value as in the reservations app |
| Match | Pod | `testbed.domain` against `pods[].testbed_domain` |
| Schedule | Latest finish | `resetBy` in the message. At most 20 minutes after the message arrived, also if it is later or `null` (nobody is booked) |
| Repeat check | Seen deliveries | `/var/lib/labctl/reset-jobs/<delivery id>.json`, kept 7 days |
| Access | Service token allowed in | `reset_hook.access_service_token_id` |
| Status | State, reason and times | The saved job file |

**Key invariants**:
- Nothing is read from the message before its signature is checked.
- A reset never starts with under 6 minutes left.

**Security model**: Cloudflare Access admits only one service token. The service then checks an HMAC signature and a 5 minute time window. Secrets, tokens and signatures are never logged.

**Critical test scenarios**: every step in [verify.md](verify.md), each tagged with its AC.

### Detailed design

### Flow

```text
Lab ends -> reservations worker (5 min later) -> signed POST -> Cloudflare Tunnel -> reset-hook on mgmt
                                                                                          |
                                                          labctl reset --pod podN  <-------+
```

| Minutes after the lab ends | What happens |
| :--- | :--- |
| 0 to 1 | The app removes the student's access |
| 5 | The app sends the call and starts its own Nile Portal reset, which cleans the Nile tenant. Neither waits for the other |
| 5 to 7 | Pod reset. About 85 seconds for one pod on the development server. The Nile switches lose the Internet while OPNsense restarts, then return |
| 11 | Latest time for a ready pod (AC-2) |
| 25 | The next student is let in |

The app needs its lab reset feature first. Today it sends only early cancels and moves, and it cannot send a Cloudflare service token.

### The call

| Header | Meaning |
| :--- | :--- |
| `CF-Access-Client-Id`, `CF-Access-Client-Secret` | Cloudflare service token. Checked by Cloudflare, not by this service |
| `X-HOL-Event` | `booking.ended`, `booking.ended_early` or `booking.moved`. All three mean "reset" |
| `X-HOL-Delivery` | Unique ID, the same on every retry |
| `X-HOL-Timestamp` | Unix seconds |
| `X-HOL-Signature` | `sha256=` + hex HMAC-SHA256 with the shared secret. `POST`: of `<timestamp>.<raw body>`. `GET`: of `<timestamp>.<path>` |

Test vector. Secret `example-signing-secret`, timestamp `1799085600`, body (one line, no newline at the end):
```json
{"event":"booking.ended","deliveryId":"11111111-1111-4111-8111-111111111111","occurredAt":"2027-01-04T18:00:00.000Z","booking":{"id":"22222222-2222-4222-8222-222222222222","startsAt":"2027-01-04T16:00:00.000Z","endsAt":"2027-01-04T18:00:00.000Z"},"testbed":{"id":"33333333-3333-4333-8333-333333333333","name":"Workshop 1","domain":"nileworkshop-1.com"},"resetBy":"2027-01-04T18:25:00.000Z"}
```
Expected: `sha256=ebfb2d064017fb4c6e75eb8a5fc93215b031b639141cacc9122ac007d148a25e`

Test vector for the status call, same secret and time: `GET /resets/11111111-1111-4111-8111-111111111111` gives `sha256=d2808171f7cf1b8fbbae0f62fbae1f655bfe64a83b35d7251f6964423b84977f`.

### Endpoints
| Call | Answer |
| :--- | :--- |
| `POST /resets` | `202` accepted. `200` the same delivery again, nothing new starts. `404` no pod has this domain. `401` bad signature or time. `400` the message is not valid. `411` no length given. `413` over 16 KB. `500` not saved, send it again |
| `GET /resets/<delivery id>` | `200` with the state. `404` unknown delivery. `401` as above |
| `GET /health` | `200` and `{"ok":true}`. `401` as above. Changes nothing |

`POST` (`200`, `202`) and the status call return the same JSON:
```json
{"deliveryId":"11111111-1111-4111-8111-111111111111","state":"failed","reason":"not_ready","startedAt":"2027-01-04T18:06:00.000Z","finishedAt":"2027-01-04T18:17:00.000Z"}
```
- `state`: `waiting`, `running`, `done`, `failed` or `skipped`. The last three are final.
- `reason`: `null`, or one of `not_ready` (the pod did not come back), `no_time` (too close to the next student) or `error`.

1. **Service `reset-hook`** on `mgmt`: a small Python systemd service on `127.0.0.1:8011`, published as `https://<reset_hook.hostname>`. Bodies up to 16 KB. Anything not listed above gets `404`.
2. **Two locks on the door.** Cloudflare Access lets in only the reservations app's service token, with no Authentik sign in (spec 0010). The service then checks the signature itself, so a mistake in the Cloudflare setup does not open it.
3. **Verify first:** compare the signature in constant time. Refuse a timestamp more than 5 minutes off. Failure: `401`, nothing else happens.
4. **Match the pod** by `testbed.domain` against `pods[].testbed_domain`. The app sends calls only for testbeds that an admin switched on, so an unknown domain is a setup mistake and gets `404`.
5. **Answer at once**, after saving the job to disk. The app gives up after 5 seconds.
6. **Run** `labctl reset --pod podN --by <resetBy>`. Different pods can run together; the same pod never twice at once.
7. **`resetBy`** is when the next student is let in (`null`: nobody booked). The limit is never later than 20 minutes after the message arrived, because somebody may book in the meantime (user's decision, 2026-12-31). If under 6 minutes remain when the job gets its turn, do not start: the state becomes `skipped`, reason `no_time`. A dirty pod is better than a reset under a student. `skipped` always means that the pod was not touched: a reset that was cut off, for example by a restart of `mgmt`, and has no time left becomes `failed`, reason `error`.
8. **Retry once** if the pod is not ready (spec 0009, step 5) and at least 6 minutes remain. Then the state is `failed`.
9. **No alerts from here.** The app reads the state and emails the admin for `failed`, `skipped` and no answer. It must be the app, because this server may be the part that is down. This service only logs.
10. Saved jobs survive a restart of `mgmt`. Never log a secret, a signature or a token.

### Setup order
1. In Cloudflare, create a service token named `hol-reservations` and put its ID in `reset_hook.access_service_token_id`. The token's secret goes only into the reservations app, never into this repository. It lasts one year: resets stop when it expires. After the first `apply`, Cloudflare may still refuse a few correct calls for about two minutes.
2. Set `testbed_domain` for each pod and deploy `reset-hook`. `labctl apply` creates the Access application and its policy.
3. In the app, save the address `https://<reset_hook.hostname>/resets`, the service token and the signing secret. Run its connection check.
4. Switch lab reset on for one testbed, try it, then switch on the rest.

## Build plan

1. [x] Signature check against the test vector, satisfies **AC-1**
2. [x] Save, answer and ignore repeats or unknown domains, satisfies **AC-3**, **AC-4**, **AC-7**
3. [x] Run `labctl reset` with the time limit, satisfies **AC-2**, **AC-5**, **AC-8**
4. [x] Retry, status and health calls, satisfies **AC-5**, **AC-6**, **AC-10**
5. [ ] Publish the host name behind the service token, then turn it on in the app, satisfies **AC-1**, **AC-2**, **AC-9**

## Consequences

**Positive**:
- No manual work between classes.

**Negative / tradeoffs**:
- If `mgmt` is down, the app can only report that it got no answer.
- Needs the lab reset feature in the reservations app.

## Follow-up

- [ ] The lab reset feature in the reservations app is deployed before this is turned on.
