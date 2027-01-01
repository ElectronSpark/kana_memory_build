[CmdletBinding()]
param(
    [Parameter(Mandatory)][string]$VerifiedReport,
    [Parameter(Mandatory)][string]$ToolchainRoot,
    [Parameter(Mandatory)][string]$Gradle,
    [Parameter(Mandatory)][string]$Wheelhouse,
    [Parameter(Mandatory)][string]$Python
)
# Build debug only, with an independently prepared Briefcase project and public caches.
$ErrorActionPreference = 'Stop'
$workspace = Split-Path -Parent $PSScriptRoot
$app = Join-Path $workspace 'app'
$identity = Join-Path $PSScriptRoot 'config\build_identity.json'
$info = Get-Content -Raw -Encoding utf8 -LiteralPath $VerifiedReport | ConvertFrom-Json
if ($info.status -ne 'VERIFIED' -or $info.scope -ne 'offline core only' -or
    $info.distribution_authorized -ne $false -or $info.apk_target_name -cnotmatch '\A[A-Za-z0-9 _.-]+\.debug\.apk\z') {
    throw 'Use a completed build.py verify report.'
}
function Get-ExternalPath([string]$Value) {
    if ($Value -notmatch '^[a-z]:[\\/]') { throw 'An absolute local path is required.' }
    $full = [IO.Path]::GetFullPath($Value).TrimEnd('\')
    if (($full + '\').StartsWith($workspace + '\',[StringComparison]::OrdinalIgnoreCase) -or
        $full.Length -le 2 -or ! (Test-Path -LiteralPath $full)) { throw "Expected an existing external path: $full" }
    for ($part=$full; $part; $part=Split-Path -Parent $part) {
        if (((Get-Item -LiteralPath $part -Force).Attributes -band [IO.FileAttributes]::ReparsePoint) -or
            (Test-Path -LiteralPath (Join-Path $part '.git'))) { throw "Link or checkout in external path: $part" }
    }
    return $full
}
$tool = Get-ExternalPath $ToolchainRoot
$wheels = Get-ExternalPath $Wheelhouse
$gradleExe = Get-ExternalPath $Gradle
$py = Get-ExternalPath $Python
$content = Get-ExternalPath $info.content_root
$dist = Get-ExternalPath $info.dist_out
$pack = Get-ExternalPath $info.pack_path
if ((Split-Path -Parent $pack) -ne $dist -or (Get-FileHash -LiteralPath $pack).Hash -ne $info.pack_sha256) {
    throw 'Pack and report do not match.'
}
$output = Join-Path $dist $info.apk_target_name
$project = Join-Path $tool 'app\build\kanamemory\android\gradle'
$sdk = Join-Path $tool 'briefcase\tools\android_sdk'
$tools = Join-Path $sdk 'build-tools\36.0.0'
$java = Join-Path $tool 'briefcase\tools\java17'
$profile = Join-Path $tool 'home'
$built = Join-Path $project 'app\build\outputs\apk\debug\app-debug.apk'
if ((Test-Path -LiteralPath $output) -or (Test-Path -LiteralPath $built)) { throw 'Use a fresh output and toolchain.' }
if (!(Test-Path -LiteralPath "$java\bin\java.exe") -or !(Test-Path -LiteralPath "$tools\aapt.exe")) {
    throw 'Prepare the locked JDK and Android SDK in the dedicated toolchain first.'
}
if ($wheels -match '[\r\n]') { throw 'Invalid wheel path.' }
$set = @{
    GRADLE_USER_HOME="$tool\gradle"; KANA_BUILD_PYTHON=$py; JAVA_HOME=$java
    ANDROID_HOME=$sdk; ANDROID_SDK_ROOT=$sdk; ANDROID_USER_HOME="$tool\android-user"
    USERPROFILE=$profile; HOME=$profile; TEMP="$tool\tmp"; TMP="$tool\tmp"
    LOCALAPPDATA="$profile\AppData\Local"; APPDATA="$profile\AppData\Roaming"
    GRADLE_OPTS="-Duser.home=$profile -Djava.io.tmpdir=$tool\tmp"
    PIP_NO_INDEX='1'; PIP_DISABLE_PIP_VERSION_CHECK='1'; PIP_FIND_LINKS=$wheels
    PYTHONDONTWRITEBYTECODE='1'; PYTHONNOUSERSITE='1'; PYTHONPATH=$null; PYTHONHOME=$null
}
$saved = @{}
try {
    foreach ($k in $set.Keys) {
        $saved[$k]=[Environment]::GetEnvironmentVariable($k)
        [Environment]::SetEnvironmentVariable($k,$set[$k])
    }
    $appdir = Join-Path $tool 'app'
    $current = & $py -I -B -X utf8 "$app\tools\app_build_identity.py" read "$app\app" --identity-file $identity
    if ($LASTEXITCODE) { throw 'Cannot load the source identity.' }
    $current = $current | ConvertFrom-Json
    foreach ($name in 'version','build_number','package_id') {
        if ($current.$name -ne $info.$name) { throw "Source and report differ in $name." }
    }
    if ($current.apk_name -cne $info.apk_target_name) { throw 'Unexpected target APK filename.' }
    if (!(Test-Path -LiteralPath "$project\app\build.gradle" -PathType Leaf)) {
        & "$app\environment\run_app.ps1" -Stage create -ToolchainRoot $tool -Python $py -ContentRoot $content -IdentityFile $identity
        if ($LASTEXITCODE) { throw 'Failed to create the Android project.' }
    }
    & "$app\environment\run_app.ps1" -Stage gradle-inputs -ToolchainRoot $tool -Python $py -ContentRoot $content -IdentityFile $identity
    if ($LASTEXITCODE) { throw 'Failed to prepare generated sources and database assets.' }
    $pip = Join-Path $project 'app\pip-options.txt'
    # Briefcase normally emits this file in build_app, after update. This build
    # has no debugger or test package. Reject future changes to those assumptions.
    $config = Join-Path $appdir 'pyproject.toml'
    if (Select-String -LiteralPath $config -Pattern '^\s*(test_sources|debugger)\s*=' -Quiet) {
        throw 'Use the Briefcase build stage for test packages and debugger builds.'
    }
    $metadata = Join-Path $project 'app\src\main\res\values\briefcase.xml'
    if (([xml](Get-Content -LiteralPath $metadata -Raw)).resources.string.InnerText -cne 'kanamemory') {
        throw 'Unexpected Android main module.'
    }
    [IO.File]::WriteAllBytes((Join-Path $project 'app\extract-packages.txt'), [byte[]]@())
    # The pinned Gradle template splits at LF and does not strip a preceding CR.
    $options = "--no-index`n--find-links=" + $wheels.Replace('\','/') + "`n"
    [IO.File]::WriteAllText($pip, $options, [Text.UTF8Encoding]::new($false))
    $saved['JAVA_TOOL_OPTIONS'] = [Environment]::GetEnvironmentVariable('JAVA_TOOL_OPTIONS')
    $env:JAVA_TOOL_OPTIONS="-Duser.home=$profile -Djava.io.tmpdir=$tool\tmp"
    & $gradleExe -p $project --offline --no-daemon --no-build-cache --rerun-tasks --max-workers=4 '-Pkotlin.compiler.execution.strategy=in-process' :app:assembleDebug
    if ($LASTEXITCODE -or !(Test-Path -LiteralPath $built -PathType Leaf)) { throw 'Fresh Android compilation failed.' }
    & $py -I -B -X utf8 "$app\environment\verify_distribution_apk.py" --profile personal --app-source $appdir --apk $built --aapt "$tools\aapt.exe" --report "$output.audit.json" --identity-file $identity
    if ($LASTEXITCODE) { throw 'APK source, metadata or resource mismatch.' }
    & $py -I -B -X utf8 "$app\tools\app_build_identity.py" verify-apk $appdir --apk $built --aapt "$tools\aapt.exe" --native-ui --identity-file $identity
    if ($LASTEXITCODE) { throw 'Launcher or native UI verification failed.' }
    & $py -I -B -X utf8 "$app\tools\release_checks.py" $built
    if ($LASTEXITCODE) { throw 'APK layout verification failed.' }
    & $py -I -B -X utf8 "$app\tests\check_apk_zones.py" $built --study-day
    if ($LASTEXITCODE) { throw 'Packaged timezone data or study-day check failed.' }
    & "$tools\zipalign.exe" -c -P 16 4 $built
    if ($LASTEXITCODE) { throw 'Alignment check failed.' }
    & "$tools\apksigner.bat" verify $built
    if ($LASTEXITCODE) { throw 'Invalid debug signature.' }
    [IO.File]::Copy($built,$output,$false)
    $hash = (Get-FileHash -LiteralPath $output).Hash.ToLowerInvariant()
    if ($hash -ne (Get-FileHash -LiteralPath $built).Hash) { throw 'Copy mismatch.' }
    Set-Content -LiteralPath "$output.sha256.txt" -Value "$hash  $($info.apk_target_name)" -Encoding ascii
    Write-Output "Verified debug APK $output"
} finally {
    foreach ($k in $saved.Keys) { [Environment]::SetEnvironmentVariable($k,$saved[$k]) }
}
