#!/usr/bin/env bash
# Proves spec 0008: a USB address stored on a profile survives a golden restore. Needs no hardware.
. "$(dirname "$0")/common.sh"; TEST=V40
trap project_down EXIT; project_down; project_up
addr() { incus query "$R/1.0/instances/$1?project=$PROJ" | jq -r '.expanded_devices["lab-usb"].devnum'; }
i profile create "${R}labval-usb" >/dev/null
i profile device add "${R}labval-usb" lab-usb usb busnum=250 devnum=5 required=false >/dev/null
i init --empty "${R}p" --no-profiles -s "$POOL" >/dev/null 2>&1; i profile add "${R}p" labval-usb >/dev/null
i init --empty "${R}q" --no-profiles -s "$POOL" >/dev/null 2>&1
i config device add "${R}q" lab-usb usb busnum=250 devnum=5 required=false >/dev/null
for n in p q; do i snapshot create "$R$n" golden; done
i profile device set "${R}labval-usb" lab-usb devnum=99
i config device set "${R}q" lab-usb devnum=99
for n in p q; do i snapshot restore "$R$n" golden; done
check "Address on the profile survives a restore" [ "$(addr p)" = 99 ]
check "Address on the instance is reverted (why v2 breaks)" [ "$(addr q)" = 5 ]
finish
