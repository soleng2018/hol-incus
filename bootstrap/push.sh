#!/usr/bin/env bash
# Copies this repository and lab-config.yaml to /opt/lab on the mgmt VM (spec 0003). Safe to run again.
#   LAB_REMOTE=labserver bootstrap/push.sh [--dry-run] [--assets]
#   --assets also copies the large folders isos/, windows-assets/ and certs/
#   --watchdog also switches the USB watchdog on (spec 0008). It attaches dongles by itself from then on
. "$(dirname "$0")/common.sh"
assets=0; watchdog=0
for a in "$@"; do case "$a" in --dry-run) DRY=1;; --assets) assets=1;; --watchdog) watchdog=1;; *) sed -n 2,5p "$0"; exit 2;; esac; done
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
incus exec "$R$MGMT" -- sh -ec '
  cp /opt/lab/bootstrap/systemd/* /etc/systemd/system/; systemctl daemon-reload
  # Only if labctl apply started it. A reset that this cuts off starts again.
  systemctl try-restart reset-hook.service || echo "The reset service does not start. Normal if you removed its section: run labctl apply. Otherwise see journalctl -u reset-hook"
  [ '$watchdog' = 0 ] || systemctl enable -q --now usb-watchdog.timer
  echo "USB watchdog: $(systemctl is-active usb-watchdog.timer || true)"' </dev/null
echo "Done."
