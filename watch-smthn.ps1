# One-line installer for watch-smthn, no git required.
#
#   irm https://raw.githubusercontent.com/ltrademark/watch-smthn/master/watch-smthn.ps1 | iex
#
# Downloads the source archive from GitHub into a fixed directory and runs the
# project's own install.ps1 inside it, so the one-liner and a git checkout end
# in the same place. The archive is the newest vX.Y.Z release tag (falling back
# to master if no tag can be found). Re-running it refreshes the source and
# reinstalls; an existing .venv / .venv-win is carried over so updates do not
# rebuild them. `watch-smthn --update` re-runs this script.
#
# Overrides, mostly for testing:
#   WATCH_SMTHN_HOME         install directory (default: %LOCALAPPDATA%\watch-smthn)
#   WATCH_SMTHN_ARCHIVE_URL  source archive, .zip with a single top directory;
#                            skips the release lookup entirely

$repo = 'ltrademark/watch-smthn'
$target = if ($env:WATCH_SMTHN_HOME) { $env:WATCH_SMTHN_HOME } else { Join-Path $env:LOCALAPPDATA 'watch-smthn' }
$target = $target.TrimEnd('\', '/')
$archive = $env:WATCH_SMTHN_ARCHIVE_URL

# Set $env:WATCH_SMTHN_VERBOSE = 1 first to see each step; install.ps1, run
# below, inherits it. An `irm | iex` run can't take flags, hence the variable.
$verbose = [bool]($env:WATCH_SMTHN_VERBOSE -or $env:WATCH_SMTHN_DEBUG)
function Detail([string]$Message) {
    if ($verbose) { Write-Host $Message }
}

# Saved and restored so an iex run leaves the caller's preference untouched.
$previousPreference = $ErrorActionPreference
$ErrorActionPreference = 'Stop'
$tmp = Join-Path ([System.IO.Path]::GetTempPath()) ("watch-smthn-" + [System.IO.Path]::GetRandomFileName())
$code = 1
try {
    if (-not $archive) {
        $tag = $null
        try {
            $tags = Invoke-RestMethod -UseBasicParsing -Headers @{ 'Accept' = 'application/vnd.github+json'; 'User-Agent' = 'watch-smthn-installer' } -Uri "https://api.github.com/repos/$repo/tags?per_page=100"
            $tag = $tags | Where-Object { $_.name -match '^v\d+\.\d+\.\d+$' } |
                Sort-Object { [version]($_.name.Substring(1)) } -Descending |
                Select-Object -First 1 -ExpandProperty name
        } catch {
            $tag = $null
        }
        if ($tag) {
            Detail "installing release $tag"
            $archive = "https://github.com/$repo/archive/refs/tags/$tag.zip"
        } else {
            Detail 'could not find a release tag; falling back to master'
            $archive = "https://github.com/$repo/archive/refs/heads/master.zip"
        }
    }

    New-Item -ItemType Directory -Path $tmp | Out-Null
    $zip = Join-Path $tmp 'source.zip'
    Invoke-WebRequest -Uri $archive -OutFile $zip -UseBasicParsing

    $unpacked = Join-Path $tmp 'unpacked'
    New-Item -ItemType Directory -Path $unpacked | Out-Null
    Add-Type -AssemblyName System.IO.Compression.FileSystem
    [System.IO.Compression.ZipFile]::ExtractToDirectory($zip, $unpacked)

    $src = Get-ChildItem -Directory $unpacked | Select-Object -First 1
    if (-not $src -or -not (Test-Path (Join-Path $src.FullName 'install.ps1'))) {
        throw 'the download did not contain install.ps1'
    }

    if (Test-Path (Join-Path $target '.git')) {
        Write-Host "found a git checkout at $target; leaving its source alone"
        Write-Host "  refresh it with: git -C `"$target`" pull"
    } else {
        if (Test-Path $target) {
            Detail "refreshing $target"
            # Keep the environments so an update does not rebuild them.
            foreach ($venv in '.venv', '.venv-win') {
                $old = Join-Path $target $venv
                if (Test-Path $old) {
                    $new = Join-Path $src.FullName $venv
                    if (Test-Path $new) { Remove-Item -Recurse -Force $new }
                    Move-Item -Path $old -Destination $new
                }
            }
            Remove-Item -Recurse -Force $target
        }
        $parent = Split-Path -Parent $target
        if ($parent -and -not (Test-Path $parent)) {
            New-Item -ItemType Directory -Force -Path $parent | Out-Null
        }
        Move-Item -Path $src.FullName -Destination $target
        Detail "downloaded to $target"
        # Marks the directory as one this script manages; `watch-smthn --update`
        # refuses to replace a directory without it.
        Set-Content -Path (Join-Path $target '.watch-smthn-install') -Value "installed by watch-smthn.ps1 from $archive"
    }

    # A child process keeps install.ps1's Set-Location and exit out of this
    # session, which matters most when this script itself was piped in.
    $hostExe = (Get-Process -Id $PID).Path
    & $hostExe -NoProfile -ExecutionPolicy Bypass -File (Join-Path $target 'install.ps1')
    $code = $LASTEXITCODE
} finally {
    Remove-Item -Recurse -Force $tmp -ErrorAction SilentlyContinue
    $ErrorActionPreference = $previousPreference
}

# install.ps1 ran in a child process, so its PATH changes never reached this
# window. Reload PATH here with the install first, so watch-smthn and any
# player the setup wizard just installed work right away, instead of finding
# nothing, or an older copy.
$scripts = Join-Path $target '.venv-win\Scripts'
if (Test-Path (Join-Path $scripts 'watch-smthn.exe')) {
    $fresh = [Environment]::GetEnvironmentVariable('Path', 'Machine') + ';' + [Environment]::GetEnvironmentVariable('Path', 'User')
    $env:Path = (@($scripts) + @(($fresh + ';' + $env:Path) -split ';' | Where-Object { $_ -and $_.TrimEnd('\') -ne $scripts } | Select-Object -Unique)) -join ';'
}

# exit would close a shell that piped this script in, so only a real -File run
# gets an exit code; an iex run reports failure by throwing instead.
if ($PSCommandPath) { exit $code }
if ($code -ne 0) { throw "install.ps1 exited with code $code" }
