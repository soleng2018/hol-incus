#!/usr/bin/env bash
# Prepares the IncusOS server and creates the mgmt VM (spec 0003). Safe to run again.
#   LAB_REMOTE=labserver bootstrap/host-setup.sh [--dry-run]
. "$(dirname "$0")/common.sh"
case "${1:-}" in --dry-run) DRY=1;; "") ;; *) sed -n 2,3p "$0"; exit 2;; esac

endpoint="$(cfg .incus.endpoint)" pool="$(cfg .incus.storage_pool)"
trunk="$(cfg .incus.trunk_nic)" trunk_mac="$(cfg '.incus.trunk_mac | ascii_downcase')"
net="$(cfg .incus.mgmt_network.name)" subnet="$(cfg .incus.mgmt_network.subnet)" mgmt_ip="$(cfg .incus.mgmt_network.mgmt_vm_ip)"
cpu="$(cfg .mgmt_vm.cpu)" memory="$(cfg .mgmt_vm.memory)" disk="$(cfg .mgmt_vm.disk)"
vlans="$(cfg '[.pods[].uplink_vlans[]] | unique | tostring')"
prefix="${subnet#*/}"
gateway="$(python3 -c 'import ipaddress, sys; print(ipaddress.ip_network(sys.argv[1])[1])' "$subnet")"
base="$(cut -d. -f1-2 <<<"$gateway")"
[ "$prefix" = 16 ] || die "mgmt_network.subnet must be a /16: pod addresses are <a>.<b>.<pod>.<octet>"
mac0=02:4c:42:00:00:00 mac1=02:4c:42:00:00:01

# 1. Host
incus query "${R}/os/1.0" >/dev/null 2>&1 || die "$LAB_REMOTE is not IncusOS or cannot be reached"
incus query "${R}/os/1.0/system/security" | jq -e .state.secure_boot_enabled >/dev/null || die "Secure Boot is off"
ok "IncusOS with Secure Boot"
if [ "$(incus storage get "$R$pool" volume.zfs.remove_snapshots)" = true ]; then ok "storage pool $pool"
else change "pool $pool: volume.zfs.remove_snapshots=true"; run incus storage set "$R$pool" volume.zfs.remove_snapshots=true; fi

# 2. Trunk
before="$(incus query "${R}/os/1.0/system/network" | jq -S .config)"
host="$(python3 -c 'import sys, urllib.parse; print(urllib.parse.urlparse(sys.argv[1]).hostname)' "$endpoint")"
mgmt_nic="$(incus query "${R}/os/1.0/system/network" | jq -r --arg h "$host" '.state.interfaces | to_entries[] | select((.value.addresses // []) | index($h)) | .key')"
[ -n "$mgmt_nic" ] || die "no server port holds $host, the address in incus.endpoint"
jq -e --arg n "$mgmt_nic" --arg m "$trunk_mac" '.interfaces[] | select(.name==$n) | (.hwaddr | ascii_downcase) != $m' <<<"$before" >/dev/null || die "trunk_mac is the management port"
after="$(jq -S --arg n "$mgmt_nic" --arg t "$trunk" --arg m "$trunk_mac" --argjson v "$vlans" '
  .interfaces |= (map(if .name==$n then .roles = ((.roles // []) + ["management","cluster"] | unique_by(.) | sort_by(. != "management")) else . end)
    | if any(.[]; .name==$t) then . else . + [{name: $t}] end
    | map(if .name==$t then . + {hwaddr: $m, roles: ["instances"], required_for_online: "no", vlan_tags: $v} else . end))' <<<"$before")"
if [ "$before" = "$after" ]; then ok "trunk $trunk with VLANs $vlans"
else
  change "server network, with a 5 minute automatic undo:"; diff <(echo "$before") <(echo "$after") || true
  if [ "$DRY" = 0 ]; then
    [ "${LAB_YES:-}" = 1 ] || { read -rp "Apply this network change? [y/N] " a; [ "$a" = y ] || die "stopped, nothing changed on the network"; }
    f="$(mktemp)"; trap 'rm -f "$f"' EXIT
    jq '{config: (. + {confirmation_timeout: "5m"})}' <<<"$after" > "$f"
    incus query -X PUT --data-file "$f" "${R}/os/1.0/system/network"
    sleep 5; incus query "${R}/1.0" >/dev/null || die "server not reachable. The change undoes itself in 5 minutes"
    incus admin os system network confirm "$R" 2>/dev/null
  fi
fi

# 3. Management network. DHCP clients get an address, but no gateway and no DNS.
# Without dns.mode=none, VMs with the same name in two pods could not run at the same time.
want=(dns.mode=none ipv4.address="$gateway/$prefix" ipv4.nat=true ipv6.address=none
  ipv4.dhcp.ranges="$base.255.1-$base.255.250" raw.dnsmasq=$'dhcp-option=3\ndhcp-option=6')
if ! incus network show "$R$net" >/dev/null 2>&1; then
  change "create network $net ($subnet)"; run incus network create "$R$net" "${want[@]}"
else
  same=1; for kv in "${want[@]}"; do [ "$(incus network get "$R$net" "${kv%%=*}")" = "${kv#*=}" ] || same=0; done
  if [ $same = 1 ]; then ok "network $net"; else change "network $net settings"; run incus network set "$R$net" "${want[@]}"; fi
fi

# 4. mgmt VM. eth0: Internet and the Incus API. eth1: static address on the management network.
if incus config show "$R$MGMT" >/dev/null 2>&1; then
  ok "VM $MGMT exists"
  [ "$(incus list "$R" -f json | jq -r --arg n $MGMT '.[] | select(.name==$n) | .status')" = Running ] || { change "start $MGMT"; run incus start "$R$MGMT"; }
else
  change "create VM $MGMT ($cpu CPUs, $memory, $disk disk)"
  netcfg="$(cat <<Y
version: 2
ethernets:
  eth0: {match: {macaddress: "$mac0"}, set-name: eth0, dhcp4: true}
  eth1: {match: {macaddress: "$mac1"}, set-name: eth1, addresses: ["$mgmt_ip/$prefix"], link-local: []}
Y
)"
  run incus init images:ubuntu/26.04/cloud "$R$MGMT" --vm --no-profiles -s "$pool" \
    -c limits.cpu="$cpu" -c limits.memory="$memory" -c boot.autostart=true -c boot.autostart.priority=100 \
    -c cloud-init.user-data="$(cat "$ROOT/bootstrap/mgmt-cloud-init.yaml")" -c cloud-init.network-config="$netcfg" </dev/null
  run incus config device override "$R$MGMT" root size="$disk" 2>/dev/null || run incus config device set "$R$MGMT" root size="$disk"
  run incus config device add "$R$MGMT" eth0 nic network=incusbr0 hwaddr=$mac0
  run incus config device add "$R$MGMT" eth1 nic network="$net" hwaddr=$mac1
  run incus start "$R$MGMT"
fi
[ "$DRY" = 0 ] || { echo "Dry run: nothing changed. Trust for $MGMT is set up once the VM runs."; exit 0; }

m() { incus exec "$R$MGMT" -- "$@" </dev/null; }
echo "Waiting for $MGMT to finish its own setup (about 5 to 10 minutes the first time)..."
for n in $(seq 1 60); do m true 2>/dev/null && break; [ "$n" -lt 60 ] || die "$MGMT did not start"; sleep 3; done
m cloud-init status --wait >/dev/null || die "setup failed inside $MGMT. See: incus exec $R$MGMT -- tail -30 /var/log/lab-bootstrap.log"
ok "$MGMT is set up"

# 6. Trust. mgmt gets its own certificate with full control of the server.
if m incus query lab:/1.0 2>/dev/null | jq -e '.auth == "trusted"' >/dev/null 2>&1; then ok "$MGMT controls the server"
else
  change "trust $MGMT on the server"
  m test -f /root/.config/incus/client.crt || m incus remote generate-certificate
  crt="$(mktemp)"; trap 'rm -f "$crt"' EXIT
  m cat /root/.config/incus/client.crt > "$crt"
  incus config trust add-certificate "$R" "$crt" --name $MGMT
  m incus remote remove lab >/dev/null 2>&1 || true
  m incus remote add lab "$endpoint" --accept-certificate >/dev/null
  # The certificate mgmt accepted must be the one this machine already trusts.
  want_fp="$(incus query "${R}/1.0" | jq -r .environment.certificate_fingerprint)"
  got_fp="$(m openssl x509 -in /root/.config/incus/servercerts/lab.crt -noout -fingerprint -sha256 | cut -d= -f2 | tr -d : | tr 'A-F' 'a-f')"
  [ "$want_fp" = "$got_fp" ] || { m incus remote remove lab; die "$MGMT saw a different server certificate"; }
  m incus remote switch lab
fi
echo "Done."
