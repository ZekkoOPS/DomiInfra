#requires -Version 7.2
[CmdletBinding()]
param(
  [Parameter(Mandatory)][ValidatePattern('^https://')][string]$DomiInfraUrl,
  [Parameter(Mandatory)][string]$EnrollmentToken,
  [Parameter(Mandatory)][ValidatePattern('^[a-zA-Z0-9][a-zA-Z0-9._-]+$')][string]$ServerId,
  [Parameter(Mandatory)][ValidateSet('production','staging','development')][string]$Environment,
  [ValidatePattern('^\d+\.\d+\.\d+$')][string]$AlloyVersion = '1.18.0',
  [string]$AlloyInstallerPath = ''
)
$ErrorActionPreference = 'Stop'
$identity = [Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()
if (-not $identity.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
  throw 'Run this installer from an elevated PowerShell session.'
}

function Install-VerifiedAlloy {
  param([string]$Version, [string]$InstallerPath)
  $target = Join-Path $env:ProgramFiles 'GrafanaLabs\Alloy\alloy.exe'
  if (Test-Path $target) {
    $existingSignature = Get-AuthenticodeSignature $target
    if ($existingSignature.Status -ne 'Valid' -or $existingSignature.SignerCertificate.Subject -notmatch 'Grafana') {
      throw 'The existing Alloy binary failed Authenticode validation.'
    }
    if ((& $target --version | Select-Object -First 1) -match [regex]::Escape($Version)) { return }
  }
  if ($InstallerPath) {
    $resolved = (Resolve-Path $InstallerPath).Path
    $signature = Get-AuthenticodeSignature $resolved
    if ($signature.Status -ne 'Valid' -or $signature.SignerCertificate.Subject -notmatch 'Grafana') {
      throw 'The Alloy installer signature is invalid or was not issued to Grafana.'
    }
    if ([IO.Path]::GetExtension($resolved) -eq '.msi') {
      $process = Start-Process msiexec.exe -ArgumentList @('/i', $resolved, '/qn', '/norestart') -Wait -PassThru
    } else {
      $process = Start-Process $resolved -ArgumentList '/S' -Wait -PassThru
    }
    if ($process.ExitCode -notin 0,3010) { throw "Alloy installer failed with exit code $($process.ExitCode)." }
  } elseif (Get-Command winget.exe -ErrorAction SilentlyContinue) {
    $wingetAction = if (Test-Path $target) { 'upgrade' } else { 'install' }
    & winget.exe $wingetAction --id GrafanaLabs.Alloy --exact --version $Version --silent `
      --accept-package-agreements --accept-source-agreements --disable-interactivity
    if ($LASTEXITCODE -ne 0) { throw "WinGet failed with exit code $LASTEXITCODE." }
  } else {
    throw 'WinGet is unavailable. Provide -AlloyInstallerPath with a signed Grafana MSI or EXE.'
  }
  if (-not (Test-Path $target)) { throw 'Alloy executable was not found after installation.' }
  $binarySignature = Get-AuthenticodeSignature $target
  if ($binarySignature.Status -ne 'Valid' -or $binarySignature.SignerCertificate.Subject -notmatch 'Grafana') {
    throw 'Installed Alloy binary failed Authenticode validation.'
  }
}

Install-VerifiedAlloy -Version $AlloyVersion -InstallerPath $AlloyInstallerPath
$base = Join-Path $env:ProgramData 'DomiInfra'
$certs = Join-Path $base 'certs'
New-Item -ItemType Directory -Force -Path $certs | Out-Null

$rsa = [System.Security.Cryptography.RSA]::Create(3072)
$request = [System.Security.Cryptography.X509Certificates.CertificateRequest]::new(
  "CN=$ServerId", $rsa, [System.Security.Cryptography.HashAlgorithmName]::SHA256,
  [System.Security.Cryptography.RSASignaturePadding]::Pkcs1)
$csr = [Convert]::ToBase64String($request.CreateSigningRequest(), 'InsertLineBreaks')
$csrPem = "-----BEGIN CERTIFICATE REQUEST-----`n$csr`n-----END CERTIFICATE REQUEST-----`n"
$key = [Convert]::ToBase64String($rsa.ExportPkcs8PrivateKey(), 'InsertLineBreaks')
Set-Content -NoNewline -Path (Join-Path $certs 'client.key') -Value "-----BEGIN PRIVATE KEY-----`n$key`n-----END PRIVATE KEY-----`n"

$alloyExe = Join-Path $env:ProgramFiles 'GrafanaLabs\Alloy\alloy.exe'
$version = (& $alloyExe --version | Select-Object -First 1)
$body = @{ token=$EnrollmentToken; csr_pem=$csrPem; agent_version=$version } | ConvertTo-Json
$claim = Invoke-RestMethod -Method Post -Uri "$DomiInfraUrl/api/v1/enrollments/claim" -ContentType 'application/json' -Body $body
Set-Content -NoNewline -Path (Join-Path $certs 'client.crt') -Value $claim.certificate
Set-Content -NoNewline -Path (Join-Path $certs 'ca.crt') -Value (($claim.ca_chain -join "`n") + "`n")
@{ url=$DomiInfraUrl; server_name=$ServerId; server_uuid=$claim.server_id; environment=$Environment } |
  ConvertTo-Json | Set-Content -Encoding utf8 -Path (Join-Path $base 'agent.json')

$configSource = Join-Path $PSScriptRoot 'windows.alloy'
$configTarget = Join-Path $env:ProgramFiles 'GrafanaLabs\Alloy\config.alloy'
Copy-Item -Force $configSource $configTarget
Copy-Item -Force (Join-Path $PSScriptRoot 'renew-windows.ps1') (Join-Path $base 'renew.ps1')
[Environment]::SetEnvironmentVariable('DOMIINFRA_SERVER_ID', $ServerId, 'Machine')
[Environment]::SetEnvironmentVariable('DOMIINFRA_ENVIRONMENT', $Environment, 'Machine')
[Environment]::SetEnvironmentVariable('DOMIINFRA_LOKI_URL', "$DomiInfraUrl/loki/api/v1/push", 'Machine')

$acl = Get-Acl $base
$acl.SetAccessRuleProtection($true, $false)
$acl.AddAccessRule([System.Security.AccessControl.FileSystemAccessRule]::new('SYSTEM','FullControl','ContainerInherit,ObjectInherit','None','Allow'))
$acl.AddAccessRule([System.Security.AccessControl.FileSystemAccessRule]::new('Administrators','FullControl','ContainerInherit,ObjectInherit','None','Allow'))
Set-Acl -Path $base -AclObject $acl
$pwsh = (Get-Command pwsh.exe).Source
$taskAction = New-ScheduledTaskAction -Execute $pwsh -Argument "-NoProfile -NonInteractive -ExecutionPolicy RemoteSigned -File `"$base\renew.ps1`""
$taskTrigger = New-ScheduledTaskTrigger -Daily -At 3am
$taskPrincipal = New-ScheduledTaskPrincipal -UserId 'SYSTEM' -LogonType ServiceAccount -RunLevel Highest
$taskSettings = New-ScheduledTaskSettingsSet -StartWhenAvailable -ExecutionTimeLimit (New-TimeSpan -Minutes 10)
Register-ScheduledTask -TaskName 'DomiInfra-Alloy-Certificate-Renewal' -Action $taskAction -Trigger $taskTrigger -Principal $taskPrincipal -Settings $taskSettings -Force | Out-Null
Restart-Service Alloy
Write-Host "Alloy enrollment completed for $ServerId"
