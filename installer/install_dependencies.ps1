param(
    [Parameter(Mandatory = $true)]
    [string]$InstallDir
)

$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
$logPath = Join-Path $env:TEMP 'CarrierSchedulePC-setup.log'
Start-Transcript -Path $logPath -Append | Out-Null

function Get-RegisteredPythonInstallDir {
    $registryPaths = @(
        'HKCU:\Software\Python\PythonCore\3.12\InstallPath',
        'HKLM:\Software\Python\PythonCore\3.12\InstallPath',
        'HKLM:\Software\WOW6432Node\Python\PythonCore\3.12\InstallPath'
    )

    foreach ($registryPath in $registryPaths) {
        $key = Get-Item -LiteralPath $registryPath -ErrorAction SilentlyContinue
        if ($null -ne $key) {
            $registeredDir = $key.GetValue('')
            if ($registeredDir) {
                return [IO.Path]::GetFullPath([string]$registeredDir).TrimEnd('\')
            }
        }
    }
    return $null
}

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
    return ([string]$versionOutput).Trim() -eq "Python $ExpectedVersion"
}

try {
    Write-Host 'CarrierSchedulePC setup: preparing the private Python runtime and browser.'
    Write-Host 'An internet connection is required for Python packages and Playwright Chromium.'

    $pythonVersion = '3.12.10'
    $installerUrl = 'https://www.python.org/ftp/python/3.12.10/python-3.12.10-amd64.exe'
    $installerSha256 = '67b5635e80ea51072b87941312d00ec8927c4db9ba18938f7ad2d27b328b95fb'
    $runtimeDir = Join-Path $InstallDir 'runtime\python'
    $pythonExe = Join-Path $runtimeDir 'python.exe'
    $downloadPath = Join-Path $env:TEMP 'CarrierSchedulePC-python-3.12.10-amd64.exe'

    New-Item -ItemType Directory -Force -Path $runtimeDir | Out-Null

    if (-not (Test-PrivatePythonRuntime -PythonExe $pythonExe -ExpectedVersion $pythonVersion)) {
        # A previous setup may have removed the private runtime files but left Python's
        # per-user registration behind. In that case the installer can report success
        # without restoring python.exe. Only uninstall that stale registration when it
        # points to this application's private runtime; never remove another Python install.
        $registeredDir = Get-RegisteredPythonInstallDir
        $normalizedRuntimeDir = [IO.Path]::GetFullPath($runtimeDir).TrimEnd('\')
        if ($registeredDir -and $registeredDir.Equals($normalizedRuntimeDir, [StringComparison]::OrdinalIgnoreCase)) {
            Write-Host 'Removing the incomplete private Python registration before repairing it ...'
            [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
            Invoke-WebRequest -Uri $installerUrl -OutFile $downloadPath -UseBasicParsing
            $actualHash = (Get-FileHash -LiteralPath $downloadPath -Algorithm SHA256).Hash.ToLowerInvariant()
            if ($actualHash -ne $installerSha256) {
                throw "Python installer checksum mismatch. Expected $installerSha256; got $actualHash. The downloaded file was rejected."
            }
            $signature = Get-AuthenticodeSignature -FilePath $downloadPath
            if ($signature.Status -ne 'Valid' -or $signature.SignerCertificate.Subject -notmatch 'Python Software Foundation') {
                throw 'The downloaded Python installer does not have a valid Python Software Foundation signature.'
            }
            $uninstall = Start-Process -FilePath $downloadPath -ArgumentList '/uninstall /quiet' -Wait -PassThru
            if ($uninstall.ExitCode -ne 0) {
                throw "Could not remove the incomplete private Python installation (exit code $($uninstall.ExitCode))."
            }
        }

        if (-not (Test-Path -LiteralPath $downloadPath -PathType Leaf)) {
            Write-Host "Downloading Python $pythonVersion from python.org ..."
            [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
            Invoke-WebRequest -Uri $installerUrl -OutFile $downloadPath -UseBasicParsing
        }

        $actualHash = (Get-FileHash -LiteralPath $downloadPath -Algorithm SHA256).Hash.ToLowerInvariant()
        if ($actualHash -ne $installerSha256) {
            throw "Python installer checksum mismatch. Expected $installerSha256; got $actualHash. The downloaded file was rejected."
        }

        $signature = Get-AuthenticodeSignature -FilePath $downloadPath
        if ($signature.Status -ne 'Valid' -or $signature.SignerCertificate.Subject -notmatch 'Python Software Foundation') {
            throw 'The downloaded Python installer does not have a valid Python Software Foundation signature.'
        }

        Write-Host "Installing Python $pythonVersion into the application's private runtime ..."
        $arguments = '/quiet InstallAllUsers=0 PrependPath=0 Include_launcher=0 Include_pip=1 Include_tcltk=1 Include_test=0 TargetDir="' + $runtimeDir + '"'
        $process = Start-Process -FilePath $downloadPath -ArgumentList $arguments -Wait -PassThru
        if ($process.ExitCode -ne 0) {
            throw "Python installation failed with exit code $($process.ExitCode)."
        }
        Remove-Item -LiteralPath $downloadPath -Force -ErrorAction SilentlyContinue
    }
    else {
        Write-Host "Using existing private runtime: Python $pythonVersion"
    }

    if (-not (Test-PrivatePythonRuntime -PythonExe $pythonExe -ExpectedVersion $pythonVersion)) {
        $registeredDir = Get-RegisteredPythonInstallDir
        throw "Python installer completed but the expected private runtime was not usable at '$pythonExe'. Registered Python 3.12 location: '$registeredDir'. Check the setup log and retry the installer."
    }
    Write-Host "Using Python $pythonVersion"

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
