# Per-user Windows Startup shortcut. This script never starts a job.
[CmdletBinding()]
param([ValidateSet('Install','Status','Remove')][string]$Action='Status')
$ErrorActionPreference='Stop'
$base=Get-Item -LiteralPath $PSScriptRoot
$root=$base.Parent.Parent.Parent
if ($base.Name -ne 'paperclip' -or $root.Name -ne 'KanaMemory') { throw 'Unexpected builder root' }
$startup=[Environment]::GetFolderPath('Startup')
if (-not $startup -or -not (Test-Path -LiteralPath $startup -PathType Container)) { throw 'Missing Startup folder' }
$target=Join-Path $PSScriptRoot 'boot.py'
$python=(Get-Command pythonw.exe -CommandType Application | Select-Object -First 1).Source
$local=Join-Path $root.Parent.FullName 'KanaMemory-Local\projects\KanaMemory\paperclip\control'
$company=[guid](Get-Content -LiteralPath (Join-Path $local 'company.json') -Raw -Encoding UTF8 | ConvertFrom-Json).id
if ($company -eq [guid]::Empty -or -not (Test-Path -LiteralPath $target -PathType Leaf)) {throw 'No registered company'}
$link=Join-Path $startup 'KanaMemory Paperclip.lnk'
$arguments='-I -B -S -X utf8 "'+$target+'" restore --company '+$company.ToString()
$shell=New-Object -ComObject WScript.Shell
function Test-KanaMemoryLogon {
    if (-not (Test-Path -LiteralPath $link)) { return $false }
    $entry=$shell.CreateShortcut($link)
    if ($entry.TargetPath -ne $python -or $entry.Arguments -cne $arguments -or $entry.WorkingDirectory -ne $PSScriptRoot) {
        throw 'Different shortcut with this name. No change made.'
    }
    return $true
}
$present=Test-KanaMemoryLogon
if ($Action -eq 'Install' -and !$present) {
    if (Get-ChildItem -LiteralPath $startup -Filter '*KanaMemory*' -File) {throw 'Check existing KanaMemory entry'}
    $s=$shell.CreateShortcut($link)
    $s.TargetPath=$python
    $s.WorkingDirectory=$PSScriptRoot
    $s.Arguments=$arguments
    $s.Description='KanaMemory Paperclip - restore existing authorized work after sign-in'
    $s.Save()
    if (-not (Test-KanaMemoryLogon)) { throw 'Failed to verify shortcut' }
} elseif ($Action -eq 'Remove' -and $present) {
    Remove-Item -LiteralPath $link
}
[PSCustomObject]@{Installed=(Test-KanaMemoryLogon);Account=$env:USERNAME;Shortcut=$link;Program=$python;Entry=$target}

