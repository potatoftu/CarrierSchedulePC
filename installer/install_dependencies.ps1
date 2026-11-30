param(
    [Parameter(Mandatory = $true)]
    [string]$InstallDir
)

$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
$logPath = Join-Path $env:TEMP 'CarrierSchedulePC-setup.log'
$failures = [System.Collections.Generic.List[string]]::new()
$pythonVersion = '3.12.10'
$installerUrl = 'https://www.python.org/ftp/python/3.12.10/python-3.12.10-amd64.exe'
$installerSha256 = '67b5635e80ea51072b87941312d00ec8927c4db9ba18938f7ad2d27b328b95fb'
$downloadPath = Join-Path $env:TEMP 'CarrierSchedulePC-python-3.12.10-amd64.exe'
$runtimeDir = Join-Path $InstallDir 'runtime\python'
$pythonExe = Join-Path $runtimeDir 'python.exe'
$pythonwExe = Join-Path $runtimeDir 'pythonw.exe'

function Invoke-SetupStep {
    param(
        [string]$Name,
        [scriptblock]$Action
    )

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
    Write-Host 'CarrierSchedulePC dependency setup started.'
    Write-Host "Log: $logPath"
    Write-Host 'The installer will attempt each possible setup step and record failures; it will not silently claim dependencies installed.'
    Write-Host 'Internet access is required for Python, pinned packages, and Playwright Chromium.'

    New-Item -ItemType Directory -Force -Path $runtimeDir | Out-Null

    $pythonInstallerReady = Invoke-SetupStep -Name 'Download and validate Python installer' -Action {
        [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
        $downloadIsValid = $false
        if (Test-Path -LiteralPath $downloadPath -PathType Leaf) {
            try {
                $existingHash = (Get-FileHash -LiteralPath $downloadPath -Algorithm SHA256).Hash.ToLowerInvariant()
                $existingSignature = Get-AuthenticodeSignature -FilePath $downloadPath
                $downloadIsValid = ($existingHash -eq $installerSha256 -and
                    $existingSignature.Status -eq 'Valid' -and
                    $existingSignature.SignerCertificate.Subject -match 'Python Software Foundation')
            }
            catch {
                $downloadIsValid = $false
            }
        }

        if (-not $downloadIsValid) {
            Remove-Item -LiteralPath $downloadPath -Force -ErrorAction SilentlyContinue
            Invoke-WebRequest -Uri $installerUrl -OutFile $downloadPath -UseBasicParsing -ErrorAction Stop
        }

        if (-not (Test-Path -LiteralPath $downloadPath -PathType Leaf)) {
            throw "Python installer download did not create a file at '$downloadPath'."
        }
        $hash = (Get-FileHash -LiteralPath $downloadPath -Algorithm SHA256).Hash.ToLowerInvariant()
        if ($hash -ne $installerSha256) {
            throw "Checksum mismatch. Expected $installerSha256; got $hash."
        }
        $signature = Get-AuthenticodeSignature -FilePath $downloadPath
        if ($signature.Status -ne 'Valid' -or $signature.SignerCertificate.Subject -notmatch 'Python Software Foundation') {
            throw 'The downloaded installer signature is not valid or is not from Python Software Foundation.'
        }
    }

    if ($pythonInstallerReady) {
        $pythonInstallSucceeded = Invoke-SetupStep -Name "Install or repair Python $pythonVersion runtime" -Action {
            $arguments = '/quiet InstallAllUsers=0 PrependPath=0 Include_launcher=0 Include_pip=1 Include_tcltk=1 Include_test=0 Include_doc=1 Include_tools=0 TargetDir="' + $runtimeDir + '"'
            $process = Start-Process -FilePath $downloadPath -ArgumentList $arguments -Wait -PassThru -ErrorAction Stop
            if ($process.ExitCode -ne 0) {
                throw "Python setup returned exit code $($process.ExitCode)."
            }
            if (-not (Test-Path -LiteralPath $pythonExe -PathType Leaf)) {
                throw "Python setup returned success but expected runtime file is missing: $pythonExe"
            }
            $versionOutput = & $pythonExe --version 2>&1
            $versionExitCode = $LASTEXITCODE
            if ($versionExitCode -ne 0 -or ([string]$versionOutput).Trim() -ne "Python $pythonVersion") {
                throw "Expected Python $pythonVersion at $pythonExe; received '$versionOutput' (exit $versionExitCode)."
            }
        }
    } else {
        $pythonInstallSucceeded = $false
        $failures.Add('Python runtime installation skipped because the installer download or validation failed.')
    }

    # Try downstream steps regardless of Python install status, as requested. They are
    # independently logged; missing runtime is reported as an error instead of hidden.
    $requirements = Join-Path $InstallDir 'requirements.txt'
    $packagesSucceeded = Invoke-SetupStep -Name 'Force reinstall pinned Python requirements' -Action {
        if (-not (Test-Path -LiteralPath $pythonExe -PathType Leaf)) {
            throw "Python executable is unavailable: $pythonExe"
        }
        if (-not (Test-Path -LiteralPath $requirements -PathType Leaf)) {
            throw "Requirements file not found: $requirements"
        }
        & $pythonExe -m pip install --disable-pip-version-check --upgrade --force-reinstall --no-cache-dir -r $requirements
        if ($LASTEXITCODE -ne 0) {
            throw "pip returned exit code $LASTEXITCODE."
        }
    }

    $chromiumSucceeded = Invoke-SetupStep -Name 'Install or overwrite Playwright Chromium' -Action {
        if (-not (Test-Path -LiteralPath $pythonExe -PathType Leaf)) {
            throw "Python executable is unavailable: $pythonExe"
        }
        & $pythonExe -m playwright install --force chromium
        if ($LASTEXITCODE -ne 0) {
            throw "Playwright Chromium installation returned exit code $LASTEXITCODE."
        }
    }

    $validationSucceeded = Invoke-SetupStep -Name 'Validate required imports' -Action {
        if (-not (Test-Path -LiteralPath $pythonExe -PathType Leaf)) {
            throw "Python executable is unavailable: $pythonExe"
        }
        & $pythonExe -c "import playwright, openpyxl, pdfplumber, nodriver, bs4; print('All required packages are available.')"
        if ($LASTEXITCODE -ne 0) {
            throw "Python import validation returned exit code $LASTEXITCODE."
        }
    }

    if (-not (Test-Path -LiteralPath $pythonwExe -PathType Leaf)) {
        $failures.Add("GUI runtime is missing: $pythonwExe")
        Write-Host "ERROR: GUI runtime is missing: $pythonwExe" -ForegroundColor Red
    }

    Write-Host "`n================ SETUP SUMMARY ================"
    if ($failures.Count -eq 0) {
        Write-Host 'RESULT: SUCCESS - Python, pinned packages, Chromium, and imports were verified.' -ForegroundColor Green
    } else {
        Write-Host "RESULT: INCOMPLETE - $($failures.Count) issue(s) occurred." -ForegroundColor Red
        foreach ($failure in $failures) {
            Write-Host " - $failure" -ForegroundColor Red
        }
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

try {
    Start-Process -FilePath 'notepad.exe' -ArgumentList ('"' + $logPath + '"') | Out-Null
}
catch {
    Write-Host "Could not open Notepad automatically. Open the log manually: $logPath" -ForegroundColor Yellow
}

if ($failures.Count -gt 0) {
    exit 1
}
exit 0
