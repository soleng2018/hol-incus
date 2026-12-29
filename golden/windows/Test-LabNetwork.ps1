# Exit 0 = traffic is separated correctly. Run by labctl through the Incus agent.
param(
    [string]$MgmtAlias = 'Lab-Mgmt',
    [switch]$ExpectLabUp                # also require a working default route on the dongle
)
$bad = @()
$mgmt = Get-NetAdapter -Name $MgmtAlias -ErrorAction SilentlyContinue
if (-not $mgmt) { Write-Output "FAIL: no adapter named $MgmtAlias"; exit 1 }

if (Get-NetRoute -InterfaceIndex $mgmt.ifIndex -DestinationPrefix '0.0.0.0/0' -ErrorAction SilentlyContinue) {
    $bad += 'management NIC has a default route'
}
if ((Get-DnsClientServerAddress -InterfaceIndex $mgmt.ifIndex -AddressFamily IPv4).ServerAddresses) {
    $bad += 'management NIC has DNS servers'
}
$dhcp = (Get-NetIPInterface -InterfaceIndex $mgmt.ifIndex -AddressFamily IPv4).Dhcp
if ($mgmt.MacAddress -match '^02-4C-42-([0-9A-F]{2})-01-([0-9A-F]{2})$') {
    $end = '.{0}.{1}/16' -f [Convert]::ToInt32($Matches[1], 16), [Convert]::ToInt32($Matches[2], 16)
    $now = @(Get-NetIPAddress -InterfaceIndex $mgmt.ifIndex -AddressFamily IPv4 -ErrorAction SilentlyContinue |
        ForEach-Object { "$($_.IPAddress)/$($_.PrefixLength)" })
    if ($dhcp -ne 'Disabled') { $bad += 'management NIC uses DHCP instead of its static address' }
    if ($now.Count -ne 1 -or -not $now[0].EndsWith($end)) { $bad += "management address is '$now', it should end with $end" }
} elseif ($dhcp -ne 'Enabled') { $bad += 'management NIC has no lab MAC, so it should use DHCP' }
if ((Get-NetAdapterBinding -Name $MgmtAlias -ComponentID ms_tcpip6).Enabled) { $bad += 'IPv6 is enabled on the management NIC' }
if ((Get-Service dot3svc).Status -ne 'Running') { $bad += 'dot3svc is not running (wired 802.1X)' }
if (-not (Get-NetTCPConnection -LocalPort 3389 -State Listen -ErrorAction SilentlyContinue)) { $bad += 'RDP is not listening' }

$default = @(Get-NetRoute -DestinationPrefix '0.0.0.0/0' -ErrorAction SilentlyContinue)
if ($ExpectLabUp) {
    if ($default.Count -ne 1) { $bad += "expected one default route, found $($default.Count)" }
    $via = (Find-NetRoute -RemoteIPAddress '8.8.8.8' -ErrorAction SilentlyContinue | Select-Object -First 1).InterfaceAlias
    if (-not $via -or $via -eq $MgmtAlias) { $bad += "8.8.8.8 routes via '$via'" }
}
if ($bad) { $bad | ForEach-Object { Write-Output "FAIL: $_" }; exit 1 }
Write-Output 'PASS'
exit 0
