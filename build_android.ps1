[CmdletBinding()]
param(
    [ValidateSet('prepare','desktop','create','build','package','all')]
    [string]$Stage = 'prepare',
    [string]$LibraryVersion,
    [object]$Edition,
    [string]$Python
)
$ErrorActionPreference = 'Stop'

# B03. Keep the caller's original value until validation (no numeric rounding).
$release = Get-Content -LiteralPath (Join-Path $PSScriptRoot 'config\release.json') -Raw -Encoding UTF8 | ConvertFrom-Json
$default = $release.edition
$supplied = $PSBoundParameters.ContainsKey('Edition')
$validDefault = ($default -is [int] -or $default -is [long]) -and $default -gt 0
if (-not $validDefault) {
    throw "Invalid configured Edition '$default'. Supply a positive integer in config/release.json."
}
if (-not $supplied) { $Edition = $default }
if (($Edition -isnot [string] -and $Edition -isnot [int] -and $Edition -isnot [long]) -or
    [string]$Edition -cnotmatch '\A0*[1-9][0-9]*\z') {
    throw "Invalid -Edition '$Edition'. Enter a positive integer or omit -Edition to use configured default $default."
}
if (-not $PSBoundParameters.ContainsKey('LibraryVersion')) { $LibraryVersion = $release.library_version }
if ($LibraryVersion -cnotmatch '\A[0-9]{8}\.[0-9]+\z') { throw "Invalid library version '$LibraryVersion'. Expected YYYYMMDD.N." }

function Resolve-LocalBuildPath([string]$Path) {
    if ($Path -notmatch '^[a-z]:[\\/]' -or $Path.Substring(2) -match '[:*?"<>|]|[ .]([\\/]|$)') {
        throw "Expected an absolute local path without aliases: $Path"
    }
    $full = [IO.Path]::GetFullPath($Path).TrimEnd('\')
    if ($full.Length -le 2 -or [IO.DriveInfo]::new($full.Substring(0,1)).DriveType -ne 'Fixed') {
        throw "Choose a local build directory below a fixed drive root: $Path"
    }
    for ($dir = $full; $dir; $dir = Split-Path -Parent $dir) {
        if (Test-Path -LiteralPath $dir) {
            if ((Get-Item -LiteralPath $dir -Force).Attributes -band [IO.FileAttributes]::ReparsePoint) {
                throw "Build paths must not traverse links or junctions: $dir"
            }
        }
    }
    return $full
}

$workspace = Resolve-LocalBuildPath (Split-Path -Parent $PSScriptRoot)
$app = Join-Path $workspace 'app'
$core = Join-Path $workspace 'corelib'
$buildRoot = if (Test-Path Env:KM_BUILD_ROOT) { $env:KM_BUILD_ROOT } else {
    Join-Path (Split-Path -Parent $workspace) 'KanaMemory-Build'
}
$buildRoot = Resolve-LocalBuildPath $buildRoot
$compare = [StringComparison]::OrdinalIgnoreCase
if (($buildRoot + '\').StartsWith($workspace + '\', $compare) -or
    ($workspace + '\').StartsWith($buildRoot + '\', $compare)) {
    throw 'KM_BUILD_ROOT must be separate from the entire workspace.'
}
for ($dir = $buildRoot; $dir; $dir = Split-Path -Parent $dir) {
    if (Test-Path -LiteralPath (Join-Path $dir '.git')) { throw "Refusing build root in a checkout: $dir" }
}
if (-not $Python) { $Python = Join-Path $buildRoot '.venv\Scripts\python.exe' }
$py = Resolve-LocalBuildPath $Python
if ($py.StartsWith($workspace + '\', $compare) -or -not (Test-Path -LiteralPath $py -PathType Leaf)) {
    throw 'Set -Python to an existing interpreter outside the workspace.'
}
$identity = Join-Path $PSScriptRoot 'config\build_identity.json'
$entry = Join-Path $PSScriptRoot 'build.py'
$preview = Join-Path $app 'environment\run_app.ps1'
$android = Join-Path $app 'environment\build_personal_app.ps1'
$audit = Join-Path $app 'environment\verify_distribution_apk.py'
$required = @($entry, $identity, (Join-Path $app 'app\pyproject.toml'), (Join-Path $core 'tools\build_public_pack.py'))
if ($Stage -ne 'prepare') { $required += $preview }
if ($Stage -notin @('prepare','desktop')) { $required += @($android, $audit) }
foreach ($file in $required) {
    if (-not (Test-Path -LiteralPath $file -PathType Leaf)) { throw "Missing build input: $file" }
    [void](Resolve-LocalBuildPath $file)
}

# A unique directory per invocation. Never clear, update or reuse an earlier run.
$run = Join-Path $buildRoot ('run-' + [guid]::NewGuid().ToString('N').Substring(0,16))
$resources = Join-Path $run 'resources'
$dist = Join-Path $run 'dist'
$tools = Join-Path $run 'toolchain'
if ($Stage -ne 'prepare' -and ($tools.Length -gt 65 -or $tools -match '[^\x21-\x7e]')) {
    throw 'Set KM_BUILD_ROOT to a short ASCII path without spaces for the platform tools.'
}
$temp = Join-Path $run 'tmp'
$profileDir = Join-Path $run 'profile'
$settings = @{
    KM_BUILD_ROOT = $buildRoot
    TEMP = $temp; TMP = $temp; TMPDIR = $temp
    PYTHONDONTWRITEBYTECODE = '1'; PYTHONNOUSERSITE = '1'; PYTHONPATH = $null; PYTHONHOME = $null
    PYTHONUTF8 = '1'; PYTHONIOENCODING = 'utf-8'
    PIP_CACHE_DIR = (Join-Path $run 'pip'); XDG_CACHE_HOME = (Join-Path $run 'cache')
    USERPROFILE = $profileDir; HOME = $profileDir
    APPDATA = (Join-Path $profileDir 'Roaming'); LOCALAPPDATA = (Join-Path $profileDir 'Local')
    BRIEFCASE_HOME = (Join-Path $tools 'briefcase'); GRADLE_USER_HOME = (Join-Path $tools 'gradle')
    ANDROID_USER_HOME = (Join-Path $tools 'android-user')
}
$saved = @{}
[void][IO.Directory]::CreateDirectory($buildRoot)
New-Item -Path $run -ItemType Directory | Out-Null
foreach ($dir in @($temp, $tools, $settings.APPDATA, $settings.LOCALAPPDATA)) {
    [void][IO.Directory]::CreateDirectory($dir)
}
Push-Location -LiteralPath $run
try {
    foreach ($name in $settings.Keys) {
        $saved[$name] = [Environment]::GetEnvironmentVariable($name)
        [Environment]::SetEnvironmentVariable($name, $settings[$name])
    }
    Write-Host "Run $run, library $LibraryVersion, edition $Edition"
    $result = & $py -B -X utf8 $entry prepare --app-repo $app --corelib-repo $core --identity-file $identity `
        --resources-out $resources --dist-out $dist --library-version $LibraryVersion --edition $Edition
    if ($LASTEXITCODE -ne 0) { throw "Preparation failed (exit $LASTEXITCODE)." }
    $info = ($result -join "`n") | ConvertFrom-Json
    if ($info.content_root -ne $resources -or $info.dist_out -ne $dist -or
        $info.app_repo -ne $app -or $info.corelib_repo -ne $core -or $info.identity_file -ne $identity) {
        throw 'Unexpected inputs or output paths returned by build.py.'
    }
    if ($Stage -eq 'prepare') { $result; return }

    $params = @{ IdentityFile = $identity; ContentRoot = $resources; ToolchainRoot = $tools; Python = $py }
    if ($Stage -eq 'desktop') {
        & $preview -Stage desktop @params
        if ($LASTEXITCODE -ne 0) { throw 'Desktop preview failed.' }
        return
    }
    foreach ($step in @('create','build','package')) {
        & $android -Stage $step @params
        if ($LASTEXITCODE -ne 0) { throw "Android $step failed." }
        if ($step -eq $Stage -and $step -ne 'package') { return }
    }

    # Debug APK only. Preserve the original payload, alignment and signature checks.
    $fileName = $info.identity.apk_name
    if ($fileName -cnotmatch '\A[A-Za-z0-9 _.-]+\.debug\.apk\z') { throw 'Expected a debug APK filename.' }
    $apk = Join-Path $tools "app\dist\$fileName"
    $dest = Join-Path $dist $fileName
    $sdk = Join-Path $tools 'briefcase\tools\android_sdk\build-tools\36.0.0'
    $aapt = Join-Path $sdk 'aapt.exe'
    if (-not (Test-Path -LiteralPath $aapt -PathType Leaf)) { $aapt = Join-Path $sdk 'aapt2.exe' }
    & $py -B -X utf8 $audit --profile personal --app-source (Join-Path $tools 'app') `
        --apk $apk --aapt $aapt --report "$dest.audit.json" --identity-file $identity
    if ($LASTEXITCODE -ne 0) { throw 'APK content audit failed.' }
    & (Join-Path $sdk 'zipalign.exe') -c -P 16 4 $apk
    if ($LASTEXITCODE -ne 0) { throw 'APK alignment check failed.' }
    & (Join-Path $sdk 'apksigner.bat') verify $apk
    if ($LASTEXITCODE -ne 0) { throw 'Debug signature verification failed.' }
    Copy-Item -LiteralPath $apk -Destination $dest
    $hash = (Get-FileHash -LiteralPath $dest -Algorithm SHA256).Hash.ToLowerInvariant()
    if ($hash -ne (Get-FileHash -LiteralPath $apk -Algorithm SHA256).Hash) { throw 'Copied APK differs.' }
    Set-Content -LiteralPath "$dest.sha256.txt" -Value "$hash  $fileName" -Encoding ascii
    Write-Host "Android debug APK for rebuild and testing only: $dest"
} finally {
    foreach ($name in $saved.Keys) { [Environment]::SetEnvironmentVariable($name, $saved[$name]) }
    Pop-Location
}
