# shellcheck shell=bash
# Shared by host-setup.sh and push.sh. Runs on the machine that has access to the server.
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
CONFIG="${LAB_CONFIG:-$ROOT/lab-config.yaml}"
MGMT=mgmt
DRY=0
die() { echo "Error: $*" >&2; exit 1; }
for t in incus jq python3 tar; do command -v "$t" >/dev/null || die "missing tool: $t"; done
[ -n "${LAB_REMOTE:-}" ] || die "set LAB_REMOTE to the Incus remote of your server, for example: export LAB_REMOTE=labserver"
R="${LAB_REMOTE%:}:"
[ -f "$CONFIG" ] || die "$CONFIG not found. Copy lab-config.yaml.example and fill it in"
[ -z "$(find "$CONFIG" -perm /077)" ] || die "$CONFIG is readable by other users. Run: chmod 600 $CONFIG"
CFG="$(python3 -c 'import json, sys, yaml; print(json.dumps(yaml.safe_load(open(sys.argv[1]))))' "$CONFIG")"
cfg() { local v; v="$(jq -er "$1" <<<"$CFG")" || die "missing setting in lab-config.yaml: $1"
  [[ "$v" != *REPLACE* ]] || die "still a placeholder in lab-config.yaml: $1"; echo "$v"; }
# Shows a change, and makes it unless this is a dry run.
run() { if [ "$DRY" = 1 ]; then echo "  would run: $*"; else "$@"; fi; }
ok() { echo "ok      $*"; }
change() { echo "change  $*"; }
