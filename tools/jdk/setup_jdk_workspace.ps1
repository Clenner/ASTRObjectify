$zip = "$env:USERPROFILE\python\AOY\temurin21.zip"
$dest = "$env:USERPROFILE\python\AOY\temurin21"
if (-not (Test-Path $dest)) {
    New-Item -ItemType Directory -Path $dest -Force | Out-Null
}
Expand-Archive -Path $zip -DestinationPath $dest -Force

# Find JDK root directory (first subfolder)
$jdkRoot = Get-ChildItem $dest -Directory | Select-Object -First 1
$binPath = Join-Path $jdkRoot.FullName 'bin'

# Prepend to USER PATH
$oldPath = [Environment]::GetEnvironmentVariable('Path','User')
[Environment]::SetEnvironmentVariable('Path', "$binPath;$oldPath", 'User')
Write-Output "Added to USER PATH: $binPath"

# Verify version
java -version
