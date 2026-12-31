# 01 - Requirements & Constraints

## 1. Lab Overview
Migrate a multi-pod networking hands-on lab (Nile NSB switches, RF-chamber APs, USB dongles) from Ubuntu/Docker (`hol` + `docker-clients`) to **IncusOS**, all VMs, managed by **OpenTofu + Python** behind one `./labctl` CLI.

## 2. Hard Requirements
| ID | Requirement |
| :--- | :--- |
| **REQ-01** | IncusOS host with Secure Boot, TPM 2.0, ZFS, a management NIC and a separate trunk NIC (both built in on a production server; a USB Ethernet adapter works as the trunk on a small one). |
| **REQ-02** | Every service runs in a VM, in `N` isolated Incus projects. |
| **REQ-03** | All pods use identical internal addresses: uplinks, DHCP service IP `172.16.253.2`, RADIUS service IP `172.16.254.2`, client subnets `192.168.18-20.0/24`. |
| **REQ-04** | One OPNsense VM per pod: 1, 2 or 4 ECMP OSPF uplinks to **one or two** Nile switches, relayed DHCP, RADIUS with Nile segment assignment. |
| **REQ-05** | Any number of `windows` or `linux` clients, `wireless` or `wired`. **Each has its own USB dongle.** macOS is out of scope for v1: no build procedure exists. |
| **REQ-06** | Unattended golden images from an ISO and one `files_dir`. |
| **REQ-07** | Dongles are identified by MAC and re-bound automatically, without rebooting VMs. |
| **REQ-08** | One Cloudflare Tunnel for browser RDP and the OPNsense UI. |
| **REQ-09** | One idempotent CLI for deploy, partial update, dry run and reset. |
| **REQ-10** | **Wired 802.1X works** from a client VM to a Nile switch port. |
| **REQ-11** | A Windows client uses its management NIC only for RDP. All other traffic uses its dongle. |
| **REQ-12** | Students set **delay and packet loss** and add firewall policy in the OPNsense UI. Clients start with Internet, DNS, DHCP and RADIUS only. Traffic between clients, also inside one subnet, is blocked until a student allows it. The firewall arrives preconfigured so each takes a few clicks. |
| **REQ-13** | User `bob` authenticates but gets no segment, as a deliberate failure scenario. |
| **REQ-14** | OPNsense provides the external DHCP. (Nile's own DHCP is a cloud service tunnelled from the switch; this project does not build or test it.) The scope `192.168.18.0/24` holds one address on purpose, so the second client fails. `192.168.19.0/24` is a normal scope. |
| **REQ-15** | OSPF is configured on the firewall only. Nile adopts its timer values. |
| **REQ-16** | When a lab ends in the reservations app, its pod is reset automatically before the next student is let in. |
| **REQ-17** | A fresh install can test itself without a person, including a reset of all pods at the same moment. Tests that need a person are reported as not run. |
