# 05 - Validating the Design on a Real Server

**Claude Code runs these for you.** They check, on your IncusOS server, the things documentation cannot answer. Each script writes its outcome to `validation/RESULTS.md`, and Claude Code then tells you what passed and what needs a decision.

## Setup: give Claude Code access
Use a Linux machine or WSL that can reach the server on port 8443, with the Incus client and `jq` installed. IncusOS has no shell, so access depends on a trusted client certificate.

**If this machine already manages the server** (its certificate went into the IncusOS image), check with `incus remote list` and use that remote name. If it is not listed:
```bash
incus remote add labserver <server-ip>
```

**If another machine manages the server,** create a token there, then use it here:
```bash
incus config trust add <existing-remote>:claude-code        # on the machine that already has access
incus remote add labserver <server-ip> --token <token>      # on the Claude Code machine
```

**Check:** `incus list labserver:` must work without a password prompt.

This gives Claude Code full control of the server, including existing VMs. To withdraw it, run `incus config trust list labserver:` and `incus config trust remove labserver:<fingerprint>`.

Every script needs the remote name:
```bash
export LAB_REMOTE=labserver
cd validation && ./00-detect.sh
```
Each script removes what it created. If one is interrupted, run it again: it cleans up first.

## The tests

| Test | Question | Needs | Safe on a server in use? |
| :--- | :--- | :--- | :--- |
| **V00** `00-detect.sh` | Is it IncusOS? New enough? Which USB devices exist? | Nothing | Yes, read-only |
| **V10** `10-isolation.sh` | Are pods isolated, with no gateway or DNS on the management NIC? | Internet access for a small image | Yes. Creates bridge `labval-mgmt`, 10.251.0.0/24 |
| **V20** `20-usb-identity.sh` | Can each dongle be identified by MAC and hot-plugged? | The dongles; a Windows VM for Wi-Fi | Only with unused dongles |
| **V30** `30-trunk-vlan.sh` | Do tagged frames reach the switch? | One uplink VLAN in `vlan_tags`, and a peer IP on the switch | Yes, if the test IP is free |
| **V40** `40-usb-profile-restore.sh` | Does a dongle binding survive a reset? | Nothing | Yes |
| **V50** `50-wired-dot1x.sh` | Does wired 802.1X work through a USB Ethernet dongle? | Dongle cabled to a Nile 802.1X port, a test user | Only with an unused dongle |
| **V70** `70-windows-clones.sh` | Do clones of the Windows image differ, come up ready, and have no route out? | The Windows image (spec 0005), 8 GiB free RAM. Run it on `mgmt` | Yes. Uses the project `labbuild` |
| **V60** below | Do packet loss, relayed DHCP and ECMP work on OPNsense? | About 8 GiB free RAM | Yes |

Examples:
```bash
./20-usb-identity.sh                                    # list
./20-usb-identity.sh 1:7 --yes                          # USB Ethernet, temporary Linux VM
./20-usb-identity.sh 1:8 my-windows-vm --yes            # Wi-Fi, existing Windows VM with the driver
./30-trunk-vlan.sh trunk 101 172.16.250.1/30 172.16.250.2
EAP_USER=employee EAP_PASSWORD=nilesecure ./50-wired-dot1x.sh 1:7 incusbr0 --yes
```

**Before V30:** set up the trunk adapter with `incus admin os system network edit labserver:`. Under `config`, add `confirmation_timeout: 5m`, add `roles: [management, cluster]` to the management interface that is already there, and add this to the `interfaces` list:
```yaml
    - name: trunk
      hwaddr: "<trunk_mac>"
      roles: [instances]
      required_for_online: "no"
      vlan_tags: [101]
```
Leave the management interface's addresses and routes alone. Confirm with `incus admin os system network confirm labserver:` if the server is still reachable; otherwise it rolls back by itself. `V30` needs only something that answers on that VLAN, so an address on the distribution switch works before any Nile switch is connected.

**Never attach the trunk adapter to a VM.** Check its MAC in the `V20` listing before running `V20` or `V50`: it can be the same model as a client dongle.

## V60: OPNsense without lab hardware
Build one OPNsense VM by spec 0005, then imitate the Nile side with containers. All names start with `labval-`.

1. Create bridges `labval-up1` to `labval-up4` (`ipv4.address=none ipv6.address=none`) and `labval-seg18`.
2. Connect OPNsense `eth1..eth4` to `up1..up4`. Create two Debian containers, `nile-sw1` (up1, up2) and `nile-sw2` (up3, up4), running FRR OSPF with `172.16.x.2/30`.
3. On `nile-sw1`, add `192.168.18.1/24` on `labval-seg18` and run a DHCP relay to `172.16.253.2`. Add a client container on `labval-seg18`.
4. Configure OPNsense by spec 0007, then check:

| Check | How | Pass |
| :--- | :--- | :--- |
| V60.1 ECMP | `vtysh -c "show ip route 172.16.253.2"` on `nile-sw1` | One route, two next hops |
| V60.2 Relayed DHCP | Request a lease with only up1 active, then only up2 | A lease both times |
| V60.3 Wrong socket type | Repeat V60.2 with Kea set to `raw` | Fails. Confirms why spec 0007 sets `udp`. Set it back |
| V60.4 Loss in the UI | Set 10% on `LAB_IMPAIR`, apply, 500 pings to 8.8.8.8 from the client | 6-14% loss; `dnctl pipe show` lists `plr` |
| V60.5 Delay in the UI | Set 100 ms | About +100 ms to 8.8.8.8 |
| V60.6 Group rule trap | Add a shaper rule on `SWITCH_ECMP` | Its counter stays at zero |
| V60.7 RADIUS | `radtest` as employee, bob and a wrong password | Accept with `Nile-Netseg`, accept without it, reject |
| V60.8 Student policy | Follow Exercise 4 of the lab guide as `student` | Blocked and logged |

## What to do with a failure

| Failed | Consequence | Fallback |
| :--- | :--- | :--- |
| V10 | Pods are not isolated | Update Incus. If still failing, one management bridge per pod, with `mgmt` attached to each |
| V20, no MAC in guest | Watchdog cannot identify this dongle | Add the driver to `files_dir/drivers`, or use another model |
| V20, no hot-plug | Watchdog must reboot the VM | Allow one reboot per re-bind in spec 0008 |
| V30 | Uplinks cannot use the trunk | Check `vlan_tags` and the switch trunk. Check that the `trunk` MAC is right. Otherwise pass a dedicated NIC to each OPNsense VM |
| V50 | Wired 802.1X unproven | Test the same cable and port with a laptop. If the laptop works, try another dongle chipset or PCI passthrough |
| V60.2 | DHCP depends on one uplink | Point the Nile Portal at one uplink address and accept that DHCP stops if that link fails, or enter several addresses if the portal allows it |
| V60.4 | No loss control in the UI | Rebuild the patch for the installed OPNsense release |
