param(
    [Parameter(Mandatory = $true)]
    [string]$InstallDir
)

$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
$logPath = Join-Path $env:TEMP 'CarrierSchedulePC-setup.log'
$failures = [System.Collections.Generic.List[string]]::new()
$pythonVersion = '3.12.16'
$releaseTag = '20261124'
$archiveName = 'cpython-3.12.16+20261124-x86_64-pc-windows-msvc-install_only.tar.gz'
$releaseBase = "https://github.com/astral-sh/python-build-standalone/releases/download/$releaseTag"
$archiveUrl = "$releaseBase/cpython-3.12.16%2B20261124-x86_64-pc-windows-msvc-install_only.tar.gz"
$checksumsUrl = "$releaseBase/SHA256SUMS"
$runtimeDir = Join-Path $InstallDir 'runtime\python'
$pythonExe = Join-Path $runtimeDir 'python.exe'
$pythonwExe = Join-Path $runtimeDir 'pythonw.exe'
$browserDir = Join-Path $InstallDir 'runtime\playwright-browsers'
$downloadDir = Join-Path $env:TEMP 'CarrierSchedulePC-portable-python'
$archivePath = Join-Path $downloadDir $archiveName
$checksumsPath = Join-Path $downloadDir 'SHA256SUMS'
$stageDir = Join-Path $downloadDir 'extract'

function Invoke-SetupStep {
    param([string]$Name, [scriptblock]$Action)
    Write-Host "`n--- $Name ---"
    try {
        & $Action
        Write-Host "OK: $Name"
        return $true
    }
    catch {
        $message = "$Name`: $($_.Exception.Message)"
        Write-Host "ERROR: $message" -ForegroundColor Red
        $script:failures.Add($message)
        return $false
    }
}

Start-Transcript -Path $logPath -Append | Out-Null
try {
    Write-Host 'CarrierSchedulePC setup: preparing app-local portable Python, pinned packages, and Playwright Chromium.'
    Write-Host 'This setup does not run the Python MSI installer or modify Python registrations in Windows.'
    Write-Host "Log: $logPath"
    [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12

    $runtimeReady = Invoke-SetupStep -Name "Download, verify, and extract standalone CPython $pythonVersion" -Action {
        New-Item -ItemType Directory -Force -Path $downloadDir | Out-Null
        $tar = Join-Path $env:SystemRoot 'System32\tar.exe'
        if (-not (Test-Path -LiteralPath $tar -PathType Leaf)) {
            throw 'Windows tar.exe was not found; Windows 10/11 is required to extract the portable runtime.'
        }

        Invoke-WebRequest -Uri $checksumsUrl -OutFile $checksumsPath -UseBasicParsing -ErrorAction Stop
        if (-not (Test-Path -LiteralPath $checksumsPath -PathType Leaf)) {
            throw 'Could not download the standalone runtime SHA256SUMS file.'
        }

        $escapedName = [regex]::Escape($archiveName)
        $checksumLine = Get-Content -LiteralPath $checksumsPath | Where-Object { $_ -match "^\s*([0-9a-fA-F]{64})\s+\*?$escapedName\s*$" } | Select-Object -First 1
        if (-not $checksumLine -or $checksumLine -notmatch "^\s*([0-9a-fA-F]{64})\s+\*?$escapedName\s*$") {
            throw "Official SHA256SUMS did not contain an entry for $archiveName."
        }
        $expectedHash = $Matches[1].ToLowerInvariant()

        if (-not (Test-Path -LiteralPath $archivePath -PathType Leaf) -or
            (Get-FileHash -LiteralPath $archivePath -Algorithm SHA256).Hash.ToLowerInvariant() -ne $expectedHash) {
            Remove-Item -LiteralPath $archivePath -Force -ErrorAction SilentlyContinue
            Invoke-WebRequest -Uri $archiveUrl -OutFile $archivePath -UseBasicParsing -ErrorAction Stop
        }
        $actualHash = (Get-FileHash -LiteralPath $archivePath -Algorithm SHA256).Hash.ToLowerInvariant()
        if ($actualHash -ne $expectedHash) {
            throw "Standalone runtime checksum mismatch. Expected $expectedHash; got $actualHash."
        }

        Remove-Item -LiteralPath $stageDir -Recurse -Force -ErrorAction SilentlyContinue
        New-Item -ItemType Directory -Force -Path $stageDir | Out-Null
        & $tar -xzf $archivePath -C $stageDir
        if ($LASTEXITCODE -ne 0) {
            throw "tar.exe could not extract the standalone runtime (exit $LASTEXITCODE)."
        }

        $portablePython = Get-ChildItem -LiteralPath $stageDir -Filter 'python.exe' -File -Recurse | Select-Object -First 1
        if (-not $portablePython) {
            throw 'The verified standalone archive did not contain python.exe.'
        }
        $portableRoot = $portablePython.Directory.FullName
        if (-not (Test-Path -LiteralPath (Join-Path $portableRoot 'pythonw.exe') -PathType Leaf)) {
            throw 'The standalone runtime is missing pythonw.exe (needed for the GUI).'
        }

        if (Test-Path -LiteralPath $runtimeDir) {
            Get-ChildItem -LiteralPath $runtimeDir -Force -ErrorAction SilentlyContinue |
                Remove-Item -Recurse -Force -ErrorAction Stop
        }
        New-Item -ItemType Directory -Force -Path $runtimeDir | Out-Null
        Get-ChildItem -LiteralPath $portableRoot -Force | Copy-Item -Destination $runtimeDir -Recurse -Force

        if (-not (Test-Path -LiteralPath $pythonExe -PathType Leaf)) {
            throw "Extracted private Python executable is missing: $pythonExe"
        }
        $versionOutput = & $pythonExe --version 2>&1
        $versionExit = $LASTEXITCODE
        if ($versionExit -ne 0 -or ([string]$versionOutput).Trim() -ne "Python $pythonVersion") {
            throw "Expected Python $pythonVersion; got '$versionOutput' (exit $versionExit)."
        }
        # The GUI's frozen-mode command resolver checks for 'py' first. Provide a local
        # interpreter alias so its carrier subprocesses also use this app-local runtime.
        Copy-Item -LiteralPath $pythonExe -Destination (Join-Path $runtimeDir 'py.exe') -Force
    }

    $requirements = Join-Path $InstallDir 'requirements.txt'
    $packagesReady = Invoke-SetupStep -Name 'Install/overwrite pinned Python requirements' -Action {
        if (-not (Test-Path -LiteralPath $pythonExe -PathType Leaf)) { throw "Private Python is unavailable: $pythonExe" }
        if (-not (Test-Path -LiteralPath $requirements -PathType Leaf)) { throw "requirements.txt not found: $requirements" }
        & $pythonExe -m pip install --disable-pip-version-check --upgrade --force-reinstall --no-cache-dir -r $requirements
        if ($LASTEXITCODE -ne 0) { throw "pip failed with exit code $LASTEXITCODE." }
    }

    $chromiumReady = Invoke-SetupStep -Name 'Install/overwrite Playwright Chromium' -Action {
        if (-not (Test-Path -LiteralPath $pythonExe -PathType Leaf)) { throw "Private Python is unavailable: $pythonExe" }
        New-Item -ItemType Directory -Force -Path $browserDir | Out-Null
        $env:PLAYWRIGHT_BROWSERS_PATH = $browserDir
        & $pythonExe -m playwright install --force chromium
        if ($LASTEXITCODE -ne 0) { throw "Playwright Chromium installation failed with exit code $LASTEXITCODE." }
    }

    $validationReady = Invoke-SetupStep -Name 'Validate portable Python, Tkinter, and required packages' -Action {
        if (-not (Test-Path -LiteralPath $pythonExe -PathType Leaf)) { throw "Private Python is unavailable: $pythonExe" }
        & $pythonExe -c "import tkinter, playwright, openpyxl, pdfplumber, nodriver, bs4; print('Python GUI and required packages are available.')"
        if ($LASTEXITCODE -ne 0) { throw "Import validation failed with exit code $LASTEXITCODE." }
    }

    Write-Host "`n================ SETUP SUMMARY ================"
    if ($failures.Count -eq 0 -and $runtimeReady -and $packagesReady -and $chromiumReady -and $validationReady) {
        Write-Host 'RESULT: SUCCESS - app-local Python, pinned packages, Tkinter, and Chromium are ready.' -ForegroundColor Green
    } else {
        Write-Host "RESULT: INCOMPLETE - $($failures.Count) issue(s) occurred." -ForegroundColor Red
        foreach ($failure in $failures) { Write-Host " - $failure" -ForegroundColor Red }
    }
    Write-Host "Full log: $logPath"
}
catch {
    $message = "Unexpected setup error: $($_.Exception.Message)"
    Write-Host $message -ForegroundColor Red
    $failures.Add($message)
}
finally {
    Stop-Transcript | Out-Null
}

try { Start-Process -FilePath 'notepad.exe' -ArgumentList ('"' + $logPath + '"') | Out-Null }
catch { Write-Host "Open the setup log manually: $logPath" -ForegroundColor Yellow }

if ($failures.Count -gt 0) { exit 1 }
exit 0
