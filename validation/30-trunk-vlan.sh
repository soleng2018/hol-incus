#!/usr/bin/env bash
# Do tagged frames pass between an instance and the physical switch?
#   ./30-trunk-vlan.sh PARENT VLAN INSTANCE_CIDR PEER_IP      e.g. enp1s0 101 172.16.250.1/30 172.16.250.2
. "$(dirname "$0")/common.sh"; TEST=V30
[ $# = 4 ] || { sed -n 2,4p "$0"; exit 2; }
parent=$1 vlan=$2 cidr=$3 peer=$4
trap project_down EXIT; project_down; project_up
type="$(incus query "$R/1.0/networks/$parent" | jq -r .type)"
echo "$parent is a $type on this server"
# IncusOS drops VLANs that are not listed on the NIC, so a missing entry would look like a design failure.
if cfg="$(incus query "$R/os/1.0/system/network" 2>/dev/null)" && jq -e '.config' <<<"$cfg" >/dev/null 2>&1; then
  if ! jq -e --arg p "$parent" --argjson v "$vlan" '[.config | (.interfaces // [])[], (.bonds // [])[] | select(.name==$p) | (.vlan_tags // [])[]] | index($v)' <<<"$cfg" >/dev/null; then
    echo "VLAN $vlan is not in vlan_tags of $parent. Add it first (see docs/05-validation.md)." >&2; exit 2; fi; fi
try() { # nictype
  i init "$CT_IMAGE" "${R}v-$1" --no-profiles -s "$POOL" >/dev/null
  i config device add "${R}v-$1" eth0 nic nictype="$1" parent="$parent" vlan="$vlan" >/dev/null
  i start "${R}v-$1" || return 1
  i exec "${R}v-$1" -- ip addr add "$cidr" dev eth0; i exec "${R}v-$1" -- ip link set eth0 up; sleep 3
  local rc=0; i exec "${R}v-$1" -- ping -c 4 -W 2 "$peer" >/dev/null 2>&1 || rc=1
  i delete -f "${R}v-$1"; return $rc; }
if [ "$type" = bridge ]; then
  check "VLAN $vlan passes with nictype=bridged (the design in spec 0006)" try bridged
  if try macvlan >/dev/null 2>&1; then echo "Info: macvlan also passes here"; else echo "Info: macvlan does not pass here, as expected on IncusOS"; fi
else skip "nictype=bridged needs a bridge; $parent is '$type'. Is this the IncusOS trunk NIC?"
  check "VLAN $vlan passes with nictype=macvlan (switch path only)" try macvlan; fi
finish
