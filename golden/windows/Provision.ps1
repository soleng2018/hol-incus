# Runs once, in audit mode, in the VM that becomes the Windows image (spec 0005). Ends with Sysprep and a shutdown.
# On a failure the VM stays on, with the reason in C:\LabTools\logs\failed.txt. labctl reads it.
$ErrorActionPreference = 'Stop'
$tools = 'C:\LabTools'
$system = "$tools\system"
$logs = "$tools\logs"
New-Item -ItemType Directory -Force -Path $system, $logs | Out-Null
Start-Transcript -Path "$logs\provision.log" -Force | Out-Null

function Invoke-Program([string]$File, [string[]]$Arguments, [int[]]$Allowed = @(0)) {
    $process = Start-Process -FilePath $File -ArgumentList $Arguments -Wait -PassThru -NoNewWindow
    if ($process.ExitCode -notin $Allowed) { throw "$File $Arguments ended with $($process.ExitCode)" }
}

try {
    # First, so that labctl can see what happens from here on.
    $agent = Get-CimInstance Win32_Volume | Where-Object Label -eq 'incus-agent'
    if (-not $agent) { throw 'the incus-agent drive is missing' }
    Invoke-Program powershell.exe @('-ExecutionPolicy', 'Bypass', '-File', "$($agent.DriveLetter)\install.ps1")
    if (-not (Get-ScheduledTask -TaskName 'Incus Agent Setup' -ErrorAction SilentlyContinue)) { throw 'the Incus agent was not installed' }

    $scripts = $PSScriptRoot
    $assets = Join-Path (Split-Path $scripts -Qualifier) 'LabAssets'
    if (-not (Test-Path $assets)) { throw "$assets is missing" }
    $settings = Get-Content "$scripts\settings.json" -Raw | ConvertFrom-Json

    foreach ($file in Get-ChildItem "$assets\certs" -File -ErrorAction SilentlyContinue) {
        Invoke-Program certutil.exe @('-f', '-addstore', 'Root', "`"$($file.FullName)`"")
    }
    if (Get-ChildItem "$assets\drivers" -Recurse -Filter *.inf -ErrorAction SilentlyContinue) {
        # 259: nothing to install now, because the dongle is not attached. 3010: wants a restart.
        Invoke-Program pnputil.exe @('/add-driver', "`"$assets\drivers\*.inf`"", '/subdirs', '/install') @(0, 259, 3010)
    }
    Get-ChildItem $assets | Where-Object Name -notin 'certs', 'client-certs', 'drivers' |
        Copy-Item -Destination $tools -Recurse -Force
    if (Test-Path "$assets\client-certs") { Copy-Item "$assets\client-certs" $system -Recurse -Force }
    Copy-Item "$scripts\*.ps1", "$scripts\settings.json", "$scripts\clone-unattend.xml" $system -Force
    # For Wired-SignIn.ps1. In a file of its own, because settings.json is deleted at the first sign in.
    if (-not (Test-Path "Cert:\LocalMachine\Root\$($settings.radius_ca)")) { throw 'the CA of the RADIUS server is not in files_dir\certs' }
    Set-Content "$system\radius-ca.txt" $settings.radius_ca
    # Files from a CD are read-only, and First-Logon.ps1 must be able to delete some of them.
    Get-ChildItem $tools -Recurse -File | ForEach-Object { $_.IsReadOnly = $false }

    $action = New-ScheduledTaskAction -Execute powershell.exe `
        -Argument "-ExecutionPolicy Bypass -File $system\Set-LabNetwork.ps1 -MgmtHost $($settings.mgmt_host)"
    Register-ScheduledTask -TaskName 'Lab Network' -Action $action -Trigger (New-ScheduledTaskTrigger -AtStartup) `
        -User 'SYSTEM' -RunLevel Highest -Force | Out-Null

    # Not New-Item -Force: it would delete the key first, and Windows protects it.
    $bitlocker = 'HKLM:\SYSTEM\CurrentControlSet\Control\BitLocker'
    if (-not (Test-Path $bitlocker)) { New-Item -Path $bitlocker | Out-Null }
    Set-ItemProperty $bitlocker PreventDeviceEncryption 1 -Type DWord
    foreach ($setting in 'standby-timeout-ac', 'hibernate-timeout-ac', 'monitor-timeout-ac') {
        Invoke-Program powercfg.exe @('/change', $setting, '0')
    }
    Invoke-Program powercfg.exe @('/hibernate', 'off')

    # Audit mode opens the Sysprep window, and a second Sysprep refuses to run beside it.
    foreach ($try in 1..30) {
        if (Get-Process sysprep -ErrorAction SilentlyContinue) { break }
        Start-Sleep -Seconds 2
    }
    Get-Process sysprep -ErrorAction SilentlyContinue | Stop-Process -Force
    Start-Sleep -Seconds 2
    Write-Output 'Starting Sysprep'
    Start-Process "$env:windir\System32\Sysprep\sysprep.exe" -Wait `
        -ArgumentList '/generalize', '/oobe', '/shutdown', '/quiet', "/unattend:$system\clone-unattend.xml"
    $state = (Get-ItemProperty 'HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\Setup\State').ImageState
    if ($state -ne 'IMAGE_STATE_GENERALIZE_RESEAL_TO_OOBE') {
        $errors = Get-Content "$env:windir\System32\Sysprep\Panther\setuperr.log" -Tail 5 -ErrorAction SilentlyContinue
        throw "Sysprep left the image in state ${state}: $errors"
    }
} catch {
    "$_" | Set-Content "$logs\failed.txt"
    throw
} finally {
    Stop-Transcript | Out-Null
}
