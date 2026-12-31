# Runs once on every clone, as the lab user, at the first sign in (spec 0005). Writes ready.txt last.
$ErrorActionPreference = 'Stop'
$system = 'C:\LabTools\system'
Start-Transcript -Path 'C:\LabTools\logs\first-logon.log' -Force | Out-Null

$settings = Get-Content "$system\settings.json" -Raw | ConvertFrom-Json
# Windows expires passwords after 42 days, which would lock students out of remote desktop.
Set-LocalUser -Name $env:USERNAME -PasswordNeverExpires $true

# For EAP-TLS. Into the user's own store, never a trusted root store.
if ($settings.pfx_password) {
    $password = ConvertTo-SecureString $settings.pfx_password -AsPlainText -Force
    foreach ($file in Get-ChildItem "$system\client-certs" -Filter *.pfx -ErrorAction SilentlyContinue) {
        Import-PfxCertificate -FilePath $file.FullName -CertStoreLocation Cert:\CurrentUser\My -Password $password | Out-Null
    }
    # Once more for the system account. In a remote desktop session Windows signs in to the wired network for the VM's
    # own screen, where nobody is signed in, and then looks only there. Only a task can run as that account.
    $import = @'
$ErrorActionPreference = 'Stop'
$system = 'C:\LabTools\system'
$password = ConvertTo-SecureString (Get-Content "$system\settings.json" -Raw | ConvertFrom-Json).pfx_password -AsPlainText -Force
foreach ($file in Get-ChildItem "$system\client-certs" -Filter *.pfx -ErrorAction SilentlyContinue) {
    Import-PfxCertificate -FilePath $file.FullName -CertStoreLocation Cert:\CurrentUser\My -Password $password | Out-Null
}
'@
    $encoded = [Convert]::ToBase64String([Text.Encoding]::Unicode.GetBytes($import))
    $action = New-ScheduledTaskAction -Execute powershell.exe -Argument "-NoProfile -ExecutionPolicy Bypass -EncodedCommand $encoded"
    Register-ScheduledTask -TaskName 'Lab Certificates' -Action $action -User 'SYSTEM' -RunLevel Highest -Force | Out-Null
    $before = Get-Date
    Start-ScheduledTask -TaskName 'Lab Certificates'
    # On a busy server, for example when all pods are new, this has taken more than 2 minutes.
    foreach ($try in 1..600) {
        Start-Sleep -Seconds 1
        $info = Get-ScheduledTaskInfo -TaskName 'Lab Certificates'
        if ($info.LastRunTime -ge $before.AddSeconds(-2) -and (Get-ScheduledTask -TaskName 'Lab Certificates').State -ne 'Running') { break }
    }
    if ($info.LastTaskResult -ne 0) { throw "the system account did not get the client certificates: $($info.LastTaskResult)" }
    Unregister-ScheduledTask -TaskName 'Lab Certificates' -Confirm:$false
}

# Students are in a remote desktop session, where Windows does not show its own wired sign in. The task has highest
# rights, so Windows asks no administrator question, and only administrators may change the script. Here and not in the image, because the user is new.
icacls "$system\Wired-SignIn.ps1" /inheritance:r /grant '*S-1-5-18:F' '*S-1-5-32-544:F' '*S-1-5-32-545:RX' | Out-Null
$action = New-ScheduledTaskAction -Execute powershell.exe `
    -Argument "-NoProfile -WindowStyle Hidden -ExecutionPolicy Bypass -File $system\Wired-SignIn.ps1"
$principal = New-ScheduledTaskPrincipal -UserId $env:USERNAME -LogonType Interactive -RunLevel Highest
$options = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -MultipleInstances IgnoreNew -ExecutionTimeLimit 0
Register-ScheduledTask -TaskName 'Wired sign in' -Action $action -Principal $principal -Settings $options -Force | Out-Null
$shortcut = (New-Object -ComObject WScript.Shell).CreateShortcut("$env:PUBLIC\Desktop\Wired sign in.lnk")
$shortcut.TargetPath = "$env:windir\System32\schtasks.exe"
$shortcut.Arguments = '/run /tn "Wired sign in"'
$shortcut.WindowStyle = 7  # Minimised, because schtasks opens a console window for a moment
$shortcut.IconLocation = "$env:windir\System32\netcenter.dll,0"
$shortcut.Save()

# These hold keys or passwords.
foreach ($path in "$system\client-certs", "$system\settings.json", "$system\clone-unattend.xml", "$env:windir\Panther\unattend.xml") {
    if (Test-Path $path) { Remove-Item $path -Recurse -Force }
}
Stop-Transcript | Out-Null
Get-Date -Format o | Set-Content "$system\ready.txt"
