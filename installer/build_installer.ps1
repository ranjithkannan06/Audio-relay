<#
.SYNOPSIS
    Builds and publishes MultiAudio.App and compiles the Inno Setup installer.

.DESCRIPTION
    1. Publishes MultiAudio.App as self-contained single-file win-x64 Release binary to installer/dist/MultiAudio.exe.
    2. Searches for Inno Setup compiler (iscc.exe) in PATH, ${env:ProgramFiles(x86)}\Inno Setup 6\iscc.exe, and ${env:ProgramFiles}\Inno Setup 6\iscc.exe.
    3. If iscc.exe is missing, publishes the WPF installer.
    4. If iscc.exe is found, compiles installer/MultiAudio.iss to produce installer/Output/MultiAudio-Setup.exe.
#>

[CmdletBinding()]
param(
    [switch]$BundleDriver,
    [switch]$UseInnoSetup,
    [switch]$StableRelease,
    [string]$SigningThumbprint,
    [uri]$TimestampServer
)

$ErrorActionPreference = 'Stop'
if ($StableRelease -and (!$SigningThumbprint -or !$TimestampServer)) {
    throw "Stable builds require a signing thumbprint and timestamp server."
}

function Set-MultiAudioSignature([string]$Path) {
    if (!$SigningThumbprint) { return }
    if (!$TimestampServer -or $TimestampServer.Scheme -ne 'https') {
        throw "Specify an HTTPS timestamp server for signed releases."
    }
    $certificate = Get-Item -LiteralPath "Cert:\CurrentUser\My\$SigningThumbprint"
    if (!$certificate.HasPrivateKey) { throw "The signing certificate has no private key." }
    $result = Set-AuthenticodeSignature -LiteralPath $Path -Certificate $certificate -HashAlgorithm SHA256 -TimestampServer $TimestampServer.AbsoluteUri
    $result = Get-AuthenticodeSignature -LiteralPath $Path
    if ($result.Status -ne 'Valid' -or !$result.TimeStamperCertificate -or $result.SignerCertificate.Thumbprint -ne $certificate.Thumbprint) {
        throw "Could not verify timestamped signature on $Path."
    }
}

$ScriptDir = $PSScriptRoot
$RepoRoot = (Resolve-Path "$ScriptDir\..").Path
$ProjectFile = Join-Path $RepoRoot "MultiAudio\MultiAudio.App\MultiAudio.App.csproj"
$DistDir = Join-Path $ScriptDir "dist"
$OutputDir = Join-Path $ScriptDir "Output"
$TargetExe = Join-Path $DistDir "MultiAudio.exe"
$IssFile = Join-Path $ScriptDir "MultiAudio.iss"

Write-Host "=== MultiAudio Installer Build Automation ===" -ForegroundColor Cyan
Write-Host "Repository Root: $RepoRoot"
Write-Host "Project File:    $ProjectFile"
Write-Host "Target Binary:   $TargetExe"
Write-Host "ISS Script:      $IssFile"
Write-Host ""

if (-not (Test-Path $ProjectFile)) {
    Write-Error "Project file not found at: $ProjectFile"
    exit 1
}

# 1. Publish MultiAudio.App as self-contained single-file win-x64 Release binary
Write-Host "[1/4] Publishing MultiAudio.App (Release, win-x64, self-contained single-file)..." -ForegroundColor Cyan


if (-not (Test-Path $DistDir)) {
    New-Item -ItemType Directory -Path $DistDir -Force | Out-Null
}

$TempPublishDir = Join-Path $DistDir "_temp_publish"
if (Test-Path $TempPublishDir) {
    Remove-Item -Recurse -Force $TempPublishDir -ErrorAction SilentlyContinue
}
if (Test-Path $TempPublishDir) {
    Start-Sleep -Milliseconds 500
    Remove-Item -Recurse -Force $TempPublishDir -ErrorAction SilentlyContinue
}
New-Item -ItemType Directory -Path $TempPublishDir -Force | Out-Null

try {
    Write-Host "Executing dotnet publish on $ProjectFile..."
    & dotnet publish "$ProjectFile" "-p:BundleDriver=$($BundleDriver.IsPresent)" `
        -c Release `
        -r win-x64 `
        --self-contained true `
        "-p:PublishSingleFile=true" `
        "-p:IncludeNativeLibrariesForSelfExtract=true" `
        "-p:EnableCompressionInSingleFile=true" `
        -o "$TempPublishDir"

    if ($LASTEXITCODE -ne 0) {
        Write-Error "dotnet publish failed with exit code $LASTEXITCODE"
        exit $LASTEXITCODE
    }

    # Find published executable in temp folder
    $publishedExe = Get-ChildItem -Path $TempPublishDir -Filter "*.exe" | Select-Object -First 1
    if (-not $publishedExe) {
        Write-Error "Published executable not found in $TempPublishDir"
        exit 1
    }

    Set-MultiAudioSignature $publishedExe.FullName
    # Move/Copy to installer/dist/MultiAudio.exe and dist/windows/MultiAudio.exe
    Copy-Item -Path $publishedExe.FullName -Destination $TargetExe -Force
    $RootWinDistDir = Join-Path $RepoRoot "dist\windows"
    if (-not (Test-Path $RootWinDistDir)) {
        New-Item -ItemType Directory -Path $RootWinDistDir -Force | Out-Null
    }
    $RootWinExe = Join-Path $RootWinDistDir "MultiAudio.exe"
    Copy-Item -Path $publishedExe.FullName -Destination $RootWinExe -Force
    Write-Host "Published single-file binary to: $TargetExe and $RootWinExe" -ForegroundColor Green
    $fileItem = Get-Item $TargetExe
    Write-Host ("Binary size: {0:N2} MB" -f ($fileItem.Length / 1MB)) -ForegroundColor Green

    # Detect offline driver pack if present in installer directory
    $offlineDriver = Get-ChildItem -Path $ScriptDir -Filter "VBCABLE_Driver_Pack*.zip" | Select-Object -First 1
    if ($offlineDriver) {
        Copy-Item -Path $offlineDriver.FullName -Destination $DistDir -Force
        Write-Host "Included offline driver pack in dist: $($offlineDriver.Name)" -ForegroundColor Green
    }
}
finally {
    if (Test-Path $TempPublishDir) {
        Remove-Item -Recurse -Force $TempPublishDir -ErrorAction SilentlyContinue
    }
}

# 2. Search for Inno Setup compiler (iscc.exe)
Write-Host "`n[2/4] Searching for Inno Setup 6 compiler (iscc.exe)..." -ForegroundColor Cyan

$isccPath = $null

# Check PATH
$whereCmd = Get-Command "iscc.exe" -ErrorAction SilentlyContinue
if ($whereCmd) {
    $isccPath = $whereCmd.Source
    Write-Host "Found iscc.exe in PATH: $isccPath" -ForegroundColor Green
}

# Check ${env:ProgramFiles(x86)}\Inno Setup 6\iscc.exe
if (-not $isccPath) {
    $p86 = Join-Path ${env:ProgramFiles(x86)} "Inno Setup 6\iscc.exe"
    if (Test-Path $p86) {
        $isccPath = $p86
        Write-Host "Found iscc.exe in Program Files (x86): $isccPath" -ForegroundColor Green
    }
}

# Check ${env:ProgramFiles}\Inno Setup 6\iscc.exe
if (-not $isccPath) {
    $p64 = Join-Path ${env:ProgramFiles} "Inno Setup 6\iscc.exe"
    if (Test-Path $p64) {
        $isccPath = $p64
        Write-Host "Found iscc.exe in Program Files: $isccPath" -ForegroundColor Green
    }
}

# Check per-user ${env:LOCALAPPDATA}\Programs\Inno Setup 6\iscc.exe
if (-not $isccPath) {
    $pUser = Join-Path $env:LOCALAPPDATA "Programs\Inno Setup 6\iscc.exe"
    if (Test-Path $pUser) {
        $isccPath = $pUser
        Write-Host "Found iscc.exe in LocalAppData: $isccPath" -ForegroundColor Green
    }
}

# 3. Compile installer/Output/MultiAudio-Setup.exe (using Inno Setup 6 if available, otherwise native MultiAudio.Setup)
if (-not (Test-Path $OutputDir)) {
    New-Item -ItemType Directory -Path $OutputDir -Force | Out-Null
}

$setupExe = Join-Path $OutputDir "MultiAudio-Setup.exe"
$RootWinSetupExe = Join-Path $RepoRoot "dist\windows\MultiAudio-Setup.exe"

if (!$UseInnoSetup -or !$isccPath) {
    Write-Host "`n[3/4] Building native Windows installer (MultiAudio.Setup)..." -ForegroundColor Cyan

    $SetupProjectFile = Join-Path $RepoRoot "MultiAudio\MultiAudio.Setup\MultiAudio.Setup.csproj"
    if (-not (Test-Path $SetupProjectFile)) {
        Write-Error "Setup project file not found at: $SetupProjectFile"
        exit 1
    }

    $TempSetupDir = Join-Path $OutputDir "_temp_setup"
    if (Test-Path $TempSetupDir) {
        Remove-Item -Recurse -Force $TempSetupDir -ErrorAction SilentlyContinue
    }
    New-Item -ItemType Directory -Path $TempSetupDir -Force | Out-Null

    try {
        & dotnet publish "$SetupProjectFile" `
            -c Release `
            -r win-x64 `
            --self-contained true `
            "-p:PublishSingleFile=true" `
            "-p:IncludeNativeLibrariesForSelfExtract=true" `
            "-p:EnableCompressionInSingleFile=true" `
            -o "$TempSetupDir"

        if ($LASTEXITCODE -ne 0) {
            Write-Error "dotnet publish for MultiAudio.Setup failed with exit code $LASTEXITCODE"
            exit $LASTEXITCODE
        }

        $builtSetup = Get-ChildItem -Path $TempSetupDir -Filter "*.exe" | Select-Object -First 1
        if (-not $builtSetup) {
            Write-Error "Built setup executable not found in $TempSetupDir"
            exit 1
        }

        Copy-Item -Path $builtSetup.FullName -Destination $setupExe -Force
    }
    finally {
        if (Test-Path $TempSetupDir) {
            Remove-Item -Recurse -Force $TempSetupDir -ErrorAction SilentlyContinue
        }
    }
}
else {
    Write-Host "`n[4/4] Compiling installer using $isccPath..." -ForegroundColor Cyan
    Write-Host "Executing: & `"$isccPath`" `"/O$OutputDir`" `"/FMultiAudio-Setup`" `"$IssFile`""
    & $isccPath "/O$OutputDir" "/FMultiAudio-Setup" "$IssFile"

    if ($LASTEXITCODE -ne 0) {
        Write-Error "Inno Setup compilation failed with exit code $LASTEXITCODE"
        exit $LASTEXITCODE
    }

}

if (Test-Path $setupExe) {
    Set-MultiAudioSignature $setupExe
    Copy-Item -LiteralPath $setupExe -Destination $RootWinSetupExe -Force
    $setupItem = Get-Item $setupExe
    Write-Host ""
    Write-Host "================================================================================" -ForegroundColor Green
    Write-Host " INSTALLER CREATED SUCCESSFULLY!" -ForegroundColor Green
    Write-Host "================================================================================" -ForegroundColor Green
    Write-Host "Installer package: $setupExe" -ForegroundColor Green
    Write-Host "Mirrored package:  $RootWinSetupExe" -ForegroundColor Green
    Write-Host ("Installer size:    {0:N2} MB" -f ($setupItem.Length / 1MB)) -ForegroundColor Green
    Write-Host "================================================================================" -ForegroundColor Green
    exit 0
} else {
    Write-Error "Installer executable was not found at: $setupExe"
    exit 1
}
