# Lab Guide: Impair and Control Traffic on the Pod Firewall

**You need:** your pod's firewall page (`https://pod<N>-fw.<domain>`), the student login, and the desktop of one Wi-Fi client and the wired client.

**Already set up for you:** routing to the Nile switches, DHCP, RADIUS, Internet access, and a disabled impairment pipe called `LAB_IMPAIR` that covers every uplink.

## Before you start: record a baseline
1. On `win-wired-1`, open **Wired sign in** on the desktop and sign in with a username and password from your instructor, or choose **Certificate (EAP-TLS)** and pick a user. It shows your address, or why you were refused. Your login is kept until you sign in again or the pod is reset.
2. On `win-wifi-1`, open Command Prompt and run `ipconfig`. Note the Wi-Fi address. Do the same on `win-wired-1`.
3. From `win-wifi-1`, run both commands and note the average times:

   ```
   ping -n 20 <address of win-wired-1>
   ping -n 20 8.8.8.8
   ```

## Exercise 1: Add delay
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

## Exercise 2: Add packet loss
1. Edit **LAB_IMPAIR**. Clear **Delay (ms)** and set **Packet loss (%)** to `10`.
2. **Save**, then **Apply**.
3. Run `ping -n 100` to both targets.

| Ping | Expected loss |
| :--- | :--- |
| To 8.8.8.8 | about 10% |
| To the wired client | about 19%, because each ping can be lost in either direction |

Loss is random, so results vary by several points. Use at least 100 pings.

4. Set delay to `50` and loss to `2`, apply, and run your speed test or a video call. Compare it with the baseline.

## Exercise 3: Remove the impairment
Edit **LAB_IMPAIR**, untick **Enabled**, then **Save** and **Apply**. Ping again and confirm you are back at the baseline.

## Exercise 4: Block traffic with a policy
Block one client from reaching the other.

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

3. **Save**, then **Apply**.
4. The running ping may keep working, because the firewall remembers existing connections. Go to **Firewall > Diagnostics > States**, search for the client's address and drop its entries.
5. Open **Firewall > Log Files > Live View** and find your blocked packets.
6. Confirm that `ping 8.8.8.8` still works, then delete the rule and apply.

**Use `SWITCH_ECMP`, not a single uplink.** Traffic can arrive on any uplink. A rule on one would block only some connections.

**Block a whole network:** pick one of the ready-made names such as `NET_SEG19` as the source or destination.

## Exercise 5: Find out why bob has no network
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
| A new rule has no effect | Is the interface `SWITCH_ECMP`? Did you drop the old states? |
| Everything is slow after the exercise | `LAB_IMPAIR` is still enabled |
| Client has no Internet | Its Wi-Fi or wired connection is down. The desktop session uses a separate path and stays up |
| You cannot fix it | Ask the instructor for a pod reset |

**Do not** edit rules whose description starts with `LAB-CORE:`. **Do not** create your own shaper rule on `SWITCH_ECMP`: OPNsense accepts it, but it never matches.
