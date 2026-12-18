# Install watch-smthn on Windows and report what is still missing.
#
# Idempotent: on a machine that already works it changes nothing and touches no
# config. It does not probe for tools itself, because the app resolves them
# through more than PATH (.exe names and the Program Files / LOCALAPPDATA
# roots). All discovery happens in `watch-smthn --doctor`.
#
# Run it with:  powershell -ExecutionPolicy Bypass -File .\install.ps1

$ErrorActionPreference = "Continue"
Set-Location -Path $PSScriptRoot

function Say([string]$Message) {
    Write-Host $Message
}
# Step-by-step detail only with --verbose (or WATCH_SMTHN_VERBOSE=1, or
# WATCH_SMTHN_DEBUG): by default you see one line, the setup wizard, then
# anything that still needs doing.
$verbose = [bool]($env:WATCH_SMTHN_VERBOSE -or $env:WATCH_SMTHN_DEBUG -or
    ($args | Where-Object { $_ -in '--verbose', '-verbose', '-v', '--debug' }))
function Detail([string]$Message) {
    if ($verbose) { Write-Host $Message }
}

$python = $null
$pythonArgs = @()
if (Get-Command py -ErrorAction SilentlyContinue) {
    $python = "py"
    $pythonArgs = @("-3")
} elseif (Get-Command python -ErrorAction SilentlyContinue) {
    $python = "python"
} else {
    throw "python not found; install Python 3.10 or newer, e.g. winget install Python.Python.3.12"
}

& $python @pythonArgs -c "import sys; raise SystemExit(0 if sys.version_info >= (3, 10) else 1)"
if ($LASTEXITCODE -ne 0) {
    throw "Python 3.10 or newer is required"
}

# Windows keeps its own venv (.venv-win), so a clone shared with WSL serves a
# PowerShell tab and an Ubuntu tab at the same time. The PATH work sits up
# here because the old shared layout left an entry for .venv\Scripts behind
# and that directory belongs to the Linux side now. Only new terminals see
# these entries, which is why the report below still warns until then.
#
# The user PATH is read and written raw, straight from the registry: going
# through [Environment] would expand entries like %USERPROFILE%\bin into fixed
# paths and save the whole value as a plain string. Entries are compared by
# what they expand to, and everything else is written back exactly as found.
function Get-UserPath {
    $key = Get-Item -Path 'HKCU:\Environment' -ErrorAction SilentlyContinue
    if (-not $key) { return '' }
    return [string]$key.GetValue('Path', '', 'DoNotExpandEnvironmentNames')
}
function Set-UserPath([string[]]$Entries) {
    $value = $Entries -join ';'
    if ($value) {
        New-ItemProperty -Path 'HKCU:\Environment' -Name 'Path' -Value $value -PropertyType ExpandString -Force | Out-Null
    } else {
        Remove-ItemProperty -Path 'HKCU:\Environment' -Name 'Path' -ErrorAction SilentlyContinue
    }
    # A registry write alone doesn't reach Explorer; this round trip
    # broadcasts the change, so new terminals pick it up.
    [Environment]::SetEnvironmentVariable('WATCH_SMTHN_PATH_CHANGED', '1', 'User')
    [Environment]::SetEnvironmentVariable('WATCH_SMTHN_PATH_CHANGED', $null, 'User')
}
function Test-SameDir([string]$Entry, [string]$Dir) {
    return $Entry -and ([Environment]::ExpandEnvironmentVariables($Entry).TrimEnd('\') -eq $Dir.TrimEnd('\'))
}

$venvScripts = Join-Path $PSScriptRoot ".venv-win\Scripts"
$legacyScripts = Join-Path $PSScriptRoot ".venv\Scripts"
$userPath = Get-UserPath
$entries = @()
if ($userPath) {
    $entries = @($userPath -split ';')
}
if (@($entries | Where-Object { Test-SameDir $_ $legacyScripts }).Count) {
    $entries = @($entries | Where-Object { -not (Test-SameDir $_ $legacyScripts) })
    try {
        Set-UserPath $entries
        Say "removed the old PATH entry for .venv\Scripts (Windows now uses .venv-win)"
    } catch {
        Say "could not update your user PATH: $($_.Exception.Message)"
    }
}
$onPath = @($entries | Where-Object { Test-SameDir $_ $venvScripts }).Count -gt 0
if ($onPath -and -not (Test-Path ".\.venv-win\Scripts\watch-smthn.exe")) {
    Say "note: watch-smthn.exe is missing from .venv-win\Scripts although it is on your PATH"
    Say "      the venv is rebuilt below"
}

# Prove the venv runs rather than trusting that its launcher file exists: a
# stray directory can hold a pyvenv.cfg pointing at an interpreter that is
# not there, so the file is present and useless. A venv is entirely derived,
# so rebuild it rather than fail later on a confusing missing-path error.
$venvOk = $false
if ((Test-Path ".\.venv-win\Scripts\python.exe") -and (Test-Path ".\.venv-win\pyvenv.cfg")) {
    & ".\.venv-win\Scripts\python.exe" -c "pass" 2>&1 | Out-String | Out-Null
    $venvOk = ($LASTEXITCODE -eq 0)
}
if ((Test-Path ".venv-win") -and -not $venvOk) {
    if (Test-Path ".\.venv-win\bin") {
        Detail "rebuilding .venv-win: built for WSL/Linux (its bin\ is present)"
    } else {
        Detail "rebuilding .venv-win: it exists but cannot run on Windows"
    }
    $cfg = ".\.venv-win\pyvenv.cfg"
    if (Test-Path $cfg) {
        $homeLine = Select-String -Path $cfg -Pattern '^\s*home\s*=' | Select-Object -First 1
        if ($homeLine) {
            Detail "  $($homeLine.Line.Trim())"
        }
    }
    try {
        Remove-Item -Recurse -Force .venv-win -ErrorAction Stop
    } catch {
        throw "could not remove the old .venv-win: $($_.Exception.Message)"
    }
}

if (-not (Test-Path ".venv-win")) {
    Detail "creating .venv-win"
    & $python @pythonArgs -m venv .venv-win
    if ($LASTEXITCODE -ne 0) {
        throw "could not create .venv-win"
    }
}

Say "Installing watch-smthn..."
Detail "installing watch-smthn and its dependencies"
& ".\.venv-win\Scripts\python.exe" -m pip install --quiet --disable-pip-version-check -e .
if ($LASTEXITCODE -ne 0) {
    throw "pip install -e . failed"
}

# Put .venv-win\Scripts first on the user PATH so the command works from any
# directory, and so an older copy elsewhere on PATH (a clone set up before,
# say) can't quietly run instead. The entry is computed near the top.
$front = @($venvScripts) + @($entries | Where-Object { -not (Test-SameDir $_ $venvScripts) })
if (($entries -join ';') -ne ($front -join ';')) {
    try {
        Set-UserPath $front
        if ($onPath) {
            Detail "moved $venvScripts to the front of your user PATH"
        } else {
            Detail "added $venvScripts to your user PATH"
        }
    } catch {
        Say "could not update your user PATH: $($_.Exception.Message)"
        Say "  run it with: $venvScripts\watch-smthn.exe"
    }
}
# This window too, not only new ones.
$env:Path = (@($venvScripts) + @($env:Path -split ';' | Where-Object { $_ -and $_.TrimEnd('\') -ne $venvScripts })) -join ';'

# The system PATH always comes before the user PATH, so a copy installed there
# still wins in new terminals; all this script can do is say where it is.
$systemPath = [Environment]::GetEnvironmentVariable("Path", "Machine")
$shadow = @($systemPath -split ';' | Where-Object { $_ } |
    ForEach-Object { [Environment]::ExpandEnvironmentVariables($_).TrimEnd('\') } |
    Where-Object { $_ -ne $venvScripts -and (Test-Path (Join-Path $_ 'watch-smthn.exe')) }) |
    Select-Object -First 1

# The setup wizard, for picking players to install: only in an interactive
# console, never in CI, during watch-smthn --update (it sets
# WATCH_SMTHN_NO_SETUP) or when that is set by hand.
if (-not $env:WATCH_SMTHN_NO_SETUP -and -not $env:CI -and
        -not [Console]::IsInputRedirected -and -not [Console]::IsOutputRedirected) {
    & ".\.venv-win\Scripts\python.exe" -m watch_smthn --setup
    # Players it installed may have added PATH entries; pick them up for the
    # report below, keeping this install first.
    $fresh = [Environment]::GetEnvironmentVariable("Path", "Machine") + ';' + [Environment]::GetEnvironmentVariable("Path", "User")
    $env:Path = (@($venvScripts) + @($fresh -split ';' | Where-Object { $_ -and $_.TrimEnd('\') -ne $venvScripts })) -join ';'
}

$report = (& ".\.venv-win\Scripts\python.exe" -m watch_smthn --doctor 2>&1 | Out-String)
$doctorStatus = $LASTEXITCODE
if ($verbose) { Write-Host $report }

if ($report -match "missing player") {
    Say ""
    Say "Not ready yet. Install a player, then run this script again:"
    Say "  media player: watch-smthn --setup    (picks and installs one for you)"
    Say "                or: winget install shinchiro.mpv    (or VideoLAN.VLC, or Gyan.FFmpeg for ffplay)"
}
if ($report -match "warning .*streamlink") {
    Say "  optional:     winget install streamlink    (only for custom streamlink sources)"
}
if ($shadow) {
    Say ""
    Say "  PATH:         $shadow\watch-smthn.exe is on the system PATH, so new terminals run it instead"
    Say "                remove that copy, or take $shadow off the system PATH"
} elseif ($report -match "warning another watch-smthn comes first on PATH: (.+)") {
    Say ""
    Say "  PATH:         $($Matches[1].Trim()) runs instead of this install"
    Say "                remove that copy, or take its folder off your PATH"
}
if ($report -match "warning .*launcher") {
    Say ""
    Say "  PATH:         open a new terminal so .venv-win\Scripts is picked up"
    Say "                until then, run .\.venv-win\Scripts\watch-smthn.exe"
}

if ($doctorStatus -eq 0) {
    if (Get-Command watch-smthn -ErrorAction SilentlyContinue) {
        Say "Ready. Run it with:  watch-smthn"
    } else {
        Say "Ready. Run it with:  .\.venv-win\Scripts\watch-smthn.exe"
    }
}

exit $doctorStatus
