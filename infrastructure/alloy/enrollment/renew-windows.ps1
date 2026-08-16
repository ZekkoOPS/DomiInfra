#requires -Version 7.2
[CmdletBinding()]
param()
$ErrorActionPreference = 'Stop'
$base = Join-Path $env:ProgramData 'DomiInfra'
$certs = Join-Path $base 'certs'
$settings = Get-Content -Raw (Join-Path $base 'agent.json') | ConvertFrom-Json
$certPath = Join-Path $certs 'client.crt'
$keyPath = Join-Path $certs 'client.key'
$current = [System.Security.Cryptography.X509Certificates.X509Certificate2]::CreateFromPemFile($certPath, $keyPath)
if ($current.NotAfter.ToUniversalTime() -gt [DateTime]::UtcNow.AddDays(30)) { return }

$work = Join-Path $env:TEMP ("domiinfra-renew-" + [Guid]::NewGuid().ToString('N'))
New-Item -ItemType Directory -Path $work | Out-Null
try {
  $rsa = [System.Security.Cryptography.RSA]::Create(3072)
  $request = [System.Security.Cryptography.X509Certificates.CertificateRequest]::new(
    "CN=$($settings.server_name)", $rsa, [System.Security.Cryptography.HashAlgorithmName]::SHA256,
    [System.Security.Cryptography.RSASignaturePadding]::Pkcs1)
  $csr = [Convert]::ToBase64String($request.CreateSigningRequest(), 'InsertLineBreaks')
  $csrPem = "-----BEGIN CERTIFICATE REQUEST-----`n$csr`n-----END CERTIFICATE REQUEST-----`n"
  $alloyExe = Join-Path $env:ProgramFiles 'GrafanaLabs\Alloy\alloy.exe'
  $body = @{ csr_pem=$csrPem; agent_version=(& $alloyExe --version | Select-Object -First 1) } | ConvertTo-Json
  $requestParameters = @{
    Method = 'Post'
    Uri = "$($settings.url)/api/v1/agents/$($settings.server_uuid)/renew"
    Certificate = $current
    ContentType = 'application/json'
    Body = $body
  }
  $claim = Invoke-RestMethod @requestParameters

  $newKey = [Convert]::ToBase64String($rsa.ExportPkcs8PrivateKey(), 'InsertLineBreaks')
  $keyPem = "-----BEGIN PRIVATE KEY-----`n$newKey`n-----END PRIVATE KEY-----`n"
  $newKeyPath = Join-Path $work 'client.key'
  $newCertPath = Join-Path $work 'client.crt'
  Set-Content -NoNewline -Encoding ascii -Path $newKeyPath -Value $keyPem
  Set-Content -NoNewline -Encoding ascii -Path $newCertPath -Value $claim.certificate
  [void][System.Security.Cryptography.X509Certificates.X509Certificate2]::CreateFromPemFile($newCertPath, $newKeyPath)
  Move-Item -Force $newKeyPath $keyPath
  Move-Item -Force $newCertPath $certPath
  Set-Content -NoNewline -Encoding ascii -Path (Join-Path $certs 'ca.crt') -Value (($claim.ca_chain -join "`n") + "`n")
  Restart-Service Alloy
  Write-EventLog -LogName Application -Source 'DomiInfra Agent' -EventId 1001 -EntryType Information -Message 'Alloy client certificate renewed' -ErrorAction SilentlyContinue
} finally {
  Remove-Item -Recurse -Force $work -ErrorAction SilentlyContinue
  $current.Dispose()
}
