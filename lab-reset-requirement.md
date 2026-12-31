# Requirement: reset the lab when a reservation ends

For the HOL reservations app (`soleng2018/reservations`). Input for `/scope`, then `/architect`.

## The need

When a lab ends, the app resets the Nile Portal. The lab itself, meaning the pod's firewall and its Windows clients, keeps whatever the learner changed: firewall rules, delay and packet loss settings, files on the desktop.

The new lab runs on an IncusOS server that can restore a pod to a clean state in a few minutes. The app must tell that server when a lab has ended, find out whether the reset worked, and email the owner if it did not.

**Done when:** a lab ends, at its booked time or early, and with no one involved its pod is clean before the next learner is let in, or the owner has an email saying why it is not.

## What the app does today

| Today | Where |
|---|---|
| Resets the Nile Portal after every lab, starting 5 minutes after the end | feature 24, spec 0023 |
| Emails the abort address when that reset fails | features 24 and 25 |
| Sends a signed call to an outside address when a running lab is cancelled or moved, if a `CLEANUP` API key is saved | feature 23, spec 0021, `server/jobs/cleanup-hook.ts` |
| Keeps 30 minutes free after each lab, and lets the next learner in 5 minutes early | features 22 and 27 |

The existing call is a good base, but it has five gaps:
1. It does not fire when a lab ends at its booked time.
2. It cannot pass Cloudflare Access.
3. It fires for every testbed, including those not on the new server.
4. It does not say how much time is left before the next learner.
5. It learns only that the call was accepted, never whether the reset worked.

**This reverses an earlier decision.** On 2026-10-27 you closed "fire at the booked end" as not needed, because the app resets the portal itself. That note is in feature 23 and in spec 0021's follow up list. Both need an amendment. The reason is new: the portal reset cannot restore virtual machines.

## Requirements

### When to reset
- **R1.** A reset is requested when a lab ends at its booked time, is cancelled while running, or is moved while running. "Running" includes the 5 minutes of early access, as in spec 0029.
- **R2.** The request goes out 5 to 6 minutes after the end, at the same moment as the Nile Portal reset starts. This holds for early ends too.
- **R3.** Each ended lab leads to exactly one reset, even after a worker restart or a retry.
- **R4.** Cancelling or moving a lab that has not started requests nothing.
- **R5.** If the worker was down when a lab ended, it catches up, for labs that ended in the last 24 hours. Labs that ended before the feature was switched on for that testbed are never reset.

### Which testbeds
- **R6.** Each testbed has a **Lab reset** switch, off by default. Only testbeds with it on are reset. This allows moving testbeds to the new server one at a time.
- **R7.** The switch needs a testbed Domain, because the domain is how the lab server finds the pod.

### Never reset under a learner
- **R8.** Just before sending, the app checks the next booking on that testbed. If a lab is running, or the next learner is let in within 10 minutes, it sends nothing and treats this as a failed reset (reason: no time).
- **R9.** The request says when the next learner is let in (`resetBy`), or `null` if nothing is booked. The lab server refuses to start with under 6 minutes left. If `resetBy` is `null`, or more than 20 minutes after it accepted the request, it counts with those 20 minutes instead.

### Know the result
- **R10.** After the request is accepted, the app asks for the state about once a minute until it is final: `done`, `failed` or `skipped`.
- **R11.** If there is no final state 22 minutes after acceptance, or by `resetBy` if that is earlier, the reset counts as failed (reason: no answer). Two failed tries take a little over 20 minutes. If the reset also had to wait before it started, its answer can come later still, and then "no answer" is right.
- **R12.** A reset that failed, was skipped, got no answer or could not be sent sends one email to the admin: the abort address already set on the Nile Portal Reset page. It names the testbed, the time the lab ended, the reason in plain words, and when the next learner is let in. A successful reset sends nothing.
- **R13.** If no abort address is saved, the failure is still recorded, and the console says that no email could be sent.
- **R14.** The admin can see recent lab resets: testbed, lab end time, state, reason and duration. The Recent resets page for the portal is the natural home.

### Reaching the lab server
- **R15.** The lab server sits behind Cloudflare Access. The app gets in with a **Cloudflare service token**, not an Authentik sign in. It sends the token's two headers on every call.
- **R16.** Every call is also signed, as the existing hook does. Cloudflare decides who may reach the server. The signature lets the server check for itself that the app sent the message and that nothing was changed.
- **R17.** The admin saves four values in the console: the address, the token's Client ID, the token's Client Secret and the signing secret (at least 16 characters).
- **R18.** Both secrets follow the existing API key rules: encrypted, never shown again, never in a log, an email, an audit row or an error. The address is masked, as today.
- **R19.** A **Check connection** button calls `/health`, which resets nothing. It tells apart: working, refused by Cloudflare, wrong signing secret, and not reachable.
- **R20.** A redirect or a `403` means Cloudflare refused the token, most often because it expired or was revoked. The reason in the email says so. Redirects are never followed.

### Do no harm
- **R21.** Learners see no change. A slow or broken lab server never delays or blocks a booking, a cancel or a move.
- **R22.** The Nile Portal reset keeps its own timing and result. Neither reset waits for the other, and one failing does not stop the other.
- **R23.** A failed lab reset does not block the next booking. The owner decides what to do after the email.

## Timeline

Example with a lab that ends at 12:00 and the next one booked at 12:30.

| Time | What happens |
|---|---|
| 12:00 | The learner loses access |
| 12:05 | The Nile Portal reset starts, as today |
| 12:05 to 12:06 | The app asks the lab server to reset the pod, with `resetBy` 12:25 |
| about 12:08 | The pod is ready. The app reads `done` |
| 12:15 | Last moment the app may send a reset request (R8) |
| 12:19 | Last moment the lab server will start one (R9) |
| 12:25 | The next learner is let in |

The firewall restarts during a pod reset, so that pod's Nile switches lose the internet for a few minutes. The portal reset runs in the Nile cloud at the same time and should not need the switches. Check this once on a real testbed.

## The lab server's API

This contract is fixed. The lab server is built to the same one (spec 0011 in the IncusOS lab repo). The saved address is `https://<host>/resets`.

| Call | Purpose | Answers |
|---|---|---|
| `POST /resets` | Ask for a reset | `202` accepted · `200` this delivery was seen before, nothing new starts · `404` no pod has this domain · `401` bad signature or time · `400` the message is not valid · `411` no `Content-Length` · `413` over 16 KB · `500` not saved |
| `GET /resets/<delivery id>` | Ask for the state | `200` with the state · `404` unknown delivery · `401` |
| `GET /health` | Check the connection | `200` and `{"ok":true}` · `401` |

Network errors, timeouts, `408`, `429` and `5xx` are retried. Any other answer is final. The app waits at most 5 seconds for an answer.

**Headers on every call**

| Header | Value |
|---|---|
| `CF-Access-Client-Id` | The service token's Client ID |
| `CF-Access-Client-Secret` | The service token's Client Secret |
| `X-HOL-Timestamp` | Unix seconds, fresh on every try. The server refuses more than 5 minutes off |
| `X-HOL-Signature` | `sha256=` plus the hex HMAC SHA256 under the signing secret |

The signed text is `<timestamp>.<raw body>` for `POST`, as today, and `<timestamp>.<path>` for `GET`, for example `1799085600./health`.

`POST` also sends `X-HOL-Event` and `X-HOL-Delivery`, as today. The delivery id stays the same on every retry.

**Request body.** This is today's body plus `resetBy`, and the new event `booking.ended`:

```json
{
  "event": "booking.ended",
  "deliveryId": "11111111-1111-4111-8111-111111111111",
  "occurredAt": "2027-01-04T18:00:00.000Z",
  "booking": {
    "id": "22222222-2222-4222-8222-222222222222",
    "startsAt": "2027-01-04T16:00:00.000Z",
    "endsAt": "2027-01-04T18:00:00.000Z"
  },
  "testbed": {
    "id": "33333333-3333-4333-8333-333333333333",
    "name": "Workshop 1",
    "domain": "nileworkshop-1.com"
  },
  "resetBy": "2027-01-04T18:25:00.000Z"
}
```

`event` is `booking.ended`, `booking.ended_early` or `booking.moved`. No learner name or email is ever sent.

**State reply**, for `POST` and for the state call:

```json
{
  "deliveryId": "11111111-1111-4111-8111-111111111111",
  "state": "failed",
  "reason": "not_ready",
  "startedAt": "2027-01-04T18:06:00.000Z",
  "finishedAt": "2027-01-04T18:17:00.000Z"
}
```

- `state`: `waiting`, `running`, `done`, `failed`, `skipped`. The last three are final. The two times are `null` until they happen.
- `reason`: `null`, `not_ready` (the pod did not come back), `no_time` (too close to the next learner) or `error`. `skipped` means that the pod was not touched. After `failed` it may be switched off, so it needs a reset by hand.

**Test values for the signature.** Secret `example-signing-secret`, timestamp `1799085600`:

| Signed text after the timestamp and dot | Signature |
|---|---|
| The body above on one line, with no spaces outside the values | `sha256=ebfb2d064017fb4c6e75eb8a5fc93215b031b639141cacc9122ac007d148a25e` |
| `/resets/11111111-1111-4111-8111-111111111111` | `sha256=d2808171f7cf1b8fbbae0f62fbae1f655bfe64a83b35d7251f6964423b84977f` |
| `/health` | `sha256=51ab849f618e2c144223fb880317823567212fdca159dceda1ffdf3ae10a8bc7` |

## Setup in Cloudflare (owner, once)

1. Create a service token named `hol-reservations`. Copy the Client Secret at once, because it is shown only once. Note its expiry date: resets stop when it expires.
2. The lab project creates the Access application for the lab server's host name. Its only policy has the action **Service Auth** and includes only this token.
3. Do not use the **Bypass** action. It would remove Cloudflare's check for everyone.

## Decisions already made

- One lab server for all testbeds, so one address and one set of secrets.
- Failures are reported by the app, by email, to the existing abort address. No Slack, Teams or n8n.
- The app asks for the state. The lab server never calls the app.
- The snapshot restore belongs to the lab server. The app does not know how it works.

## For `/architect` to decide

- Extend the `CLEANUP` key and its job, or build a new key type and retire the old one. The old behaviour, a call for every testbed, must not remain beside the new one.
- Where the state of a lab reset is stored. The portal reset has a run table that may be a model.
- How the 24 hour catch up in R5 fits the current rule that drops a call after 30 minutes (spec 0021 AC-12). R8 gives the protection that rule was there for.
- Whether Recent resets shows both kinds in one list or in two.

## How to check it

1. Book a short lab on a testbed with the switch on, leave a file and a firewall rule, let it end. The pod is clean, and the admin page shows `done`.
2. Do the same with a cancel, then with a move.
3. End a lab on a testbed with the switch off. Nothing is sent.
4. Book the next lab so that it opens in under 10 minutes. Nothing is sent, and one email arrives.
5. Stop the lab server and let a lab end. One email arrives, and bookings still work.
6. Revoke the service token and run Check connection. It says that Cloudflare refused the token.
7. Make a reset fail on the lab server. One email arrives with the reason.
8. In each case, the Nile Portal reset runs as before.

Steps 1 to 5 and 7 can be built and tested against a small fake server first, so the app does not have to wait for the lab.

## Out of scope, for later

- A **Reset lab now** button for the admin.
- Holding back the next booking after a failed reset.
- Sending the reset result to a chat tool.
