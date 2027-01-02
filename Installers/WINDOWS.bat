@echo off
setlocal
cd /d "%~dp0.."
set "ROOT=%CD%\"

echo AOY installer: everything it downloads goes into "%ROOT%local\"
echo except Python 3.10+ ^(winget, user scope^), PySide6 ^(pip^),
echo the .NET 6 Desktop Runtime ^(winget, required by CAS^),
echo and the .NET 8 SDK ^(winget, required to build AOYTrade^).
echo Unreal Engine 4.27 is optional ^(needed only for custom PNG mission icons^) and is never installed without asking.
echo.

where winget >nul 2>&1
if errorlevel 1 (
    echo NOTE: winget was not found. That is fine if Python 3.10+ and the .NET 8 SDK
    echo are already installed. If not, get "App Installer" from the Microsoft Store.
)

set "PYTHON_CMD="
set "PYDIR="
call :find_python
if not defined PYTHON_CMD (
    echo No usable Python 3.10+ found. Installing latest Python 3...
    winget install --id Python.Python.3 --scope user --silent --accept-package-agreements --accept-source-agreements
    if errorlevel 1 (
        echo Latest Python install failed, trying pinned Python 3.12...
        winget install --exact --id Python.Python.3.12 --scope user --silent --accept-package-agreements --accept-source-agreements
        if errorlevel 1 (
            echo ERROR: Python installation failed.
            pause
            exit /b 1
        )
    )
    call :find_python
)
if not defined PYTHON_CMD (
    echo ERROR: Python 3.10+ is installed but not reachable from this terminal.
    echo Close and reopen the terminal, then re-run the installer.
    pause
    exit /b 1
)
echo Using Python:
"%PYTHON_CMD%" --version
if defined PYDIR (
    set "PATH=%PYDIR%;%PYDIR%\Scripts;%PATH%"
    powershell -NoProfile -ExecutionPolicy Bypass -Command "$d=$env:PYDIR; $p=[Environment]::GetEnvironmentVariable('PATH','User'); if ($p -split ';' -notcontains $d) { [Environment]::SetEnvironmentVariable('PATH', $d + ';' + $d + '\Scripts;' + $p, 'User') }" >nul 2>&1
    echo NOTE: Added Python to your user PATH. Close and reopen other terminals.
)
goto :python_ready

:find_python
for %%C in (py python) do (
    if not defined PYTHON_CMD (
        %%C -c "import sys; sys.exit(0 if sys.version_info >= (3, 10) else 1)" >nul 2>&1
        if not errorlevel 1 set "PYTHON_CMD=%%C"
    )
)
if not defined PYTHON_CMD (
    for %%V in (314 313 312 311 310) do (
        if not defined PYTHON_CMD (
            if exist "%LocalAppData%\Programs\Python\Python3%%V\python.exe" (
                "%LocalAppData%\Programs\Python\Python3%%V\python.exe" -c "import sys; sys.exit(0 if sys.version_info >= (3, 10) else 1)" >nul 2>&1
                if not errorlevel 1 (
                    set "PYTHON_CMD=%LocalAppData%\Programs\Python\Python3%%V\python.exe"
                    set "PYDIR=%LocalAppData%\Programs\Python\Python3%%V"
                )
            )
        )
    )
)
exit /b 0

:python_ready

"%PYTHON_CMD%" -m ensurepip --upgrade >nul 2>&1
"%PYTHON_CMD%" -m pip install --upgrade pip --quiet
"%PYTHON_CMD%" -m pip install PySide6 numpy
if errorlevel 1 (
    echo ERROR: PySide6 and numpy installation failed.
    pause
    exit /b 1
)
rem Preview helpers: decode cooked textures, render model previews.
"%PYTHON_CMD%" -m pip install pillow
"%PYTHON_CMD%" -m pip install texture2ddecoder
if errorlevel 1 echo WARNING: Preview helpers failed to install; item and model previews may be limited.

if not exist "%ROOT%Workspaces" mkdir "%ROOT%Workspaces"
if not exist "%ROOT%local" mkdir "%ROOT%local"

if not exist "%ROOT%local\CAS" if exist "%ROOT%Workspaces\CAS" (
    echo Moving existing CAS files from Workspaces\ to local\...
    move "%ROOT%Workspaces\CAS" "%ROOT%local\CAS" >nul
    if errorlevel 1 (
        echo ERROR: Could not move the existing CAS files into local\CAS.
        pause
        exit /b 1
    )
)
if not exist "%ROOT%local\UEAssetToolkit-Fixes" if exist "%ROOT%Workspaces\UEAssetToolkit-Fixes" (
    echo Moving existing UEAssetToolkit source from Workspaces\ to local\...
    move "%ROOT%Workspaces\UEAssetToolkit-Fixes" "%ROOT%local\UEAssetToolkit-Fixes" >nul
    if errorlevel 1 (
        echo ERROR: Could not move the existing UEAssetToolkit source into local\.
        pause
        exit /b 1
    )
)
if not exist "%ROOT%local\AOYAssetProject" if exist "%ROOT%Workspaces\AOYAssetProject" (
    echo Moving AOY's internal Unreal project from Workspaces\ to local\...
    move "%ROOT%Workspaces\AOYAssetProject" "%ROOT%local\AOYAssetProject" >nul
    if errorlevel 1 (
        echo ERROR: Could not move AOYAssetProject into local\.
        pause
        exit /b 1
    )
)

if not exist "%ROOT%local\CAS" (
    echo Installing CAS release files...
    powershell -NoProfile -ExecutionPolicy Bypass -Command "$ErrorActionPreference='Stop'; $base=($env:ROOT + 'local'); $dest=Join-Path $base 'CAS'; $release=Invoke-RestMethod 'https://api.github.com/repos/LongerWarrior/UEAssetToolkitGenerator/releases/latest'; $asset=$release.assets | Where-Object { $_.name -match '\.zip$' } | Select-Object -First 1; if (-not $asset) { throw 'No ZIP asset was found on the latest CAS release.' }; $zip=Join-Path $base $asset.name; Invoke-WebRequest $asset.browser_download_url -OutFile $zip; Add-Type -AssemblyName System.IO.Compression.FileSystem; if (Test-Path $dest) { Remove-Item -LiteralPath $dest -Recurse -Force }; [System.IO.Compression.ZipFile]::ExtractToDirectory($zip, $dest); Remove-Item -LiteralPath $zip -Force"
    if errorlevel 1 (
        echo WARNING: CAS download or extraction failed. AOY works without it.
    )
)

set "DOTNET_CMD=dotnet"
where dotnet >nul 2>&1
if errorlevel 1 if exist "%ProgramFiles%\dotnet\dotnet.exe" set "DOTNET_CMD=%ProgramFiles%\dotnet\dotnet.exe"
"%DOTNET_CMD%" --list-runtimes 2>nul | findstr /i /r /c:"Microsoft.WindowsDesktop.App 6\." >nul
if errorlevel 1 (
    echo Installing the .NET 6 Desktop Runtime required by CAS...
    winget install --exact --id Microsoft.DotNet.DesktopRuntime.6 --silent --accept-package-agreements --accept-source-agreements
    if errorlevel 1 (
        echo WARNING: .NET 6 Desktop Runtime installation failed. Only CAS needs it.
    )
    if exist "%ProgramFiles%\dotnet\dotnet.exe" set "DOTNET_CMD=%ProgramFiles%\dotnet\dotnet.exe"
)

if exist "%ROOT%tools\AOYTrade\AOYTrade.csproj" (
    "%DOTNET_CMD%" --list-sdks 2>nul | findstr /i /r /c:"^8\." >nul
    if errorlevel 1 (
        echo Installing the .NET 8 SDK required to build AOYTrade...
        winget install --exact --id Microsoft.DotNet.SDK.8 --silent --accept-package-agreements --accept-source-agreements
        if errorlevel 1 (
            echo WARNING: .NET 8 SDK installation failed. Most editors need it.
        )
        if exist "%ProgramFiles%\dotnet\dotnet.exe" set "DOTNET_CMD=%ProgramFiles%\dotnet\dotnet.exe"
    )
    rem A full output folder breaks the build when its name has an apostrophe.
    echo Building AOYTrade UAssetAPI helper...
    "%DOTNET_CMD%" publish "%ROOT%tools\AOYTrade\AOYTrade.csproj" -c Release -p:PublishDir=../../local/AOYTrade/ --nologo -v q
    if errorlevel 1 echo WARNING: AOYTrade build failed; trade editing will be unavailable.
    echo Building AOYMesh exporter ^(CUE4Parse^)...
    "%DOTNET_CMD%" publish "%ROOT%tools\AOYMesh\AOYMesh.csproj" -c Release -p:PublishDir=../../local/AOYMesh/ --nologo -v q
    if errorlevel 1 echo WARNING: AOYMesh build failed; model previews may be limited.
)

if not exist "%ROOT%local\UEAssetToolkit-Fixes" (
    echo Downloading the Astroneer community UEAssetToolkit plugins...
    powershell -NoProfile -ExecutionPolicy Bypass -Command "$ErrorActionPreference='Stop'; $base=($env:ROOT + 'local'); $dest=Join-Path $base 'UEAssetToolkit-Fixes'; $temp=Join-Path $base 'UEAssetToolkit-temp'; $zip=Join-Path $base 'UEAssetToolkit.zip'; Invoke-WebRequest 'https://api.github.com/repos/AstroTechies/UEAssetToolkit-Fixes/zipball' -OutFile $zip; Add-Type -AssemblyName System.IO.Compression.FileSystem; if (Test-Path $temp) { Remove-Item -LiteralPath $temp -Recurse -Force }; [System.IO.Compression.ZipFile]::ExtractToDirectory($zip, $temp); $root=Get-ChildItem -LiteralPath $temp -Directory | Select-Object -First 1; if (-not $root) { throw 'Toolkit archive was empty.' }; Move-Item -LiteralPath $root.FullName -Destination $dest; Remove-Item -LiteralPath $temp -Recurse -Force; Remove-Item -LiteralPath $zip -Force"
    if errorlevel 1 (
        echo WARNING: UEAssetToolkit download or extraction failed. Only custom icons and models need it.
    )
)


if not exist "%ROOT%local\repak.exe" (
    echo Downloading portable repak into local\...
    powershell -NoProfile -ExecutionPolicy Bypass -Command "$ErrorActionPreference='Stop'; $base=($env:ROOT + 'local'); $temp=Join-Path $base 'repak-temp'; $zip=Join-Path $base 'repak.zip'; $release=Invoke-RestMethod 'https://api.github.com/repos/trumank/repak/releases/latest'; $asset=$release.assets | Where-Object { $_.name -eq 'repak_cli-x86_64-pc-windows-msvc.zip' } | Select-Object -First 1; if (-not $asset) { throw 'No Windows x64 repak release ZIP was found.' }; Invoke-WebRequest $asset.browser_download_url -OutFile $zip; Add-Type -AssemblyName System.IO.Compression.FileSystem; if (Test-Path $temp) { Remove-Item -LiteralPath $temp -Recurse -Force }; [System.IO.Compression.ZipFile]::ExtractToDirectory($zip, $temp); $exe=Get-ChildItem -LiteralPath $temp -Filter 'repak.exe' -File -Recurse | Select-Object -First 1; if (-not $exe) { throw 'repak.exe was not found in the release ZIP.' }; Copy-Item -LiteralPath $exe.FullName -Destination (Join-Path $base 'repak.exe') -Force; Remove-Item -LiteralPath $temp -Recurse -Force; Remove-Item -LiteralPath $zip -Force"
    if errorlevel 1 (
        echo ERROR: repak download or extraction failed.
        pause
        exit /b 1
    )
)

echo Creating repak wrappers in local\...
powershell -NoProfile -ExecutionPolicy Bypass -Command "$ErrorActionPreference='Stop'; [IO.File]::WriteAllText(($env:ROOT + 'local\unpak.bat'),[Text.Encoding]::ASCII.GetString([Convert]::FromBase64String('QGVjaG8gb2ZmCnNldGxvY2FsCnNldCAiUkVQQUs9JX5kcDByZXBhay5leGUiCmlmIG5vdCBleGlzdCAiJVJFUEFLJSIgKAogICAgZWNobyBFUlJPUjogcmVwYWsuZXhlIGlzIG1pc3NpbmcgZnJvbSBsb2NhbFwuCiAgICBleGl0IC9iIDEKKQppZiAiJX4xIj09IiIgZ290byB1c2FnZQppZiAiJX4yIj09IiIgZ290byBkZWZhdWx0X291dHB1dAoiJVJFUEFLJSIgdW5wYWNrICIlfjEiIC0tb3V0cHV0ICIlfjIiCmV4aXQgL2IgJUVSUk9STEVWRUwlCjpkZWZhdWx0X291dHB1dAoiJVJFUEFLJSIgdW5wYWNrICIlfjEiCmV4aXQgL2IgJUVSUk9STEVWRUwlCjp1c2FnZQplY2hvIFVzYWdlOiB1bnBhay5iYXQgaW5wdXQucGFrIFtvdXRwdXQtZGlyZWN0b3J5XQpleGl0IC9iIDI='))); [IO.File]::WriteAllText(($env:ROOT + 'local\repack.bat'),[Text.Encoding]::ASCII.GetString([Convert]::FromBase64String('QGVjaG8gb2ZmCnNldGxvY2FsCnNldCAiUkVQQUs9JX5kcDByZXBhay5leGUiCmlmIG5vdCBleGlzdCAiJVJFUEFLJSIgKAogICAgZWNobyBFUlJPUjogcmVwYWsuZXhlIGlzIG1pc3NpbmcgZnJvbSBsb2NhbFwuCiAgICBleGl0IC9iIDEKKQppZiAiJX4xIj09IiIgZ290byB1c2FnZQppZiAiJX4yIj09IiIgZ290byBkZWZhdWx0X291dHB1dAoiJVJFUEFLJSIgcGFjayAiJX4xIiAiJX4yIiAtLXZlcnNpb24gVjQgLS1jb21wcmVzc2lvbiBabGliCmV4aXQgL2IgJUVSUk9STEVWRUwlCjpkZWZhdWx0X291dHB1dAoiJVJFUEFLJSIgcGFjayAiJX4xIiAtLXZlcnNpb24gVjQgLS1jb21wcmVzc2lvbiBabGliCmV4aXQgL2IgJUVSUk9STEVWRUwlCjp1c2FnZQplY2hvIFVzYWdlOiByZXBhY2suYmF0IGlucHV0LWRpcmVjdG9yeSBbb3V0cHV0LnBha10KZXhpdCAvYiAy')))"
if errorlevel 1 (
    echo ERROR: Could not create the repak wrapper scripts.
    pause
    exit /b 1
)
if exist "%ROOT%local\UEAssetToolkit-Fixes\AssetGenerator\AssetGenerator.uplugin" if exist "%ROOT%local\UEAssetToolkit-Fixes\AssetDumper\AssetDumper.uplugin" (
    echo Configuring AOY's Unreal project with the AssetGenerator plugins...
    powershell -NoProfile -ExecutionPolicy Bypass -Command "$ErrorActionPreference='Stop'; $toolRoot=($env:ROOT + 'local'); $source=Join-Path $toolRoot 'UEAssetToolkit-Fixes'; $project=Join-Path $toolRoot 'AOYAssetProject'; $plugins=Join-Path $project 'Plugins'; New-Item -ItemType Directory -Force -Path $plugins | Out-Null; Copy-Item -LiteralPath (Join-Path $source 'AssetGenerator') -Destination (Join-Path $plugins 'AssetGenerator') -Recurse -Force; Copy-Item -LiteralPath (Join-Path $source 'AssetDumper') -Destination (Join-Path $plugins 'AssetDumper') -Recurse -Force; $uproject=Join-Path $project 'AOYAssetProject.uproject'; $data=[ordered]@{FileVersion=3; EngineAssociation='4.27'; Category=''; Description='AOY Asset Toolkit host project'; Modules=@(); Plugins=@(@{Name='AssetGenerator';Enabled=$true},@{Name='AssetDumper';Enabled=$true})}; $json=$data | ConvertTo-Json -Depth 5; [IO.File]::WriteAllText($uproject,$json,[Text.UTF8Encoding]::new($false))"
    if errorlevel 1 (
        echo ERROR: AOY Unreal project plugin setup failed.
        pause
        exit /b 1
    )
) else (
    echo WARNING: Toolkit plugin source files are missing; cannot configure AOYAssetProject.
)
set "UE_CMD=%ProgramFiles%\Epic Games\UE_4.27\Engine\Binaries\Win64\UE4Editor-Cmd.exe"
if not exist "%UE_CMD%" set "UE_CMD=%ProgramFiles(x86)%\Epic Games\UE_4.27\Engine\Binaries\Win64\UE4Editor-Cmd.exe"
if exist "%UE_CMD%" (
    echo Found UE 4.27 at "%UE_CMD%".
    goto :ue_done
)
echo UE 4.27 is only needed for custom PNG mission icons, not for data mods.
set "GET_UE="
set /p "GET_UE=Install or open the Epic Games Launcher to get UE 4.27 now? [y/N] "
if /i not "%GET_UE%"=="y" (
    echo Skipping UE 4.27. You can install it later if you need asset cooking.
    goto :ue_done
)
set "EPIC_LAUNCHER=%ProgramFiles(x86)%\Epic Games\Launcher\Portal\Binaries\Win64\EpicGamesLauncher.exe"
if not exist "%EPIC_LAUNCHER%" (
    winget install --exact --id EpicGames.EpicGamesLauncher --silent --accept-package-agreements --accept-source-agreements
)
if exist "%EPIC_LAUNCHER%" start "" "%EPIC_LAUNCHER%"
echo In the Launcher, open Unreal Engine ^> Library, add an engine version, select 4.27.2, and install it.
:ue_done

echo.
echo ================= AOY Setup Check =================
set "CHECK_FAIL=0"
if exist "%ROOT%local\repak.exe" (
    echo [OK] Portable repak is in local\.
) else (
    echo [MISSING] repak.exe is not in local\.
    set "CHECK_FAIL=1"
)
if exist "%ROOT%local\unpak.bat" (
    echo [OK] Portable unpak wrapper is in local\.
) else (
    echo [MISSING] unpak.bat is not in local\.
    set "CHECK_FAIL=1"
)
if exist "%ROOT%local\repack.bat" (
    echo [OK] Portable repack wrapper is in local\.
) else (
    echo [MISSING] repack.bat is not in local\.
    set "CHECK_FAIL=1"
)
if exist "%ROOT%local\AOYAssetProject\AOYAssetProject.uproject" if exist "%ROOT%local\AOYAssetProject\Plugins\AssetGenerator\AssetGenerator.uplugin" if exist "%ROOT%local\AOYAssetProject\Plugins\AssetDumper\AssetDumper.uplugin" (
    echo [OK] AssetGenerator and AssetDumper are enabled in AOYAssetProject.
) else (
    echo [MISSING] AOYAssetProject or its enabled toolkit plugins are not configured.
    set "CHECK_FAIL=1"
)
"%PYTHON_CMD%" -c "import PySide6, numpy" >nul 2>&1
if errorlevel 1 (
    echo [MISSING] PySide6 or numpy is not available for "%PYTHON_CMD%".
    set "CHECK_FAIL=1"
) else (
    echo [OK] Python and PySide6 are available.
    "%PYTHON_CMD%" -c "import texture2ddecoder, PIL, numpy" >nul 2>&1
    if errorlevel 1 (
        echo [MISSING] Preview helpers ^(pillow, numpy, texture2ddecoder^).
        echo           Item/model previews may be limited. Run: pip install pillow numpy texture2ddecoder
    ) else (
        echo [OK] Texture and model preview helpers are available.
    )
)
if exist "%ROOT%local\CAS" (
    echo [OK] CAS release files are staged in local\CAS.
) else (
    echo [MISSING] CAS files are not staged.
    set "CHECK_FAIL=1"
)
if exist "%ROOT%local\UEAssetToolkit-Fixes\AssetGenerator\AssetGenerator.uplugin" (
    echo [OK] UEAssetToolkit AssetGenerator source is staged in local\.
) else (
    echo [MISSING] UEAssetToolkit AssetGenerator plugin is not staged.
    set "CHECK_FAIL=1"
)
if exist "%ROOT%local\UEAssetToolkit-Fixes\AssetDumper\AssetDumper.uplugin" (
    echo [OK] UEAssetToolkit AssetDumper source is staged in local\.
) else (
    echo [MISSING] UEAssetToolkit AssetDumper plugin is not staged.
    set "CHECK_FAIL=1"
)
if not defined DOTNET_CMD set "DOTNET_CMD=dotnet"
"%DOTNET_CMD%" --version >nul 2>&1
if errorlevel 1 (
    echo [MISSING] .NET is not on PATH.
    set "CHECK_FAIL=1"
) else (
    "%DOTNET_CMD%" --list-runtimes 2>nul | findstr /i /r /c:"Microsoft.WindowsDesktop.App 6\." >nul
    if errorlevel 1 (
        echo [MISSING] .NET 6 Desktop Runtime is not detected.
        set "CHECK_FAIL=1"
    ) else (
        echo [OK] .NET 6 Desktop Runtime is installed.
    )
    "%DOTNET_CMD%" --list-runtimes 2>nul | findstr /i /r /c:"Microsoft.NETCore.App 8\." >nul
    if errorlevel 1 (
        echo [MISSING] .NET 8 Runtime is not detected ^(needed by AOYTrade^).
        set "CHECK_FAIL=1"
    ) else (
        echo [OK] .NET 8 Runtime is installed.
    )
)
if exist "%ROOT%local\AOYTrade\AOYTrade.dll" (
    echo [OK] AOYTrade helper is built in local\AOYTrade.
) else (
    echo [MISSING] AOYTrade helper was not built in local\AOYTrade.
    set "CHECK_FAIL=1"
)
if exist "%UE_CMD%" (
    echo [OK] Unreal Engine 4.27 command-line editor found: "%UE_CMD%"
    if exist "%UE_CMD%\..\..\..\Plugins\Experimental\PythonScriptPlugin\PythonScriptPlugin.uplugin" (
        echo [OK] UE 4.27 Python scripting is available for custom mission icons.
    ) else (
        echo [OPTIONAL] UE 4.27 PythonScriptPlugin not found; custom PNG mission icons will be unavailable.
    )
) else (
    echo [OPTIONAL] Unreal Engine 4.27 editor not found ^(only needed for custom PNG mission icons^).
)
set "KIT_FOUND="
if exist "%ROOT%local\kit_project.txt" set "KIT_FOUND=1"
if not defined KIT_FOUND if exist "%USERPROFILE%\Astroneer Modding\ModdingKit-master\Astro.uproject" set "KIT_FOUND=1"
if not defined KIT_FOUND if exist "%ROOT%local\ModdingKit\Astro.uproject" set "KIT_FOUND=1"
if defined KIT_FOUND (
    echo [OK] Astroneer ModdingKit found ^(needed for custom items^).
) else (
    echo [OPTIONAL] Astroneer ModdingKit not found ^(only needed for custom items^).
    echo            If it is installed elsewhere, use Advanced ^> Add Item in AOY and click Locate Astro.uproject.
)
echo.
echo Toolkit plugins are copied and enabled in local\AOYAssetProject.
echo Plugins may still need compiling with UE 4.27 C++ build tools before use.
if "%CHECK_FAIL%"=="0" (
    echo Setup check: all required components were detected.
) else (
    echo Setup check: one or more components are missing; see messages above.
)
echo ===================================================
pause
if "%CHECK_FAIL%"=="0" exit /b 0
exit /b 1



