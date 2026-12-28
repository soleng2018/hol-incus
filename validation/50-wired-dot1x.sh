#!/usr/bin/env bash
# Does wired 802.1X work through a USB Ethernet dongle cabled straight into a Nile switch port?
#   EAP_USER=employee EAP_PASSWORD=... ./50-wired-dot1x.sh BUS:DEV SETUP_NETWORK --yes
# SETUP_NETWORK: a managed network with Internet (for example incusbr0), used only to install wpa_supplicant.
. "$(dirname "$0")/common.sh"; TEST=V50
[ "${3:-}" = --yes ] && [ -n "${EAP_USER:-}" ] && [ -n "${EAP_PASSWORD:-}" ] || { sed -n 2,4p "$0"; exit 2; }
trap project_down EXIT; project_down; project_up; vm=dot1x
i init "$VM_IMAGE" "$R$vm" --vm --no-profiles -s "$POOL" >/dev/null
i config device add "$R$vm" eth0 nic network="$2" >/dev/null; i start "$R$vm"; wait_agent "$vm" 180; sleep 5
i exec "$R$vm" -- sh -c 'apt-get -qq update && DEBIAN_FRONTEND=noninteractive apt-get -qq install -y wpasupplicant isc-dhcp-client' >/dev/null 2>&1
ifs() { i exec "$R$vm" -- ls /sys/class/net | sort; }
before="$(ifs)"; i config device add "$R$vm" lab-usb usb busnum="${1%:*}" devnum="${1#*:}" >/dev/null; sleep 6
nic="$(comm -13 <(echo "$before") <(ifs) | head -1)"
if [ -z "$nic" ]; then fail "Dongle created no network interface in the VM"; finish; fi
printf 'ap_scan=0\nctrl_interface=/run/wpa\nnetwork={\n key_mgmt=IEEE8021X\n eap=PEAP\n identity="%s"\n password="%s"\n phase2="auth=MSCHAPV2"\n eapol_flags=0\n}\n' \
  "$EAP_USER" "$EAP_PASSWORD" | i exec "$R$vm" -- sh -c 'umask 077; cat > /root/wpa.conf'
i exec "$R$vm" -- sh -c "ip link set $nic up; wpa_supplicant -B -Dwired -i$nic -c/root/wpa.conf -f/root/wpa.log"
sleep 20
check "802.1X succeeds on $nic" i exec "$R$vm" -- grep -q CTRL-EVENT-EAP-SUCCESS /root/wpa.log
if [ "$FAILED" = 1 ]; then i exec "$R$vm" -- tail -15 /root/wpa.log; fi
check "Lab DHCP gives an address after authentication" i exec "$R$vm" -- timeout 30 dhclient -1 "$nic"
echo "Note: this test does not validate the RADIUS server certificate. Spec 0007 covers that on Windows."
finish
