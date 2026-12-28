#!/usr/bin/env bash
# Copies this repository and lab-config.yaml to /opt/lab on the mgmt VM (spec 0003). Safe to run again.
#   LAB_REMOTE=labserver bootstrap/push.sh [--dry-run] [--assets]
#   --assets also copies the large folders isos/, windows-assets/ and certs/
. "$(dirname "$0")/common.sh"
assets=0
for a in "$@"; do case "$a" in --dry-run) DRY=1;; --assets) assets=1;; *) sed -n 2,4p "$0"; exit 2;; esac; done
cd "$ROOT"
tmp="$(mktemp -d)"; trap 'rm -rf "$tmp"' EXIT
# What git tracks or would track, so ignored files, .git and secrets never go along.
git ls-files -z --cached --others --exclude-standard -- . ':!.claude' > "$tmp/files"
echo "$(tr -cd '\0' < "$tmp/files" | wc -c) files and lab-config.yaml to $MGMT:/opt/lab"
if [ "$DRY" = 1 ]; then tr '\0' '\n' < "$tmp/files" | sed 's/^/  /'; exit 0; fi
tar --null -T "$tmp/files" --owner=0 --group=0 -czf "$tmp/lab.tgz"
incus file push -q "$tmp/lab.tgz" "$R$MGMT/root/lab.tgz"
incus exec "$R$MGMT" -- sh -ec '
  rm -rf /opt/lab.new; mkdir -p /opt/lab /opt/lab.new; tar -xzf /root/lab.tgz -C /opt/lab.new; rm /root/lab.tgz
  rsync -a --delete --exclude=/lab-config.yaml --exclude=/isos --exclude=/windows-assets --exclude=/certs --exclude=.terraform /opt/lab.new/ /opt/lab/
  rm -rf /opt/lab.new' </dev/null
incus file push -q --mode 0600 --uid 0 --gid 0 "$CONFIG" "$R$MGMT/opt/lab/lab-config.yaml"
if [ $assets = 1 ]; then
  for d in isos windows-assets certs; do if [ -d "$d" ]; then incus file push -r "$d" "$R$MGMT/opt/lab/"; fi; done
fi
echo "Done."
