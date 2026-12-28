#!/usr/bin/env bash
# Read-only. Shows what kind of server this is and whether it has the features the lab needs.
. "$(dirname "$0")/common.sh"; TEST=V00
info="$(incus query "$R/1.0")"
echo "OS:     $(jq -r '.environment.os_name + " " + .environment.os_version' <<<"$info")"
echo "Incus:  $(jq -r '.environment.server_version' <<<"$info")"
echo "Kernel: $(jq -r '.environment.kernel_version' <<<"$info")"
for e in network_bridge_acl_devices instance_nic_bridged_port_isolation; do
  check "API extension $e" jq -e --arg e "$e" '.api_extensions | index($e)' <<<"$info"
done
check "VM support" jq -e '.environment.driver | test("qemu")' <<<"$info"
if incus query "$R/os/1.0" >/dev/null 2>&1; then pass "Server is IncusOS"; else
  fail "Server is IncusOS (wrong remote? Check LAB_REMOTE)"; fi
res="$(incus query "$R/1.0/resources")"
echo; echo "Memory: $(jq '.memory.total/1073741824|floor' <<<"$res") GiB, CPU threads: $(jq '.cpu.total' <<<"$res")"
echo "USB devices:"; jq -r '.usb.devices[]? | "  \(.bus_address):\(.device_address)  \(.vendor_id):\(.product_id)  \(.product)"' <<<"$res"
finish
