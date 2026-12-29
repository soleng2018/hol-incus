#!/bin/sh
# Turns a plain FreeBSD VM into OPNsense. Run by labctl inside the build VM (spec 0005).
#   install.sh RELEASE    then the VM reboots into OPNsense
set -eu
cd "$(dirname "$0")"

# opnsense/update has no release for this script, so it is pinned by commit and checksum.
COMMIT=c84dbe08befd3e905255ed709113085bb7bf01b9
SHA256=4084c4e03e82c22045ea6ef45088116eb4eda83192131a3f136e9c3dadf38f9e
fetch -q -o bootstrap.sh "https://raw.githubusercontent.com/opnsense/update/$COMMIT/src/bootstrap/opnsense-bootstrap.sh.in"
[ "$(sha256 -q bootstrap.sh)" = "$SHA256" ] || { echo "bootstrap.sh: wrong checksum" >&2; exit 1; }

# Its reboot is left out, because the starting config must be in place before OPNsense first boots.
sed 's/^\([[:space:]]*\)reboot$/\1echo "Converted to OPNsense."/' bootstrap.sh > convert.sh
[ "$(grep -c 'Converted to OPNsense' convert.sh)" = 2 ] || { echo "bootstrap.sh: no reboot found to leave out" >&2; exit 1; }
sh convert.sh -y -f -r "$1"

mkdir -p /conf
/usr/local/bin/php starting-config.php /usr/local/etc/config.xml.sample secrets.json /conf/config.xml

# OPNsense does not start the services of a plain FreeBSD, so it needs its own hook for the Incus agent.
hook=/usr/local/etc/rc.syshook.d/early/05-incus-agent
printf '#!/bin/sh\n/usr/local/etc/rc.d/incus-agent onestart\n' > "$hook"
chmod 755 "$hook"
