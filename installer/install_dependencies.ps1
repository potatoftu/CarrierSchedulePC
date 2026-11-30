param(
    [Parameter(Mandatory = $true)]
    [string]$InstallDir
)

$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
$logPath = Join-Path $env:TEMP 'CarrierSchedulePC-setup.log'
Start-Transcript -Path $logPath -Append | Out-Null

try {
    Write-Host 'CarrierSchedulePC setup: preparing the private Python runtime and browser.'
    Write-Host 'An internet connection is required for Python packages and Playwright Chromium.'

    $pythonVersion = '3.12.10'
    $installerUrl = 'https://www.python.org/ftp/python/3.12.10/python-3.12.10-amd64.exe'
    $installerSha256 = '67b5635e80ea51072b87941312d00ec8927c4db9ba18938f7ad2d27b328b95fb'
    $runtimeDir = Join-Path $InstallDir 'runtime\python'
    $pythonExe = Join-Path $runtimeDir 'python.exe'

    if (-not (Test-Path -LiteralPath $pythonExe)) {
        $downloadPath = Join-Path $env:TEMP 'CarrierSchedulePC-python-3.12.10-amd64.exe'
        Write-Host "Downloading Python $pythonVersion from python.org ..."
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

        New-Item -ItemType Directory -Force -Path $runtimeDir | Out-Null
        $arguments = '/quiet InstallAllUsers=0 PrependPath=0 Include_launcher=0 Include_pip=1 Include_tcltk=1 Include_test=0 TargetDir="' + $runtimeDir + '"'
        $process = Start-Process -FilePath $downloadPath -ArgumentList $arguments -Wait -PassThru
        if ($process.ExitCode -ne 0) {
            throw "Python installation failed with exit code $($process.ExitCode)."
        }
        Remove-Item -LiteralPath $downloadPath -Force -ErrorAction SilentlyContinue
    }

    if (-not (Test-Path -LiteralPath $pythonExe)) {
        throw "Python runtime was not found at $pythonExe."
    }
    $versionOutput = & $pythonExe --version 2>&1
    if ($LASTEXITCODE -ne 0 -or ($versionOutput -notmatch '^Python 3\.12\.')) {
        throw "Unexpected Python runtime version: $versionOutput. Expected Python 3.12.x."
    }
    Write-Host "Using $versionOutput"

    $requirements = Join-Path $InstallDir 'requirements.txt'
    Write-Host 'Installing application packages ...'
    & $pythonExe -m pip install --disable-pip-version-check -r $requirements
    if ($LASTEXITCODE -ne 0) {
        throw 'Python package installation failed. Check your internet connection and the setup log.'
    }

    Write-Host 'Installing Playwright Chromium ...'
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
