[CmdletBinding()]
param(
    [ValidateSet('prepare','create','build','package','all','install','launch','desktop')]
    [string]$Stage = 'all',
    [string]$ToolchainRoot = (Join-Path $env:LOCALAPPDATA 'km_full'),
    [string]$IdentityFile = '',
    [string]$LibraryVersion = '',
    [int]$Edition = 0,
    [string]$Serial = 'emulator-5580',
    [string]$Python = '',
    [switch]$SetupVenv,
    [switch]$SkipPrepare,
    [switch]$SkipAudit
)
$ErrorActionPreference = 'Stop'

function Resolve-UpstreamRepo {
    param([string]$SubmoduleName, [string[]]$SiblingFallbacks, [string]$Marker)
    $candidates = @((Join-Path $PSScriptRoot $SubmoduleName))
    $parent = Split-Path -Parent $PSScriptRoot
    foreach ($fb in $SiblingFallbacks) {
        $candidates += (Join-Path $parent $fb)
    }
    foreach ($cand in $candidates) {
        if (Test-Path -LiteralPath (Join-Path $cand $Marker)) {
            return [IO.Path]::GetFullPath($cand)
        }
    }
    throw "Cannot locate $SubmoduleName checkout (looked for $Marker). Run: git submodule update --init --recursive"
}

$ToolchainRoot = [IO.Path]::GetFullPath($ToolchainRoot).TrimEnd('\')
$temporaryRoot = [IO.Path]::GetFullPath([IO.Path]::GetTempPath()).TrimEnd('\')
if (($ToolchainRoot + '\').StartsWith($temporaryRoot + '\', [StringComparison]::OrdinalIgnoreCase)) {
    throw 'ToolchainRoot must not be inside the temporary directory (%TEMP%); choose a persistent path such as C:\km_full.'
}

$appRepo = Resolve-UpstreamRepo -SubmoduleName 'Kana_memory' -SiblingFallbacks @('Kana_memory', 'kana_memory_public') -Marker 'clean-source-manifest.json'
$corelibRepo = Resolve-UpstreamRepo -SubmoduleName 'kana_memory_corelib' -SiblingFallbacks @('kana_memory_corelib') -Marker 'tools\build_public_pack.py'

$releaseConfig = Get-Content -LiteralPath (Join-Path $PSScriptRoot 'config\release.json') -Raw -Encoding UTF8 | ConvertFrom-Json
if (-not $LibraryVersion) { $LibraryVersion = [string]$releaseConfig.library_version }
if ($Edition -le 0) { $Edition = [int]$releaseConfig.edition }

if ($SetupVenv) {
    $venvDir = Join-Path $PSScriptRoot '.venv'
    $venvPy = Join-Path $venvDir 'Scripts\python.exe'
    $basePy = if ($Python) { $Python } else { 'python' }
    if (-not (Test-Path -LiteralPath $venvPy -PathType Leaf)) {
        Write-Host "[setup] Creating virtual environment at $venvDir ..."
        & $basePy -m venv $venvDir
        if ($LASTEXITCODE -ne 0) { throw 'Failed to create virtual environment.' }
    }
    $lockFile = Join-Path $appRepo 'environment\windows-py313.lock.txt'
    Write-Host "[setup] Installing locked build dependencies from $lockFile ..."
    & $venvPy -m pip install -r $lockFile
    if ($LASTEXITCODE -ne 0) { throw 'Failed to install locked build dependencies.' }
    & $venvPy -X utf8 (Join-Path $appRepo 'tools\build_environment.py') --host
    if ($LASTEXITCODE -ne 0) { throw 'Host build environment verification failed.' }
    $Python = $venvPy
}

$pyExe = if ($Python) {
    $Python
} elseif (Test-Path -LiteralPath (Join-Path $PSScriptRoot '.venv\Scripts\python.exe') -PathType Leaf) {
    Join-Path $PSScriptRoot '.venv\Scripts\python.exe'
} elseif (Test-Path -LiteralPath (Join-Path $appRepo '.venv\Scripts\python.exe') -PathType Leaf) {
    Join-Path $appRepo '.venv\Scripts\python.exe'
} else {
    'python'
}

if (-not $IdentityFile) { $IdentityFile = Join-Path $PSScriptRoot 'config\build_identity.json' }
$IdentityFile = [IO.Path]::GetFullPath($IdentityFile)
$contentRoot = Join-Path $PSScriptRoot 'build\resources'
$distRoot = Join-Path $PSScriptRoot 'dist'

if (-not $SkipPrepare) {
    Write-Host "[1/3] Materializing full ContentRoot and packaging .kmlib (library_version=$LibraryVersion, edition=$Edition) ..."
    & $pyExe -X utf8 (Join-Path $PSScriptRoot 'build.py') prepare `
        --app-repo $appRepo `
        --corelib-repo $corelibRepo `
        --identity-file $IdentityFile `
        --resources-out $contentRoot `
        --dist-out $distRoot `
        --library-version $LibraryVersion `
        --edition $Edition
    if ($LASTEXITCODE -ne 0) { throw 'Content preparation failed.' }
} elseif (-not (Test-Path -LiteralPath (Join-Path $contentRoot 'teaching_content.sqlite3') -PathType Leaf)) {
    throw "-SkipPrepare was specified, but ContentRoot is missing: $contentRoot"
}

if ($Stage -eq 'prepare') {
    Write-Host "Prepared ContentRoot at $contentRoot and .kmlib in $distRoot"
    exit 0
}

if ($Stage -eq 'desktop') {
    Write-Host "[2/2] Launching KanaMemory desktop preview with full ContentRoot ..."
    $runAppScript = Join-Path $appRepo 'environment\run_app.ps1'
    & $runAppScript -Stage desktop -IdentityFile $IdentityFile -ContentRoot $contentRoot -ToolchainRoot $ToolchainRoot -Python $pyExe
    if ($LASTEXITCODE -ne 0) { throw 'Desktop launch failed.' }
    exit 0
}

$buildScript = Join-Path $appRepo 'environment\build_personal_app.ps1'
$gradleFile = Join-Path $ToolchainRoot 'app\build\kanamemory\android\gradle\app\build.gradle'
$identJson = & $pyExe -X utf8 (Join-Path $appRepo 'tools\app_build_identity.py') read (Join-Path $appRepo 'app') --identity-file $IdentityFile
if ($LASTEXITCODE -ne 0) { throw 'Failed to read app build identity.' }
$ident = $identJson | ConvertFrom-Json

$needsCreate = -not (Test-Path -LiteralPath $gradleFile -PathType Leaf)
if (-not $needsCreate) {
    $gradleText = Get-Content -LiteralPath $gradleFile -Raw -Encoding UTF8
    if ($gradleText -notmatch ("applicationId\s+['""]" + [regex]::Escape($ident.package_id) + "['""]")) {
        Write-Host "[2/3] Existing Gradle project has a different applicationId; cleaning stale project and re-running 'create' for $($ident.package_id) ..."
        $staleBuild = Join-Path $ToolchainRoot 'app\build\kanamemory'
        if (Test-Path -LiteralPath $staleBuild) { Remove-Item -LiteralPath $staleBuild -Recurse -Force }
        $needsCreate = $true
    }
}
$stagesToRun = switch ($Stage) {
    'all' {
        if ($needsCreate) {
            @('create', 'build', 'package')
        } else {
            @('build', 'package')
        }
    }
    default { @($Stage) }
}

foreach ($s in $stagesToRun) {
    Write-Host "[2/3] Running Kana_memory Android stage '$s' (ToolchainRoot=$ToolchainRoot) ..."
    & $buildScript -Stage $s -IdentityFile $IdentityFile -ContentRoot $contentRoot -ToolchainRoot $ToolchainRoot -Serial $Serial -Python $pyExe
    if ($LASTEXITCODE -ne 0) { throw "Android stage '$s' failed." }
}

if ($stagesToRun -contains 'package') {
    Write-Host '[3/3] Auditing and delivering packaged full-content APK into dist/ ...'

    $apkCandidates = @(
        (Join-Path $ToolchainRoot "app\dist\$($ident.apk_name)"),
        (Join-Path $appRepo "environment\artifacts\$($ident.apk_name)")
    )
    $srcApk = $null
    foreach ($cand in $apkCandidates) {
        if (Test-Path -LiteralPath $cand -PathType Leaf) {
            $srcApk = $cand
            break
        }
    }
    if (-not $srcApk) {
        throw "Packaged APK not found in expected output paths: $($apkCandidates -join ', ')"
    }

    New-Item -ItemType Directory -Force -Path $distRoot | Out-Null
    $dstApk = Join-Path $distRoot $ident.apk_name

    if (-not $SkipAudit) {
        $sdkBuildToolsRoot = Join-Path $ToolchainRoot 'briefcase\tools\android_sdk\build-tools'
        $btDir = Get-ChildItem -LiteralPath $sdkBuildToolsRoot -Directory -ErrorAction SilentlyContinue |
            Sort-Object Name -Descending | Select-Object -First 1
        if (-not $btDir) {
            $btDir = Get-ChildItem -LiteralPath $ToolchainRoot -Recurse -Filter 'zipalign.exe' -ErrorAction SilentlyContinue |
                Select-Object -First 1 | ForEach-Object { $_.Directory }
        }
        if (-not $btDir) { throw "Android SDK build-tools not found under $ToolchainRoot" }

        $aapt = Join-Path $btDir.FullName 'aapt.exe'
        if (-not (Test-Path -LiteralPath $aapt -PathType Leaf)) { $aapt = Join-Path $btDir.FullName 'aapt2.exe' }
        $zipalign = Join-Path $btDir.FullName 'zipalign.exe'
        $apksigner = Join-Path $btDir.FullName 'apksigner.bat'

        $auditReport = Join-Path $distRoot "$($ident.apk_name).audit.json"
        if (Test-Path -LiteralPath $auditReport -PathType Leaf) { Remove-Item -LiteralPath $auditReport -Force }
        & $pyExe -X utf8 (Join-Path $appRepo 'environment\verify_distribution_apk.py') `
            --profile personal `
            --app-source (Join-Path $ToolchainRoot 'app') `
            --apk $srcApk `
            --aapt $aapt `
            --report $auditReport `
            --identity-file $IdentityFile
        if ($LASTEXITCODE -ne 0) { throw 'APK distribution integrity audit failed.' }

        & $zipalign -c -P 16 4 $srcApk
        if ($LASTEXITCODE -ne 0) { throw 'APK 16KB page-alignment verification (zipalign -c -P 16 4) failed.' }

        & $apksigner verify --print-certs $srcApk
        if ($LASTEXITCODE -ne 0) { throw 'APK signature verification (apksigner) failed.' }
    }

    Copy-Item -LiteralPath $srcApk -Destination $dstApk -Force
    $hash = (Get-FileHash -LiteralPath $dstApk -Algorithm SHA256).Hash.ToLowerInvariant()
    $srcHash = (Get-FileHash -LiteralPath $srcApk -Algorithm SHA256).Hash.ToLowerInvariant()
    if ($hash -ne $srcHash) { throw 'Copied APK SHA-256 mismatch.' }
    Set-Content -LiteralPath "$dstApk.sha256.txt" -Value "$hash  $($ident.apk_name)" -Encoding ascii

    Write-Host "Delivered APK: $dstApk (sha256=$hash)"
    Write-Host "Redistribution bundle in ${distRoot}:"
    Get-ChildItem -LiteralPath $distRoot -File | Select-Object Name, Length | Format-Table -AutoSize
}
