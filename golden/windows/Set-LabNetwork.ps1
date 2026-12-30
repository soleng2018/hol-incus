# Runs as SYSTEM at every startup (scheduled task "Lab Network").
# Keeps the management NIC for RDP only. All other traffic must use the Wi-Fi or wired USB dongle.
param(
    [string]$MgmtHost = '10.250.0.2',   # only host allowed to open RDP
    [string]$MgmtAlias = 'Lab-Mgmt'
)
$ErrorActionPreference = 'Stop'
Start-Transcript -Path 'C:\LabTools\logs\lab-network.log' -Force | Out-Null

# The management NIC is the only VirtIO NIC in a client VM. Dongles are never VirtIO.
$nic = $null
foreach ($try in 1..60) {
    $nic = @(Get-NetAdapter -Physical -ErrorAction SilentlyContinue |
        Where-Object { $_.InterfaceDescription -like '*VirtIO*' })
    if ($nic.Count -eq 1) { break }
    Start-Sleep -Seconds 2
}
if ($nic.Count -ne 1) { throw "Expected exactly one VirtIO NIC, found $($nic.Count)" }
$nic = $nic[0]
if ($nic.Name -ne $MgmtAlias) { Rename-NetAdapter -Name $nic.Name -NewName $MgmtAlias }

# Clients of a pod carry their address in the MAC: 02:4c:42:<pod>:01:<number> (spec 0006). Any other VM keeps DHCP.
if ($nic.MacAddress -match '^02-4C-42-([0-9A-F]{2})-01-([0-9A-F]{2})$') {
    $numbers = $Matches[1, 2] | ForEach-Object { [Convert]::ToInt32($_, 16) }
    $address = (@($MgmtHost.Split('.')[0, 1]) + $numbers) -join '.'
    $ip = @{ InterfaceIndex = $nic.ifIndex; AddressFamily = 'IPv4' }
    $now = @(Get-NetIPAddress @ip -ErrorAction SilentlyContinue)
    if ((Get-NetIPInterface @ip).Dhcp -ne 'Disabled' -or $now.Count -ne 1 -or
        $now[0].IPAddress -ne $address -or $now[0].PrefixLength -ne 16) {
        Set-NetIPInterface @ip -Dhcp Disabled
        $now | Remove-NetIPAddress -Confirm:$false -ErrorAction SilentlyContinue
        New-NetIPAddress @ip -IPAddress $address -PrefixLength 16 | Out-Null
    }
    Set-DnsClientServerAddress -InterfaceIndex $nic.ifIndex -ResetServerAddresses
}

# Never accept a default route here, and lose every metric comparison.
Set-NetIPInterface -InterfaceIndex $nic.ifIndex -AddressFamily IPv4 `
    -IgnoreDefaultRoutes Enabled -AutomaticMetric Disabled -InterfaceMetric 9000
Get-NetRoute -InterfaceIndex $nic.ifIndex -DestinationPrefix '0.0.0.0/0' -ErrorAction SilentlyContinue |
    Remove-NetRoute -Confirm:$false
Disable-NetAdapterBinding -Name $MgmtAlias -ComponentID ms_tcpip6
Set-DnsClient -InterfaceIndex $nic.ifIndex -RegisterThisConnectionsAddress $false

# RDP: management NIC only, management host only.
Set-ItemProperty 'HKLM:\System\CurrentControlSet\Control\Terminal Server' -Name fDenyTSConnections -Value 0
Disable-NetFirewallRule -Group '@FirewallAPI.dll,-28752' -ErrorAction SilentlyContinue
Get-NetFirewallRule -Name 'Lab-RDP-In' -ErrorAction SilentlyContinue | Remove-NetFirewallRule
New-NetFirewallRule -Name 'Lab-RDP-In' -DisplayName 'Lab: RDP from management' -Direction Inbound `
    -Protocol TCP -LocalPort 3389 -InterfaceAlias $MgmtAlias -RemoteAddress $MgmtHost `
    -Profile Any -Action Allow | Out-Null

# Clients answer ping, or the lab guide's exercises would fail in Windows instead of in the pod's firewall.
# On the management NIC the server drops ping anyway (spec 0006).
Get-NetFirewallRule -Name 'Lab-Ping-In' -ErrorAction SilentlyContinue | Remove-NetFirewallRule
New-NetFirewallRule -Name 'Lab-Ping-In' -DisplayName 'Lab: ping' -Direction Inbound `
    -Protocol ICMPv4 -IcmpType 8 -Profile Any -Action Allow | Out-Null

# Needed for wired 802.1X: without this service the NIC has no Authentication tab.
Set-Service -Name dot3svc -StartupType Automatic
Start-Service -Name dot3svc
Set-Service -Name WlanSvc -StartupType Automatic
Start-Service -Name WlanSvc

# A random address would hide the dongle from the watchdog, which knows it by its MAC. Off is also the Windows default.
foreach ($wifi in Get-NetAdapter -Physical | Where-Object { $_.PhysicalMediaType -like '*802.11*' }) {
    netsh wlan set randomization enabled=no interface="$($wifi.Name)" | Out-Null
}

Stop-Transcript | Out-Null
