# shellcheck shell=bash
# Shared helpers. Every resource these scripts create is named labval-*, in project "labval".
set -euo pipefail
exec </dev/null                              # "incus ... create" reads YAML from stdin and would hang
R="${LAB_REMOTE:+${LAB_REMOTE%:}:}"          # LAB_REMOTE=myserver -> "myserver:"; empty = default remote
PROJ=labval
POOL="${LAB_POOL:-$(incus storage list "$R" -f json | jq -r '.[0].name')}"
CT_IMAGE="${LAB_CT_IMAGE:-images:alpine/edge}"
VM_IMAGE="${LAB_VM_IMAGE:-images:debian/13}"
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
RESULTS="${LAB_RESULTS:-$HERE/RESULTS.md}"
FAILED=0
for t in incus jq; do command -v "$t" >/dev/null || { echo "Missing tool: $t" >&2; exit 2; }; done
[ -f "$RESULTS" ] || printf '# Validation results\n\n| When | Test | Check | Result |\n| :--- | :--- | :--- | :--- |\n' > "$RESULTS"

record() { printf '| %s | %s | %s | %s |\n' "$(date +%FT%T)" "${TEST:?}" "$1" "$2" >> "$RESULTS"; printf '%-5s %s\n' "$2" "$1"; }
pass() { record "$1" PASS; }
skip() { record "$1" SKIP; }
fail() { record "$1" FAIL; FAILED=1; }
check() { local d="$1"; shift; if "$@" >/dev/null 2>&1; then pass "$d"; else fail "$d"; fi; }
check_not() { local d="$1"; shift; if "$@" >/dev/null 2>&1; then fail "$d"; else pass "$d"; fi; }
i() { incus --project "$PROJ" "$@"; }
finish() { [ "$FAILED" = 0 ] || { echo "$TEST: FAILED (see $RESULTS)"; exit 1; }; echo "$TEST: passed"; }

project_up() {
  incus project show "$R$PROJ" >/dev/null 2>&1 || incus project create "$R$PROJ" \
    -c features.images=false -c features.networks=false -c features.profiles=true >/dev/null
}
project_down() {
  local n
  for n in $(incus list "$R" --project "$PROJ" -f json 2>/dev/null | jq -r '.[].name'); do i delete -f "$R$n" >/dev/null 2>&1 || true; done
  for n in $(incus profile list "$R" --project "$PROJ" -f json 2>/dev/null | jq -r '.[].name' | grep '^labval-' || true); do i profile delete "$R$n" >/dev/null 2>&1 || true; done
  incus project delete "$R$PROJ" >/dev/null 2>&1 || true
}
wait_agent() { # instance, seconds
  local n; for n in $(seq 1 $(( $2 / 2 ))); do i exec "$R$1" -- true >/dev/null 2>&1 && return 0; sleep 2; done; return 1
}
