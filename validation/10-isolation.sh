#!/usr/bin/env bash
# Proves the spec 0006 management network design with four small containers. Needs no lab hardware.
. "$(dirname "$0")/common.sh"; TEST=V10
NET=labval-mgmt; SUB=10.251.0
cleanup() { project_down
  incus network delete "$R$NET" >/dev/null 2>&1 || true
  incus network acl delete "${R}labval-client" >/dev/null 2>&1 || true
  incus network acl delete "${R}labval-fw" >/dev/null 2>&1 || true; }
trap cleanup EXIT; cleanup
if ! incus query "$R/1.0" | jq -e '.api_extensions | index("network_bridge_acl_devices")' >/dev/null; then
  fail "Incus is too old for ACLs on bridged NICs"; finish; fi

incus network create "$R$NET" ipv4.address=$SUB.1/24 ipv4.nat=true ipv6.address=none \
  raw.dnsmasq=$'dhcp-option=3\ndhcp-option=6' >/dev/null    # no gateway and no DNS for DHCP clients
# Clients: only RDP from mgmt. Replies are allowed automatically; everything else is dropped.
incus network acl create "${R}labval-client" >/dev/null
incus network acl rule add "${R}labval-client" ingress action=allow protocol=tcp source=$SUB.2/32 destination_port=3389 >/dev/null
# Firewall: UI from mgmt, Internet out, nothing private. Drop rules win over allow rules.
incus network acl create "${R}labval-fw" >/dev/null
incus network acl rule add "${R}labval-fw" ingress action=allow protocol=tcp source=$SUB.2/32 destination_port=443 >/dev/null
incus network acl rule add "${R}labval-fw" egress action=drop destination=10.0.0.0/8,172.16.0.0/12,192.168.0.0/16 >/dev/null
incus network acl rule add "${R}labval-fw" egress action=allow >/dev/null

project_up
mk() { # name, ip, extra NIC options...
  local n="$1" ip="$2"; shift 2
  i init "$CT_IMAGE" "$R$n" --no-profiles -s "$POOL" >/dev/null
  i config device add "$R$n" eth0 nic network=$NET ipv4.address="$ip" "$@" >/dev/null
  i start "$R$n"; }
SEC="security.port_isolation=true security.mac_filtering=true security.ipv4_filtering=true"
# shellcheck disable=SC2086
{ mk mgmt $SUB.2
  mk c1 $SUB.11 security.acls=labval-client $SEC
  mk c2 $SUB.12 security.acls=labval-client $SEC
  mk fw $SUB.21 security.acls=labval-fw $SEC; }
sleep 8
for n in c1 c2; do i exec "$R$n" -- sh -c 'nohup nc -lk -p 3389 -e echo hi </dev/null >/dev/null 2>&1 &'; done
i exec "${R}mgmt" -- sh -c 'nohup nc -lk -p 8080 -e echo hi </dev/null >/dev/null 2>&1 &'
sleep 1
tcp() { i exec "$R$1" -- nc -w 3 -z "$2" "$3"; }

# Positive controls first: they prove the listeners work, so a later block means the ACL did it.
check "mgmt can reach c1:3389 (control)" tcp mgmt $SUB.11 3389
check "mgmt can reach c2:3389 (control)" tcp mgmt $SUB.12 3389
check "mgmt can reach itself on 8080 (control)" tcp mgmt $SUB.2 8080
check_not "c1 cannot reach c2:3389" tcp c1 $SUB.12 3389
check_not "c1 cannot open connections to mgmt" tcp c1 $SUB.2 8080
check_not "firewall cannot reach c1" tcp fw $SUB.11 3389
if tcp mgmt $SUB.1 8443 >/dev/null 2>&1; then
  check_not "c1 cannot reach the Incus API" tcp c1 $SUB.1 8443
  check_not "firewall cannot reach the Incus API" tcp fw $SUB.1 8443
else skip "Incus API not listening on $SUB.1:8443, nothing to test"; fi
check "c1 got its address by DHCP" i exec "${R}c1" -- sh -c "ip -4 addr show eth0 | grep -q $SUB.11/"
check_not "c1 has a default route" i exec "${R}c1" -- sh -c 'ip route | grep -q ^default'
check_not "c1 received a DNS server" i exec "${R}c1" -- grep -q nameserver /etc/resolv.conf
i exec "${R}fw" -- ip route replace default via $SUB.1
check "firewall reaches the Internet through a static gateway" tcp fw 1.1.1.1 443
i exec "${R}c1" -- ip route replace default via $SUB.1
check_not "c1 cannot reach the Internet even if a student adds a gateway" tcp c1 1.1.1.1 443
finish
