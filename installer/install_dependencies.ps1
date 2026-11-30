param(
    [Parameter(Mandatory = $true)]
    [string]$InstallDir
)

$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
$logPath = Join-Path $env:TEMP 'CarrierSchedulePC-setup.log'
Start-Transcript -Path $logPath -Append | Out-Null

function Test-PrivatePythonRuntime {
    param(
        [string]$PythonExe,
        [string]$ExpectedVersion
    )

    if (-not (Test-Path -LiteralPath $PythonExe -PathType Leaf)) {
        return $false
    }

    $versionOutput = & $PythonExe --version 2>&1
    if ($LASTEXITCODE -ne 0) {
        return $false
    }

    return ([string]$versionOutput).Trim() -match ('^Python ' + [regex]::Escape($ExpectedVersion) + '([ .]|$)')
}

function Test-Download {
    param(
        [string]$Path,
        [string]$ExpectedSha256
    )

    if (-not (Test-Path -LiteralPath $Path -PathType Leaf)) {
        return $false
    }

    $actualHash = (Get-FileHash -LiteralPath $Path -Algorithm SHA256).Hash.ToLowerInvariant()
    if ($actualHash -ne $ExpectedSha256) {
        Remove-Item -LiteralPath $Path -Force -ErrorAction SilentlyContinue
        return $false
    }

    $signature = Get-AuthenticodeSignature -FilePath $Path
    return ($signature.Status -eq 'Valid' -and $signature.SignerCertificate.Subject -match 'Python Software Foundation')
}

try {
    Write-Host 'CarrierSchedulePC setup: preparing the private Python runtime and browser.'
    Write-Host 'An internet connection is required for Python packages and Playwright Chromium.'

    $pythonVersion = '3.12.10'
    $installerUrl = 'https://www.python.org/ftp/python/3.12.10/python-3.12.10-amd64.exe'
    $installerSha256 = '67b5635e80ea51072b87941312d00ec8927c4db9ba18938f7ad2d27b328b95fb'
    $runtimeDir = Join-Path $InstallDir 'runtime\python'
    $pythonExe = Join-Path $runtimeDir 'python.exe'
    $pythonwExe = Join-Path $runtimeDir 'pythonw.exe'
    $downloadPath = Join-Path $env:TEMP 'CarrierSchedulePC-python-3.12.10-amd64.exe'

    New-Item -ItemType Directory -Force -Path $runtimeDir | Out-Null

    if (-not (Test-PrivatePythonRuntime -PythonExe $pythonExe -ExpectedVersion $pythonVersion)) {
        Write-Host 'Python private runtime is missing or damaged; repairing it ...'

        if (-not (Test-Download -Path $downloadPath -ExpectedSha256 $installerSha256)) {
            Write-Host "Downloading Python $pythonVersion from python.org ..."
            [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
            Invoke-WebRequest -Uri $installerUrl -OutFile $downloadPath -UseBasicParsing
        }

        if (-not (Test-Download -Path $downloadPath -ExpectedSha256 $installerSha256)) {
            throw 'The downloaded Python installer failed its checksum or Python Software Foundation signature validation.'
        }

        # Never invoke /uninstall: stale MSI registration can fail and is unrelated to
        # this application's private runtime. A clean private TargetDir is more reliable.
        if (Test-Path -LiteralPath $runtimeDir) {
            Get-ChildItem -LiteralPath $runtimeDir -Force -ErrorAction SilentlyContinue |
                Remove-Item -Recurse -Force -ErrorAction SilentlyContinue
        }
        New-Item -ItemType Directory -Force -Path $runtimeDir | Out-Null

        $arguments = '/quiet InstallAllUsers=0 PrependPath=0 Include_launcher=0 Include_pip=1 Include_tcltk=1 Include_test=0 Include_doc=0 Include_tools=0 TargetDir="' + $runtimeDir + '"'
        $process = Start-Process -FilePath $downloadPath -ArgumentList $arguments -Wait -PassThru
        if ($process.ExitCode -ne 0) {
            throw "Python installation failed with exit code $($process.ExitCode)."
        }

        if (-not (Test-PrivatePythonRuntime -PythonExe $pythonExe -ExpectedVersion $pythonVersion)) {
            throw "Python installer completed but '$pythonExe' is missing or reports the wrong version. No stale global Python installation was modified."
        }

        Remove-Item -LiteralPath $downloadPath -Force -ErrorAction SilentlyContinue
    }
    else {
        Write-Host "Using existing private runtime: Python $pythonVersion"
    }

    if (-not (Test-Path -LiteralPath $pythonwExe -PathType Leaf)) {
        throw "Python runtime is incomplete: '$pythonwExe' was not found."
    }

    $requirements = Join-Path $InstallDir 'requirements.txt'
    if (-not (Test-Path -LiteralPath $requirements -PathType Leaf)) {
        throw "Required package list was not found: $requirements"
    }

    Write-Host 'Installing or verifying the pinned application packages ...'
    & $pythonExe -m pip install --disable-pip-version-check -r $requirements
    if ($LASTEXITCODE -ne 0) {
        throw 'Python package installation or verification failed. Check your internet connection and the setup log.'
    }

    Write-Host 'Installing or verifying Playwright Chromium ...'
    & $pythonExe -m playwright install chromium
    if ($LASTEXITCODE -ne 0) {
        throw 'Playwright Chromium installation failed. Check your internet connection and the setup log.'
    }

    Write-Host 'Checking required Python packages ...'
    & $pythonExe -c "import playwright, openpyxl, pdfplumber, nodriver, bs4; print('All required packages are available.')"
    if ($LASTEXITCODE -ne 0) {
        throw 'The final dependency check failed.'
    }

    Write-Host 'Setup complete. Use the Start menu shortcut to launch CarrierSchedulePC.'
    exit 0
}
catch {
    Write-Host ''
    Write-Host "SETUP FAILED: $($_.Exception.Message)" -ForegroundColor Red
    Write-Host "Details are recorded in $logPath"
    exit 1
}
finally {
    Stop-Transcript | Out-Null
}
