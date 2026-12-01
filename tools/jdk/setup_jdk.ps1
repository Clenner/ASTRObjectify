$zip = "$env:USERPROFILE\java\temurin21.zip"
$dest = "$env:USERPROFILE\java\temurin21"
if (-not (Test-Path $dest)) { New-Item -ItemType Directory -Path $dest -Force | Out-Null }

Expand-Archive -Path $zip -DestinationPath $dest -Force

# Find extracted JDK root (first sub‑folder)
$jdkRoot = Get-ChildItem $dest -Directory | Select-Object -First 1
$binPath = Join-Path $jdkRoot.FullName 'bin'

# Prepend to user PATH
$oldPath = [Environment]::GetEnvironmentVariable('Path','User')
[Environment]::SetEnvironmentVariable('Path', "$binPath;$oldPath", 'User')
Write-Output "Added to PATH: $binPath"

# Verify version
java -version