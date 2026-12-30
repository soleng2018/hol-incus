# Wired 802.1X sign in with a window of its own (spec 0005). Windows shows its own questions on the VM's screen,
# where a remote desktop user never sees them. Runs through the scheduled task "Wired sign in", see First-Logon.ps1.
# -NoWindow only defines Connect-Wired, for tests.
param([switch]$NoWindow)
$log = 'Microsoft-Windows-Wired-AutoConfig/Operational'
$P = 'http://www.microsoft.com/provisioning/'

# The client certificates that this lab's CA made for this desktop, by username.
function Get-LabCertificate {
    $ca = Get-Item "Cert:\LocalMachine\Root\$((Get-Content 'C:\LabTools\system\radius-ca.txt' -Raw).Trim())" -ErrorAction SilentlyContinue
    Get-ChildItem Cert:\CurrentUser\My | Where-Object { $_.HasPrivateKey -and $ca -and $_.Issuer -eq $ca.Subject } | Sort-Object Subject
}

# With a certificate, $User is only its name. Without one, the password is used.
function Connect-Wired([string]$User, [string]$Password, [scriptblock]$Tick = { Start-Sleep -Milliseconds 500 },
    [Security.Cryptography.X509Certificates.X509Certificate2]$Certificate) {
    # Bluetooth network adapters also call themselves Ethernet.
    $adapter = @(Get-NetAdapter -Physical | Where-Object {
        $_.MediaType -eq '802.3' -and "$($_.InterfaceDescription) $($_.PhysicalMediaType)" -notmatch 'VirtIO|Bluetooth' })
    if ($adapter.Count -eq 0) { return 'Failed: no wired adapter was found on this desktop.' }
    if ($adapter.Count -gt 1) { return "Failed: this desktop has $($adapter.Count) wired adapters. It must have one." }
    $adapter = $adapter[0]
    # The CA of this lab's firewall, and no other. Saved by Provision.ps1.
    $print = (Get-Content 'C:\LabTools\system\radius-ca.txt' -Raw).Trim()
    if (-not (Test-Path "Cert:\LocalMachine\Root\$print")) { return 'Failed: the lab certificate is missing on this desktop.' }
    $print = ($print -replace '(..)', '$1 ').Trim().ToLower()
    $name = [Security.SecurityElement]::Escape($User); $word = [Security.SecurityElement]::Escape($Password)
    $check = "<ServerValidation><DisableUserPromptForServerValidation>true</DisableUserPromptForServerValidation><ServerNames></ServerNames><TrustedRootCA>$print</TrustedRootCA></ServerValidation>"
    if ($Certificate) {
        # EAP-TLS. Names the certificate, because Windows would ask on the VM's screen when there are several.
        # In a remote desktop session Windows reads it from the system account's store, see First-Logon.ps1.
        $type = 13
        $mine = ($Certificate.Thumbprint -replace '(..)', '$1 ').Trim().ToLower()
        $method = "<EapType xmlns=`"${P}EapTlsConnectionPropertiesV1`"><CredentialsSource><CertificateStore><SimpleCertSelection>true</SimpleCertSelection></CertificateStore></CredentialsSource>$check<DifferentUsername>false</DifferentUsername></EapType>"
        $given = "<t:EapType xmlns:t=`"${P}EapTlsUserPropertiesV1`"><t:Username>$name</t:Username><t:UserCert>$mine</t:UserCert></t:EapType>"
    } else {
        # PEAP with MSCHAPv2. No fast reconnect: a resumed session can lose the segment.
        $type = 25
        $method = "<EapType xmlns=`"${P}MsPeapConnectionPropertiesV1`">$check<FastReconnect>false</FastReconnect><InnerEapOptional>false</InnerEapOptional><Eap xmlns=`"${P}BaseEapConnectionPropertiesV1`"><Type>26</Type><EapType xmlns=`"${P}MsChapV2ConnectionPropertiesV1`"><UseWinLogonCredentials>false</UseWinLogonCredentials></EapType></Eap><EnableQuarantineChecks>false</EnableQuarantineChecks><RequireCryptoBinding>false</RequireCryptoBinding></EapType>"
        $given = "<p:EapType xmlns:p=`"${P}MsPeapUserPropertiesV1`"><p:RoutingIdentity>$name</p:RoutingIdentity><b:Eap><b:Type>26</b:Type><c:EapType xmlns:c=`"${P}MsChapV2UserPropertiesV1`"><c:Username>$name</c:Username><c:Password>$word</c:Password><c:LogonDomain></c:LogonDomain></c:EapType></b:Eap></p:EapType>"
    }
    $common = "xmlns=`"${P}EapCommon`""
    $lanProfile = @"
<?xml version="1.0"?><LANProfile xmlns="http://www.microsoft.com/networking/LAN/profile/v1"><MSM><security><OneXEnforced>false</OneXEnforced><OneXEnabled>true</OneXEnabled><OneX xmlns="http://www.microsoft.com/networking/OneX/v1"><cacheUserData>true</cacheUserData><heldPeriod>1</heldPeriod><authPeriod>18</authPeriod><startPeriod>5</startPeriod><maxStart>3</maxStart><maxAuthFailures>1</maxAuthFailures><authMode>user</authMode><EAPConfig><EapHostConfig xmlns="${P}EapHostConfig"><EapMethod><Type $common>$type</Type><VendorId $common>0</VendorId><VendorType $common>0</VendorType><AuthorId $common>0</AuthorId></EapMethod><Config xmlns="${P}EapHostConfig"><Eap xmlns="${P}BaseEapConnectionPropertiesV1"><Type>$type</Type>$method</Eap></Config></EapHostConfig></EAPConfig></OneX></security></MSM></LANProfile>
"@
    $login = @"
<?xml version="1.0"?><EapHostUserCredentials xmlns="${P}EapHostUserCredentials" xmlns:e="${P}EapCommon"><EapMethod><e:Type>$type</e:Type><e:AuthorId>0</e:AuthorId></EapMethod><Credentials><b:Eap xmlns:b="${P}BaseEapUserPropertiesV1"><b:Type>$type</b:Type>$given</b:Eap></Credentials></EapHostUserCredentials>
"@
    $folder = Join-Path $env:TEMP ([guid]::NewGuid())
    New-Item -ItemType Directory $folder | Out-Null
    try {
        Set-Content "$folder\p.xml" $lanProfile -Encoding UTF8; Set-Content "$folder\c.xml" $login -Encoding UTF8
        ipconfig /release "$($adapter.Name)" | Out-Null
        $out = netsh lan add profile filename="$folder\p.xml" interface="$($adapter.Name)"
        if ($LASTEXITCODE) { return "Failed: Windows refused the settings. $out" }
        $out = netsh lan set eapuserdata filename="$folder\c.xml" allusers=yes interface="$($adapter.Name)"
        if ($LASTEXITCODE) { return "Failed: Windows refused the login. $out" }
    } finally { Remove-Item $folder -Recurse -Force }
    $start = Get-Date
    Restart-NetAdapter -Name $adapter.Name   # Also ends the pause after earlier failures
    $accepted = $null
    while (((Get-Date) - $start).TotalSeconds -lt 75) {
        & $Tick
        $events = @(Get-WinEvent -LogName $log -MaxEvents 12 -ErrorAction SilentlyContinue | Where-Object { $_.TimeCreated -gt $start })
        if (-not $accepted) {
            # 0x50001, "unable to identify a user", belongs to the moment between the new settings and the new login.
            $failed = $events | Where-Object { $_.Id -eq 15514 -and $_.Message -notmatch 'Reason:\s*0x50001\b' } | Select-Object -First 1
            if ($failed) { return "Failed: the network refused '$User'. " + ([regex]::Match($failed.Message, 'Reason Text:\s*(.+)').Groups[1].Value.Trim() -replace '\\n', '. ') }
            $passed = $events | Where-Object Id -eq 15505 | Select-Object -First 1
            if (-not $passed) { continue }
            # Windows picks another certificate by itself if it does not find the named one.
            $actual = [regex]::Match($passed.Message, 'Identity:[ \t]*(\S.*)').Groups[1].Value.Trim()
            if ($actual -ne $User) { return "Failed: Windows signed in as '$actual', not as '$User'." }
            $accepted = Get-Date
            continue
        }
        $ip = Get-NetIPAddress -InterfaceAlias $adapter.Name -AddressFamily IPv4 -ErrorAction SilentlyContinue | Where-Object PrefixOrigin -eq 'Dhcp' | Select-Object -First 1
        if ($ip) { return "Connected as '$User'. Address: $($ip.IPAddress)" }
        if (((Get-Date) - $accepted).TotalSeconds -gt 40) { return "The login of '$User' was accepted, but the network gave no address." }
    }
    'Failed: no answer from the network. Is the cable connected, and does this port ask for a login?'
}
if ($NoWindow) { return }

Add-Type -AssemblyName System.Windows.Forms, System.Drawing
[Windows.Forms.Application]::EnableVisualStyles()
$form = New-Object Windows.Forms.Form -Property @{ Text = 'Wired sign in'; ClientSize = '380,250'; StartPosition = 'CenterScreen'; FormBorderStyle = 'FixedDialog'; MaximizeBox = $false; TopMost = $true; Font = (New-Object Drawing.Font 'Segoe UI', 10) }
$byPassword = New-Object Windows.Forms.RadioButton -Property @{ Text = 'Password (PEAP)'; Location = '20,15'; Width = 160; Checked = $true }
$byCertificate = New-Object Windows.Forms.RadioButton -Property @{ Text = 'Certificate (EAP-TLS)'; Location = '185,15'; Width = 180 }
$nameLabel = New-Object Windows.Forms.Label -Property @{ Text = 'Username'; Location = '20,58'; AutoSize = $true }
$secretLabel = New-Object Windows.Forms.Label -Property @{ Text = 'Password'; Location = '20,96'; AutoSize = $true }
$name = New-Object Windows.Forms.TextBox -Property @{ Location = '115,55'; Width = 240 }
$secret = New-Object Windows.Forms.TextBox -Property @{ Location = '115,93'; Width = 240; UseSystemPasswordChar = $true }
$list = New-Object Windows.Forms.ComboBox -Property @{ Location = '115,55'; Width = 240; DropDownStyle = 'DropDownList'; Visible = $false }
$go = New-Object Windows.Forms.Button -Property @{ Text = 'Sign in'; Location = '255,131'; Size = '100,32' }
$status = New-Object Windows.Forms.Label -Property @{ Location = '20,175'; Size = '340,65' }
$certificates = @(Get-LabCertificate)
foreach ($one in $certificates) { [void]$list.Items.Add($one.GetNameInfo('SimpleName', $false)) }
$form.Controls.AddRange(@($byPassword, $byCertificate, $nameLabel, $name, $list, $secretLabel, $secret, $go, $status)); $form.AcceptButton = $go
$byCertificate.Add_CheckedChanged({
    $tls = $byCertificate.Checked
    $nameLabel.Text = if ($tls) { 'Certificate' } else { 'Username' }
    $list.Visible = $tls; $name.Visible = $secret.Visible = $secretLabel.Visible = -not $tls
    $status.Text = if ($tls -and -not $certificates) { 'This desktop has no certificate of this lab.' } else { '' }
})
$go.Add_Click({
    $user = $name.Text.Trim(); $certificate = $null
    if ($byCertificate.Checked) {
        if ($list.SelectedIndex -lt 0) { $status.Text = 'Choose a certificate.'; return }
        $user = $list.Text; $certificate = $certificates[$list.SelectedIndex]
    } elseif (-not $user -or -not $secret.Text) { $status.Text = 'Enter a username and a password.'; return }
    $go.Enabled = $false; $status.ForeColor = 'Black'; $status.Text = 'Signing in. This can take a minute...'
    $wait = { foreach ($i in 1..5) { [Windows.Forms.Application]::DoEvents(); Start-Sleep -Milliseconds 100 } }
    try { $answer = Connect-Wired $user $secret.Text $wait $certificate } catch { $answer = "Failed: $($_.Exception.Message)" }
    if ($form.IsDisposed) { return }
    $status.ForeColor = if ($answer -like 'Connected*') { 'DarkGreen' } else { 'DarkRed' }
    $status.Text = $answer; $secret.Clear(); $go.Enabled = $true
})
[void]$form.ShowDialog()
