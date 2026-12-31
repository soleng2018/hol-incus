# Signs a Wi-Fi client in to an 802.1X network without a window, for the tests of spec 0012. Sent to the client by
# labtests.py, after Wired-SignIn.ps1 -NoWindow, which defines Get-LabCertificate and $P.
# Same EAP settings and the same answers as Connect-Wired. Needs no location permission, unlike a scan.
function Connect-Wifi([string]$Ssid, [string]$User, [string]$Password,
    [Security.Cryptography.X509Certificates.X509Certificate2]$Certificate) {
    $log = 'Microsoft-Windows-WLAN-AutoConfig/Operational'
    $adapter = @(Get-NetAdapter -Physical | Where-Object PhysicalMediaType -match '802\.11')
    if ($adapter.Count -ne 1) { return "Failed: this desktop has $($adapter.Count) Wi-Fi adapters. It must have one." }
    $adapter = $adapter[0]
    $print = ((Get-Content 'C:\LabTools\system\radius-ca.txt' -Raw).Trim() -replace '(..)', '$1 ').Trim().ToLower()
    $name = [Security.SecurityElement]::Escape($User); $word = [Security.SecurityElement]::Escape($Password)
    $network = [Security.SecurityElement]::Escape($Ssid)
    $check = "<ServerValidation><DisableUserPromptForServerValidation>true</DisableUserPromptForServerValidation><ServerNames></ServerNames><TrustedRootCA>$print</TrustedRootCA></ServerValidation>"
    if ($Certificate) {
        $type = 13
        $mine = ($Certificate.Thumbprint -replace '(..)', '$1 ').Trim().ToLower()
        $method = "<EapType xmlns=`"${P}EapTlsConnectionPropertiesV1`"><CredentialsSource><CertificateStore><SimpleCertSelection>true</SimpleCertSelection></CertificateStore></CredentialsSource>$check<DifferentUsername>false</DifferentUsername></EapType>"
        $given = "<t:EapType xmlns:t=`"${P}EapTlsUserPropertiesV1`"><t:Username>$name</t:Username><t:UserCert>$mine</t:UserCert></t:EapType>"
    } else {
        $type = 25
        $method = "<EapType xmlns=`"${P}MsPeapConnectionPropertiesV1`">$check<FastReconnect>false</FastReconnect><InnerEapOptional>false</InnerEapOptional><Eap xmlns=`"${P}BaseEapConnectionPropertiesV1`"><Type>26</Type><EapType xmlns=`"${P}MsChapV2ConnectionPropertiesV1`"><UseWinLogonCredentials>false</UseWinLogonCredentials></EapType></Eap><EnableQuarantineChecks>false</EnableQuarantineChecks><RequireCryptoBinding>false</RequireCryptoBinding></EapType>"
        $given = "<p:EapType xmlns:p=`"${P}MsPeapUserPropertiesV1`"><p:RoutingIdentity>$name</p:RoutingIdentity><b:Eap><b:Type>26</b:Type><c:EapType xmlns:c=`"${P}MsChapV2UserPropertiesV1`"><c:Username>$name</c:Username><c:Password>$word</c:Password><c:LogonDomain></c:LogonDomain></c:EapType></b:Eap></p:EapType>"
    }
    $common = "xmlns=`"${P}EapCommon`""
    $wlanProfile = @"
<?xml version="1.0"?><WLANProfile xmlns="http://www.microsoft.com/networking/WLAN/profile/v1"><name>$network</name><SSIDConfig><SSID><name>$network</name></SSID></SSIDConfig><connectionType>ESS</connectionType><connectionMode>manual</connectionMode><MSM><security><authEncryption><authentication>WPA2</authentication><encryption>AES</encryption><useOneX>true</useOneX></authEncryption><PMKCacheMode>disabled</PMKCacheMode><OneX xmlns="http://www.microsoft.com/networking/OneX/v1"><cacheUserData>true</cacheUserData><maxAuthFailures>1</maxAuthFailures><authMode>user</authMode><EAPConfig><EapHostConfig xmlns="${P}EapHostConfig"><EapMethod><Type $common>$type</Type><VendorId $common>0</VendorId><VendorType $common>0</VendorType><AuthorId $common>0</AuthorId></EapMethod><Config xmlns="${P}EapHostConfig"><Eap xmlns="${P}BaseEapConnectionPropertiesV1"><Type>$type</Type>$method</Eap></Config></EapHostConfig></EAPConfig></OneX></security></MSM></WLANProfile>
"@
    $login = @"
<?xml version="1.0"?><EapHostUserCredentials xmlns="${P}EapHostUserCredentials" xmlns:e="${P}EapCommon"><EapMethod><e:Type>$type</e:Type><e:AuthorId>0</e:AuthorId></EapMethod><Credentials><b:Eap xmlns:b="${P}BaseEapUserPropertiesV1"><b:Type>$type</b:Type>$given</b:Eap></Credentials></EapHostUserCredentials>
"@
    if (-not ('Lab.Wlan' -as [type])) {
        # netsh can save the login of a wired network, but not of a wireless one.
        Add-Type -Namespace Lab -Name Wlan -MemberDefinition @'
[DllImport("wlanapi.dll")] public static extern uint WlanOpenHandle(uint version, IntPtr reserved, out uint negotiated, out IntPtr handle);
[DllImport("wlanapi.dll")] public static extern uint WlanCloseHandle(IntPtr handle, IntPtr reserved);
[DllImport("wlanapi.dll", CharSet = CharSet.Unicode)] public static extern uint WlanSetProfileEapXmlUserData(
    IntPtr handle, ref Guid adapter, string profile, uint flags, string login, IntPtr reserved);
'@
    }
    ipconfig /release "$($adapter.Name)" | Out-Null
    netsh wlan disconnect interface="$($adapter.Name)" | Out-Null
    netsh wlan delete profile name="$Ssid" interface="$($adapter.Name)" | Out-Null
    $file = Join-Path $env:TEMP "$([guid]::NewGuid()).xml"
    try {
        Set-Content $file $wlanProfile -Encoding UTF8
        $out = netsh wlan add profile filename="$file" interface="$($adapter.Name)" user=all
        if ($LASTEXITCODE) { return "Failed: Windows refused the settings. $out" }
    } finally { Remove-Item $file -Force }
    $handle = [IntPtr]::Zero; $version = [uint32]0; $guid = [guid]$adapter.InterfaceGuid
    if ([Lab.Wlan]::WlanOpenHandle(2, [IntPtr]::Zero, [ref]$version, [ref]$handle)) { return 'Failed: the Wi-Fi service does not answer.' }
    $code = [Lab.Wlan]::WlanSetProfileEapXmlUserData($handle, [ref]$guid, $Ssid, 1, $login, [IntPtr]::Zero)  # 1: all users
    [void][Lab.Wlan]::WlanCloseHandle($handle, [IntPtr]::Zero)
    if ($code) { return "Failed: Windows refused the login. Code $code" }
    Start-Sleep -Seconds 2  # Or the events of the disconnect count as events of this sign in
    $start = Get-Date
    $out = netsh wlan connect name="$Ssid" ssid="$Ssid" interface="$($adapter.Name)"
    if ($LASTEXITCODE) { return "Failed: Windows did not connect. $out" }
    $accepted = $null
    while (((Get-Date) - $start).TotalSeconds -lt 75) {
        Start-Sleep -Milliseconds 500
        $events = @(Get-WinEvent -LogName $log -MaxEvents 40 -ErrorAction SilentlyContinue | Where-Object { $_.TimeCreated -gt $start })
        # 8000: this connection started. The end of an earlier attempt can be logged late, and must not count.
        $begin = $events | Where-Object Id -eq 8000 | Sort-Object RecordId | Select-Object -First 1
        $events = @($events | Where-Object { $begin -and $_.RecordId -gt $begin.RecordId })
        $failed = $events | Where-Object Id -in 12013, 8002, 11006 | Sort-Object RecordId | Select-Object -First 1
        $asked = $events | Where-Object Id -in 12011, 12012, 12013
        if ($failed -and -not $asked) { return "Failed: no answer from the Wi-Fi network '$Ssid'. " + (Get-Reason $failed) }
        if ($failed) { return "Failed: the network refused '$User'. " + (Get-Reason $failed) }
        if (-not $accepted) {
            $passed = $events | Where-Object Id -eq 12012 | Select-Object -First 1
            if (-not $passed -or -not ($events | Where-Object Id -eq 8001)) { continue }
            $actual = [regex]::Match($passed.Message, 'Identity:[ \t]*(\S.*)').Groups[1].Value.Trim()
            if ($actual -ne $User) { return "Failed: Windows signed in as '$actual', not as '$User'." }
            $accepted = Get-Date
        }
        $ip = Get-NetIPAddress -InterfaceAlias $adapter.Name -AddressFamily IPv4 -ErrorAction SilentlyContinue | Where-Object PrefixOrigin -eq 'Dhcp' | Select-Object -First 1
        if ($ip) { return "Connected as '$User'. Address: $($ip.IPAddress)" }
        if (((Get-Date) - $accepted).TotalSeconds -gt 40) { return "The login of '$User' was accepted, but the network gave no address." }
    }
    # 11001: the access point took the client, so the network is there.
    if ($events | Where-Object Id -eq 11001) { return "Failed: the login of '$User' did not finish." }
    "Failed: no answer from the Wi-Fi network '$Ssid'."
}
function Get-Reason($Event) {
    $found = [regex]::Match($Event.Message, '(?m)^\s*(?:Failure )?Reason(?: Text)?:[ \t]*(\S.*)$').Groups[1].Value.Trim()
    "$found (event $($Event.Id))"
}
