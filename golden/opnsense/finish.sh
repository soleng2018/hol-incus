#!/bin/sh
# Second half of the build, on running OPNsense: plugins, packet loss patch, clean up. Run by labctl (spec 0005).
set -eu
cd "$(dirname "$0")"

pkg install -y os-frr os-freeradius
patch -C -f -p1 -d /usr/local/opnsense < shaper-packet-loss.patch
patch -f -p1 -V none -d /usr/local/opnsense < shaper-packet-loss.patch
[ -z "$(find /usr/local/opnsense -name '*.rej')" ]
/usr/local/etc/rc.d/configd restart
rm -f /var/lib/php/tmp/opnsense_menu_cache.xml /tmp/opnsense_menu_cache.xml

# Each clone must make its own: the web certificate, SSH keys and host identity.
php forget-certificate.php
if grep -q "<cert " /conf/config.xml; then echo "the build certificate is still there" >&2; exit 1; fi
pkg clean -ay
rm -rf /tmp/opnsense-bootstrap /conf/backup/* /etc/hostid /etc/machine-id /usr/local/etc/ssh/ssh_host_* /var/db/dhclient.leases.*
cd /
rm -rf /root/lab-build
