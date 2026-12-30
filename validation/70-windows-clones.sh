#!/usr/bin/env bash
# Are clones of the Windows image separate, ready and without a route out? (spec 0005: AC-2, AC-3, AC-7, AC-8, AC-9, AC-10)
#   ./70-windows-clones.sh IMAGE_ALIAS [--keep]    makes two temporary clones without dongles, on the management network
#   --keep leaves them running, for checks by hand. The next run removes them
# Run it on mgmt, with LAB_REMOTE=lab: the remote desktop check must come from there.
. "$(dirname "$0")/common.sh"; TEST=V70
image="${1:?image alias}"; config="$HERE/../lab-config.yaml"
eval "$(python3 -c '
import shlex, sys, yaml
c = yaml.safe_load(open(sys.argv[1])); users = c["pod_template"]["opnsense"]["radius"]["users"]
print("net=" + shlex.quote(c["incus"]["mgmt_network"]["name"]))
print("mgmt=" + shlex.quote(c["incus"]["mgmt_network"]["mgmt_vm_ip"]))
print("user=" + shlex.quote(c["images"]["windows"]["username"]))
print("certs=" + shlex.quote(" ".join(sorted(u["username"] for u in users if u.get("client_cert")))))' "$config")"
# The image factory's own project. Only these two clones are ever removed from it.
PROJ=labbuild
remove() { local n; for n in 1 2; do if i info "$R""labval-win$n" >/dev/null 2>&1; then i delete -f "$R""labval-win$n" >/dev/null; fi; done; }
[ "${2:-}" = --keep ] || trap remove EXIT
project_up; remove
for n in 1 2; do
  (i init "$R$image" "$R""labval-win$n" --vm --no-profiles -s "$POOL" -n "$net" -c limits.cpu=2 -c limits.memory=4GiB
   # Clone 1 poses as client 254 of pod 254, so it must set its own address. Clone 2 keeps a random MAC and DHCP.
   if [ $n = 1 ]; then i config device override "$R""labval-win$n" eth0 hwaddr=02:4c:42:fe:01:fe 2>/dev/null || i config device set "$R""labval-win$n" eth0 hwaddr=02:4c:42:fe:01:fe; fi
   i config device add "$R""labval-win$n" agent disk source=agent:config
   i config device add "$R""labval-win$n" vtpm tpm
   i start "$R""labval-win$n") >/dev/null &
done; wait
ps1() { i exec "$R$1" -- powershell -NoProfile -Command "$2" 2>/dev/null | tr -d '\r'; }
ready() { local _; for _ in $(seq 1 90); do i exec "$R$1" -- cmd /c 'type C:\LabTools\system\ready.txt' >/dev/null 2>&1 && return 0; sleep 10; done; return 1; }
for n in 1 2; do check "Clone $n gets ready with nobody at the console" ready "labval-win$n"; done
names=(); sids=()
for n in 1 2; do
  vm="labval-win$n"
  names+=("$(ps1 "$vm" '[Environment]::MachineName')"); sids+=("$(ps1 "$vm" "(Get-LocalUser $user).SID.AccountDomainSid.Value")")
  check "Clone $n: tools folder" test "$(ps1 "$vm" 'Test-Path C:\LabTools')" = True
  check "Clone $n: trusts the lab CA" test "$(ps1 "$vm" '@(Get-ChildItem Cert:\LocalMachine\Root | ? Subject -eq "CN=Nile lab RADIUS CA").Count')" = 1
  out="$(i exec "$R$vm" -- powershell -NoProfile -ExecutionPolicy Bypass -File 'C:\LabTools\system\Test-LabNetwork.ps1' | tr -d '\r' || true)"
  echo "$out"; check "Clone $n: Test-LabNetwork.ps1" test "$out" = PASS
  # Positive control: the same question must find the route that does exist.
  check "Clone $n: finds its route to mgmt" test "$(ps1 "$vm" '@(Find-NetRoute -RemoteIPAddress '"$mgmt"' -ErrorAction SilentlyContinue).Count')" -gt 0
  check "Clone $n: no route to 8.8.8.8" test "$(ps1 "$vm" '@(Find-NetRoute -RemoteIPAddress 8.8.8.8 -ErrorAction SilentlyContinue).Count')" = 0
  # The user is signed in, so its own store is loaded under its SID.
  found="$(ps1 "$vm" "\$s=(Get-LocalUser $user).SID.Value; Get-ChildItem \"Registry::HKEY_USERS\\\$s\\Software\\Microsoft\\SystemCertificates\\My\\Certificates\" -EA 0 | Out-Null
    \$d=\"C:\\Users\\$user\\AppData\\Roaming\\Microsoft\\SystemCertificates\\My\\Certificates\"
    (Get-ChildItem \$d -Force | % { \$b=[IO.File]::ReadAllBytes(\$_.FullName); for(\$p=0;\$p -lt \$b.Length;){ \$t=[BitConverter]::ToInt32(\$b,\$p); \$l=[BitConverter]::ToInt32(\$b,\$p+8); if(\$t -eq 32){ ([Security.Cryptography.X509Certificates.X509Certificate2]::new([byte[]]\$b[(\$p+12)..(\$p+11+\$l)])).Subject.Substring(3) }; \$p+=12+\$l } } | Sort-Object) -join ' '")"
  check "Clone $n: client certificates are exactly: $certs" test "$found" = "$certs"
  keys="$(ps1 "$vm" "@(Get-ChildItem C:\\Users\\$user\\AppData\\Roaming\\Microsoft\\Crypto\\Keys,C:\\Users\\$user\\AppData\\Roaming\\Microsoft\\Crypto\\RSA -Recurse -File -Force -EA 0).Count")"
  check "Clone $n: private keys present ($keys)" test "${keys:-0}" -ge "$(wc -w <<<"$certs")"
  check "Clone $n: no client certificate is a trusted root" test "$(ps1 "$vm" "\$c='$certs'.Split(' '); @(Get-ChildItem Cert:\\LocalMachine\\Root | ? { \$c -contains \$_.Subject.Substring(3) }).Count")" = 0
  check "Clone $n: no .pfx on the disk" test "$(ps1 "$vm" '@(Get-ChildItem C:\ -Recurse -Force -Filter *.pfx -File -EA 0 | ? FullName -notlike "C:\Windows\WinSxS\*").Count')" = 0
  check "Clone $n: the system account has the client certificates too: $certs" test "$(ps1 "$vm" '((Get-ChildItem Cert:\CurrentUser\My | ? HasPrivateKey | % { $_.Subject.Substring(3) } | Sort-Object) -join " ")')" = "$certs"
  check "Clone $n: Wired sign in runs as $user without an administrator question" test "$(ps1 "$vm" "\$p=(Get-ScheduledTask 'Wired sign in').Principal; \$p.UserId.Split('\\')[-1] + ' ' + \$p.LogonType + ' ' + \$p.RunLevel")" = "$user Interactive Highest"
  check "Clone $n: Wired sign in is on the desktop" test "$(ps1 "$vm" 'Test-Path "C:\Users\Public\Desktop\Wired sign in.lnk"')" = True
  check "Clone $n: Wired sign in knows the lab CA" test "$(ps1 "$vm" 'Test-Path ("Cert:\LocalMachine\Root\" + (Get-Content C:\LabTools\system\radius-ca.txt -Raw).Trim())')" = True
  ip="$(incus query "$R/1.0/instances/$vm/state?project=$PROJ" | jq -r '[.network[]?.addresses[]? | select(.family=="inet" and (.address|startswith("10.")))][0].address')"
  check "Clone $n: remote desktop answers from mgmt ($ip)" timeout 5 bash -c "</dev/tcp/$ip/3389"
  # These clones have no lab rules on their network card, so ping from here reaches Windows.
  check "Clone $n: answers ping" ping -c 2 -W 2 -q "$ip"
done
address() { ps1 "$1" "\$i=@{InterfaceAlias='Lab-Mgmt';AddressFamily='IPv4'}; (Get-NetIPInterface @i).Dhcp.ToString() + ' ' + (Get-NetIPAddress @i).IPAddress"; }
a1="$(address labval-win1)"; a2="$(address labval-win2)"; echo "Addresses: $a1, $a2"
check "Clone 1: static address from its MAC" test "$a1" = "Disabled $(cut -d. -f1,2 <<<"$mgmt").254.254"
check "Clone 2: DHCP" test "${a2%% *}" = Enabled
echo "Names: ${names[*]}"; echo "SIDs: ${sids[*]}"
check "Different names" test -n "${names[0]}" -a "${names[0]}" != "${names[1]}"
check "Different SIDs" test -n "${sids[0]}" -a "${sids[0]}" != "${sids[1]}"
finish
