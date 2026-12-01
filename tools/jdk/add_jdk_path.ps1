$dest = "$env:USERPROFILE\python\AOY\temurin21"
# Find the JDK root (first subfolder)
$jdkRoot = Get-ChildItem $dest -Directory | Select-Object -First 1
$binPath = Join-Path $jdkRoot.FullName 'bin'
# Prepend to user PATH
$oldPath = [Environment]::GetEnvironmentVariable('Path','User')
[Environment]::SetEnvironmentVariable('Path', "$binPath;$oldPath", 'User')
Write-Output "Added to USER PATH: $binPath"
# Verify version
java -version
