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
}

# These hold keys or passwords.
foreach ($path in "$system\client-certs", "$system\settings.json", "$system\clone-unattend.xml", "$env:windir\Panther\unattend.xml") {
    if (Test-Path $path) { Remove-Item $path -Recurse -Force }
}
Stop-Transcript | Out-Null
Get-Date -Format o | Set-Content "$system\ready.txt"
