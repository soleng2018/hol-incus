#!/usr/bin/env bash
# Can each dongle be identified by MAC?
#   ./20-usb-identity.sh                      list dongles and any MAC the host can see (read-only)
#   ./20-usb-identity.sh BUS:DEV [VM] --yes   attach one to a VM and read its MAC from inside
# VM: an existing running VM in the default project, with the dongle's driver and the Incus agent.
#     Use a Windows VM for Wi-Fi dongles. Without one, a temporary Debian VM is used (fine for USB Ethernet).
. "$(dirname "$0")/common.sh"; TEST=V20
addr=""; vm=""; yes=0
for a in "$@"; do case "$a" in --yes) yes=1;; [0-9]*:[0-9]*) addr="$a";; *) vm="$a";; esac; done
res="$(incus query "$R/1.0/resources")"
if [ -z "$addr" ]; then
  echo "BUS:DEV  VID:PID    MAC seen by host   PRODUCT"
  jq -r '(.network.cards // []) as $c | .usb.devices[]? | "\(.bus_address):\(.device_address)" as $a
    | ([$c[] | select(.usb_address==$a) | .ports[]?.address] | join(",")) as $m
    | "\($a)  \(.vendor_id):\(.product_id)  \(if $m=="" then "-" else $m end)  \(.product)"' <<<"$res"
  echo "A dash means the host has no driver or firmware for it, or a VM already owns it."; exit 0; fi
bus=${addr%:*}; dev=${addr#*:}
d="$(jq -c --argjson b "$bus" --argjson d "$dev" '.usb.devices[]? | select(.bus_address==$b and .device_address==$d)' <<<"$res")"
[ -n "$d" ] || { echo "No USB device at $addr" >&2; exit 2; }
if jq -e '[.interfaces[]?.class_id] | any(. == 3 or . == 8 or . == 9)' <<<"$d" >/dev/null; then
  echo "Refusing: $addr is a hub, storage or input device" >&2; exit 2; fi
echo "About to detach from the host and pass through: $(jq -r '.product' <<<"$d") at $addr"
[ "$yes" = 1 ] || { echo "Re-run with --yes to continue. Do not do this to a NIC the server is using."; exit 2; }
p=default; tmp=0
cleanup() { incus --project "$p" config device remove "$R$vm" labval-usb >/dev/null 2>&1 || true
  if [ "$tmp" = 1 ]; then project_down; fi; }
trap cleanup EXIT
if [ -z "$vm" ]; then tmp=1; p=$PROJ; vm=labval-usb; project_down; project_up
  i launch "$VM_IMAGE" "$R$vm" --vm --no-profiles -s "$POOL" >/dev/null; wait_agent "$vm" 180; fi
macs() { incus query "$R/1.0/instances/$vm/state?project=$p" | jq -r '.network // {} | .[] | .hwaddr | select(.!="" and .!=null)' | tr 'A-Z-' 'a-z:' | sort -u; }
before="$(macs)"
incus --project "$p" config device add "$R$vm" labval-usb usb busnum="$bus" devnum="$dev" required=false >/dev/null
pass "Hot-plugged into a running VM without a reboot"
new=""; for _ in $(seq 1 20); do sleep 3; new="$(comm -13 <(echo "$before") <(macs))"; [ -n "$new" ] && break; done
if [ -n "$new" ]; then pass "Guest reports MAC $(echo "$new" | paste -sd, -) for $addr"
else fail "Guest shows no new MAC for $addr (missing driver or firmware in the guest?)"; fi
finish
