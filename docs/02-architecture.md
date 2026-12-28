# 02 - System Architecture

## 1. Topology (one IncusOS host, `mgmt` VM, `N` pods)

```text
 Student browser --> Cloudflare Access (Authentik) --> cloudflared on mgmt VM (10.250.0.2)
                                                              |
                             mgmt-net 10.250.0.0/16: RDP and firewall UI only,
                             no gateway, no DNS, no pod-to-pod traffic
                                      |                                   |
                    +-----------------+------------+    +-----------------+-------------+
                    | Windows clients (one pod)    |    | OPNsense VM (same pod)        |
                    | win-wifi-1/2   win-wired-1   |    | DHCP, RADIUS, firewall, NAT   |
                    +----+-----------------+-------+    +--------------+----------------+
               USB Wi-Fi |    USB Ethernet |          tagged uplink VLANs, trunk adapter
                         |                 |                           |
                    RF chamber    cable straight into         distribution switch
                         |        the Nile switch                      | 1, 2 or 4 routed /30 links
                       Nile AP             |                           |
                         +-----------------+------ Nile switch(es) ----+
```

Student traffic path: client dongle -> Nile -> OSPF uplink -> OPNsense -> Internet.

## 2. Why wired clients need their own cable
802.1X frames (EAPOL) go to `01:80:C2:00:00:03`, an address that standard switches and bridges must not forward. The protocol is meant for one cable: authenticating unlocks *that* port. So EAPOL from a VM stops at the first bridge or switch, whether that is the IncusOS bridge or a Cisco switch in between.

Each wired client therefore needs a device wired directly to a Nile port:

| Option | Verdict |
| :--- | :--- |
| **USB Ethernet dongle per client** | **Chosen.** Same handling, reset and watchdog as Wi-Fi dongles; no driver work on the host |
| PCI passthrough of a NIC per client | Works. Use for many wired clients or multi-gigabit tests. One NIC function and IOMMU group per VM |
| Switch feature that tunnels EAPOL | Avoid. Depends on model and software, and still puts several clients behind one Nile port |

The distribution switch stays in the **uplink** path. OSPF, DHCP relay and RADIUS cross it normally.

## 3. Uplinks and service addresses
- **The trunk is its own port.** Host management uses one port. Every uplink VLAN of every pod uses a second one, cabled to the distribution switch, so VLAN changes do not touch management. On a production server both are built in. On a server with one built in port, the trunk is a USB Ethernet adapter. The setup is the same: `trunk_mac` picks the port. All uplinks share that one cable: its speed is the limit for all pods together, and unplugging it takes every uplink down.
- **One switch, two uplinks** or **two switches, two uplinks each**. Every link is its own `/30` and VLAN. OSPF installs all equal-cost paths.
- With several links, no link address is a safe target for DHCP relay and RADIUS: if that link fails, so does the service. OPNsense therefore has two **loopback** addresses, advertised in OSPF as `/32`: `172.16.253.2` for DHCP and `172.16.254.2` for RADIUS. Configure these in the Nile Portal. v2 called them "VIPs"; there is one firewall and no failover.

| Path | Example uplink | OPNsense | Nile |
| :--- | :--- | :--- | :--- |
| 1 | nile-sw1 | 172.16.250.1/30 | 172.16.250.2 |
| 2 | nile-sw1 | 172.16.1.1/30 | 172.16.1.2 |
| 3 (option B) | nile-sw2 | 172.16.251.1/30 | 172.16.251.2 |
| 4 (option B) | nile-sw2 | 172.16.2.1/30 | 172.16.2.2 |

## 4. Hairpinning, state and impairment
- The Nile side sends client-to-client traffic up to OPNsense by policy routing. Rules use **sloppy** state because request and reply can use different uplinks.
- Impairment applies **inbound on each uplink**. A hairpinned ping crosses it twice (request, then reply), so 100 ms of delay adds about **200 ms** to round-trip time. Internet traffic crosses it once and adds about 100 ms.
