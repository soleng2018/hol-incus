# Lab Guide: Impair and Control Traffic on the Pod Firewall

**You need:** your pod's firewall page (`https://pod<N>-fw.<domain>`), the student login, and the desktop of one Wi-Fi client and the wired client.

**Already set up for you:** routing to the Nile switches, DHCP, RADIUS, Internet access and DNS, and a disabled impairment pipe called `LAB_IMPAIR` that covers every uplink.

**Not allowed yet:** traffic between clients. No rule allows it, so the firewall blocks it. You open it in Exercise 1.

## Before you start: record a baseline
1. On `win-wired-1`, open **Wired sign in** on the desktop and sign in with a username and password from your instructor, or choose **Certificate (EAP-TLS)** and pick a user. It shows your address, or why you were refused. Your login is kept until you sign in again or the pod is reset.
2. On `win-wifi-1`, open Command Prompt and run `ipconfig`. Note the Wi-Fi address. Do the same on `win-wired-1`. For these exercises both must start with `192.168.19.`. If they do not, sign in to both as `employee`. If that does not help, tell your instructor: the Nile segment `Employee` must use this network.
3. From `win-wifi-1`, run both commands:

   ```
   ping -n 20 <address of win-wired-1>
   ping -n 20 8.8.8.8
   ```

   The Internet answers. Note its average time. The other client does **not** answer. That is correct.

   **The first ping to a new address usually shows `Request timed out`.** It is lost before it reaches your firewall, most likely while the Nile network sets up the new connection. It is not a blocked connection and not packet loss. Run the command again and use the second result. If **every** ping times out, the traffic really is blocked.

## Exercise 1: Let clients in one network reach each other
Both clients are in `192.168.19.0/24`, yet they cannot reach each other. Nile sends all client traffic to the firewall, even between two clients in the same network, and no rule allows it.

1. Start a continuous ping on `win-wifi-1`: `ping -t <address of win-wired-1>`. It fails.
2. In the firewall, open **Firewall > Log Files > Live View** and find the blocked packets. The label is **Default deny / state violation rule**: no rule matched, so the firewall blocked them.
3. Go to **Firewall > Rules** and add a rule:

   | Field | Value |
   | :--- | :--- |
   | Interface | `SWITCH_ECMP` |
   | Action | Pass |
   | Direction | in |
   | Protocol | any |
   | Source | `NET_SEG19` |
   | Destination | `NET_SEG19` |
   | Description | `Allow clients inside 192.168.19.0/24` |

4. **Save**, then **Apply**. The ping starts to answer.
5. Run `ping -n 20 <address of win-wired-1>` and note the average time. Together with the Internet ping, this is your baseline.

`NET_SEG19` is a ready made name for `192.168.19.0/24`. Keep this rule: Exercises 2 to 5 need it.

**Question:** Can a client in `192.168.19.0/24` now reach one in `192.168.20.0/24`? Which rule would you need?

## Exercise 2: Add delay
1. In the firewall, go to **Firewall > Shaper > Pipes**.
2. Click the pencil next to **LAB_IMPAIR**.
3. Set **Delay (ms)** to `100`. Leave **Packet loss (%)** empty.
4. Tick **Enabled** and click **Save**.
5. Click **Apply**. Nothing changes until you do.
6. Repeat both pings.

| Ping | Expected change | Why |
| :--- | :--- | :--- |
| Wi-Fi client to wired client | about **+200 ms** | The request and the reply each enter the firewall from the switch |
| Wi-Fi client to 8.8.8.8 | about **+100 ms** | Only the request enters from the switch. The reply arrives from the Internet side |

**Question:** If client-to-client delay rises by only 100 ms, or not at all, what does that tell you about the traffic path?

## Exercise 3: Add packet loss
1. Edit **LAB_IMPAIR**. Clear **Delay (ms)** and set **Packet loss (%)** to `10`.
2. **Save**, then **Apply**.
3. Run `ping -n 100` to both targets.

| Ping | Expected loss |
| :--- | :--- |
| To 8.8.8.8 | about 10% |
| To the wired client | about 19%, because each ping can be lost in either direction |

Loss is random, so results vary by several points. Use at least 100 pings.

4. Set delay to `50` and loss to `2`, apply, and run your speed test or a video call. Compare it with the baseline.

## Exercise 4: Remove the impairment
Edit **LAB_IMPAIR**, untick **Enabled**, then **Save** and **Apply**. Ping again and confirm you are back at the baseline.

## Exercise 5: Block traffic with a policy
Block only ping from one client to the other. Everything else between them stays allowed.

1. Start a continuous ping on `win-wifi-1`: `ping -t <address of win-wired-1>`.
2. Go to **Firewall > Rules** and add a rule:

   | Field | Value |
   | :--- | :--- |
   | Interface | `SWITCH_ECMP` |
   | Action | Block |
   | Direction | in |
   | Protocol | ICMP |
   | Source | address of `win-wifi-1` |
   | Destination | address of `win-wired-1` |
   | Log | ticked |
   | Description | `Block Wi-Fi to wired ping` |

3. **Save**. The new rule is below your allow rule, and the first rule that matches wins, so it would do nothing yet. Tick the new rule, then click **Move rule before this rule** on the allow rule. Click **Apply**.
4. The running ping may keep working, because the firewall remembers existing connections. Go to **Firewall > Diagnostics > States**, search for the client's address and drop its entries.
5. Open **Firewall > Log Files > Live View** and find your blocked packets.
6. Confirm that `ping 8.8.8.8` still works, then delete the rule and apply.

**Use `SWITCH_ECMP`, not a single uplink.** Traffic can arrive on any uplink. A rule on one would block only some connections.

**Block a whole network:** pick one of the ready-made names such as `NET_SEG19` as the source or destination.

## Exercise 6: Find out why bob has no network
1. Connect `win-wifi-1` to the 802.1X SSID as `employee`. Note the address and segment.
2. Disconnect, then connect as `bob` with the correct password.
3. Bob fails. Check the client in the Nile Portal. Was it a wrong password, or something else?

<details><summary>Instructor answer</summary>

RADIUS accepts bob, but its reply does not name a segment (`Nile-Netseg`). When an SSID maps to two or more segments, Nile needs that name and refuses the client without it. `employee` and `contractor` each return one. The fix is to link bob to a segment in **Services > FreeRADIUS**, using the exact, case-sensitive segment name.

</details>

## If something looks wrong

| Symptom | Check |
| :--- | :--- |
| Delay or loss has no effect | Did you click **Apply**? Is the pipe enabled? |
| Clients cannot reach each other | Is the allow rule from Exercise 1 there, enabled and applied? Are both addresses in the network it names? |
| A new rule has no effect | Is the interface `SWITCH_ECMP`? Is it above every other rule of yours that matches the same traffic? Did you drop the old states? |
| Everything is slow after the exercise | `LAB_IMPAIR` is still enabled |
| Client has no Internet | Its Wi-Fi or wired connection is down. The desktop session uses a separate path and stays up |
| You cannot fix it | Ask the instructor for a pod reset |

**Do not** edit rules whose description starts with `LAB-CORE:`. **Do not** create your own shaper rule on `SWITCH_ECMP`: OPNsense accepts it, but it never matches.
