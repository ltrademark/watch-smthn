# 👁️ Watch Something

A TUI for browsing and watching services online, like IPTV, twitch, youtube, and more.

## Requirements

- Python 3.10 or newer.
- A terminal with Unicode box-drawing characters and 256 color support.
- At least one of mpv, VLC, or ffplay. On Windows the standard install locations are searched too, so the player does not have to be on `PATH`. Only the players found show up in the picker.
- `streamlink`, required only for sources with `type: st`.
- Nothing else. Launching is platform dispatched, so a native Windows shell, WSL and Linux all work.

## Disclaimer

This project uses the IPTV source lists from https://github.com/iptv-org/iptv. Through parameters below, this list can be augmented or ignored altogether.

## Install

Linux and WSL, one line (no git needed):

```bash
curl -fsSL https://raw.githubusercontent.com/ltrademark/watch-smthn/master/watch-smthn.sh | bash
```

Windows, from PowerShell, one line (no git needed):

```powershell
irm https://raw.githubusercontent.com/ltrademark/watch-smthn/master/watch-smthn.ps1 | iex
```

Both print one line, open the [setup wizard](#installing-players), then say what's left to do. To see every step and the full dependency report, add `--verbose` (`curl ... | bash -s -- --verbose`, or `.\install.ps1 --verbose`), or set `WATCH_SMTHN_VERBOSE=1` first (`$env:WATCH_SMTHN_VERBOSE = 1` in PowerShell, since `irm | iex` can't take flags). `WATCH_SMTHN_DEBUG` does the same.

Each one-liner downloads the source archive from GitHub into `~/.local/share/watch-smthn` (Windows: `%LOCALAPPDATA%\watch-smthn`) and runs the same installer a checkout gives you, so both routes end in the same place; the tree is identical, only its root differs, which is how the by-hand paths below work with the location swapped. It installs the newest release (a `vX.Y.Z` tag), or `master` while the repository has no release yet. Re-running it refreshes the source and keeps the existing venv, so it doubles as an update; see [Updating](#updating) for the shorter way. It executes code from this repository without asking; download the script and read it first if you would rather not pipe it.

With git, which is what you want if you plan to contribute:

Linux and WSL:

```bash
git clone https://github.com/ltrademark/watch-smthn watch-smthn
cd watch-smthn
./install.sh
```

Windows, from PowerShell:

```powershell
git clone https://github.com/ltrademark/watch-smthn
cd watch-smthn
powershell -ExecutionPolicy Bypass -File .\install.ps1
```

Each script creates its own venv (`.venv` for Linux and WSL, `.venv-win` for Windows), installs the two Python dependencies (`textual` and `pyyaml`, pulled in automatically from `pyproject.toml`), puts `watch-smthn` on `PATH`, and then prints a dependency report so a missing tool shows up here instead of as a silent failure later. Both are idempotent: running one again on a working install changes nothing, and neither touches your config. A script exits 1 when the report still finds no player and 2 when the script itself could not run, which is what CI keys off.

On Linux and WSL the command is linked into `~/.local/bin`; on Windows `.venv-win\Scripts` goes first on your user `PATH`, and on the `PATH` of the window you installed from, so it works right away. If the report still says it is not on `PATH`, add the line it prints to your shell profile and open a new terminal. If another `watch-smthn` (an older clone, say) comes first on `PATH`, the report and the installer name it, since typing `watch-smthn` would start that copy instead.

### Installing players

Run in a terminal, both installers open a short setup wizard after installing watch-smthn: tick what you want and it installs it, then the report shows where everything ended up.

- **mpv**, **VLC** and **ffplay** (part of ffmpeg) come from your package manager: apt, dnf, pacman or zypper on Linux and WSL (`sudo` asks for your password), winget on Windows, or Chocolatey when you pick it. On Windows, VLC and ffplay install just for you with winget, while mpv's only Windows build installs for everyone, so it asks for admin rights; so does everything through Chocolatey. The wizard marks those.
- **streamlink**, for Twitch and YouTube rows, goes into watch-smthn's own venv with pip, so it needs no `sudo` and stays current.
- **wslu**, on WSL only, lets `Open in browser` reach your Windows browser.

Each option says what it is, grouped under **Video players** and **Other tools**. Anything already installed is listed as found and left alone. Run the wizard again any time with `watch-smthn --setup`. It is skipped in CI, during `--update`, and when `WATCH_SMTHN_NO_SETUP=1` is set. Everything it installs is written to `~/.config/watch-smthn/installed.json`, which is how uninstalling knows what is safe to remove.

### Uninstalling

```bash
watch-smthn --uninstall
```

watch-smthn itself always goes: the app, its venv and Python packages (streamlink included, if the wizard put it there), and the `watch-smthn` command (`~/.local/bin` link, or the `PATH` entry on Windows). A git clone keeps its source; only its venv goes. Then pick what else to remove, check the list of exactly what that means, and confirm:

- **Settings & data**: your config (and its `.bak`), favorites and logs. Other files you keep in that folder stay.
- **Video players** and **Other tools**: one row for each one the setup wizard installed, from its record. A player you installed yourself never shows up here.

**Everything below** ticks them all. It all happens in the same window. On Windows the app can't delete its own folder while it runs, so that one step happens in the background a few seconds after it closes; if something stays locked, `%TEMP%\watch-smthn-uninstall.log` says what to delete by hand.

**One clone, both tabs.** Because the two platforms keep separate venvs, an Ubuntu tab and a PowerShell tab of the same clone in one Windows Terminal window can both run `watch-smthn` without touching each other: each installer only ever manages its own directory. If the clone was installed before that split, run each script once to migrate. `.\install.ps1` moves your `PATH` entry from `.venv\Scripts` to `.venv-win\Scripts` and says so, while `./install.sh` reclaims `.venv` when it finds a Windows build in it and says so too.

To do it by hand instead:

```bash
python3 -m venv .venv
.venv/bin/pip install -e .
```

**Which terminal.** Tested in Windows Terminal (PowerShell and WSL tabs) and plain Linux terminals. Classic conhost, the legacy Windows console, is unsupported: its raster font mangles the TUI's box drawing and emoji. Use Windows Terminal.

### Updating

```bash
watch-smthn --update
```

A one-liner install checks GitHub for a newer release every time the app starts, and every 6 hours while it stays open, and says so in a notice at the bottom right. Its **Reload to apply update** button installs the release and opens the app again; close the notice and a green **✓ Update available** next to the version number brings it back. The **↑** next to the version number checks right away. `watch-smthn --debug` logs what each check found. `--update` installs it from the command line: on Linux and WSL it hands over to the installer in the same terminal, while on Windows it finishes in a new PowerShell window, because the running `watch-smthn.exe` cannot replace itself. A git checkout is never modified; the notice and `--update` tell you to `git pull` instead.

To turn the launch-time check off, put `update-check: false` in the config or set `WATCH_SMTHN_NO_UPDATE_CHECK=1`. `--update` always checks.

**Publishing a release** (maintainers): bump `__version__` in `watch_smthn/__init__.py`, merge, then push a matching tag, for example `git tag v0.2.0 && git push origin v0.2.0`. CI fails a tag that does not match `__version__`. Installs from before 0.2.0 have no updater, so they need the one-liner re-run once.

### Checking an installation

```bash
watch-smthn --doctor
```

One fact per line: the version and how it was installed, where the config and favorites files are, which command `watch-smthn` resolves to and whether this shell can reach it, what each player resolved to, which editor `ctrl+e` will use, the URL opener, and whether `streamlink` is present. It creates no files, launches nothing, and exits non-zero only when no player at all was found, which is what the install scripts key their hints off. The output is safe to paste into a bug report.

By hand, without the command on `PATH`: `.venv/bin/watch-smthn --doctor`.

## Run

```bash
watch-smthn
```

That is the install scripts' work. Without them, or before opening a new shell:

```bash
.venv/bin/watch-smthn
# or
.venv/bin/python -m watch_smthn
```

On Windows, by hand: `.\.venv-win\Scripts\watch-smthn.exe`.

### Debugging

```bash
watch-smthn --debug
# or .venv/bin/watch-smthn --debug
```

Traces the decisions behind a launch to `~/.config/watch-smthn/debug.log`: which config file was read, which `player_paths` override matched, the exact command built for a channel, the pid `spawn` got back, and the full traceback when it raises. Use `--debug-log PATH` to write somewhere else, or set `WATCH_SMTHN_DEBUG=1` to turn it on without changing how you launch the app.

Nothing is logged unless you ask for it, and the file sits outside the repository so the TUI keeps the terminal to itself.

mpv runs with `--no-terminal`, so its own messages reach neither the terminal nor the handle the app captures. Under `--debug` it is handed a log file of its own instead, which is what the failure toast reads from once the settle window closes; that file is removed after the one read.

### When a launch fails

Before a URL reaches a player it is checked structurally: an empty row, a missing `http://` scheme, or an unsupported scheme is refused with a toast naming the reason rather than being handed on to fail in silence.

After that the app does not second-guess the stream. A couple of seconds after launching, if the player exited with a failure the toast shows the useful lines from its own output, such as the ffmpeg error behind a dead source. A player still running is left alone. Nothing is ever blocked on a pre-flight network check, because plenty of live sources reject a plain probe while opening normally in a real player.

## Keybinds

| Key           | Action                |
| ------------- | --------------------- |
| `q`, `ctrl+c` | Quit                  |
| `esc`         | Clear search          |
| `/`           | Focus search          |
| `enter`       | Play the selected row |
| `p`           | Pick a player         |
| `f`           | Toggle favorite       |
| `ctrl+e`      | Open the config file  |
| `ctrl+r`      | Reload config         |
| `left`        | Focus Categories      |
| `right`       | Focus Channels        |

## Configuration

### Where it lives

The app loads the first file it finds, checking directories in this order and filenames within each directory:

- `~/.config/watch-smthn/config.yaml`
- `~/.config/watch-smthn/config.yml`
- `~/.config/watch-smthn/config.json`
- `~/.watch-smthn/config.yaml`
- `~/.watch-smthn/config.yml`
- `~/.watch-smthn/config.json`

The extension picks the parser: `.yaml` and `.yml` go through `yaml.safe_load`, `.json` through `json.loads`. If nothing matches, the bundled `watch_smthn/data/default_config.yaml` is used, which ships a single built-in `iptv` source.

Favorites are stored separately at `~/.config/watch-smthn/favorites.json`. The app writes that file itself, so edit the YAML and leave the JSON alone.

### Top-level keys

| Key             | Purpose                                                     |
| --------------- | ----------------------------------------------------------- |
| `sources`       | Everything that appears in the Sources panel.               |
| `players`       | Extra players beyond the four built-ins.                    |
| `player_paths`  | Absolute paths for players that discovery misses.           |
| `editor`        | The editor `ctrl+e` opens the config in.                    |
| `add-iptv-urls` | Extra playlist URLs merged into the built-in `iptv` source. |
| `update-check`  | `false` turns off the launch-time check for a new release.  |

Anything else in the file is ignored.

### A complete example

Every key in one file, with made-up sources and paths to swap for your own:

```yaml
# Your own playlists. Rows take their Group and Country from the file,
# unless you set them here.
sources:
  - name: My TV
    type: tv
    urls:
      - https://example.com/playlists/my-channels.m3u
      - url: https://example.com/live/news.m3u8
        title: Example News
        group: News
        country: US

  # Live streams, played through streamlink. The source name picks the site.
  - name: Twitch
    type: st
    urls:
      - some_streamer
      - another_streamer

  # YouTube takes video IDs: the part after watch?v= in a video's link.
  - name: YouTube
    type: st
    urls:
      - aBcDeFgHiJk

  # Bilibili and Dailymotion take video IDs too, from the end of a video's link.
  - name: Bilibili
    type: st
    urls:
      - BV1xx411c7mD

  - name: Dailymotion
    type: st
    urls:
      - x8abcde

  # AfreecaTV takes the streamer's ID, like Twitch.
  - name: AfreecaTV
    type: st
    urls:
      - some_streamer

# More playlists for the built-in iptv source.
add-iptv-urls:
  - https://example.com/playlists/extra.m3u

# Players installed somewhere watch-smthn doesn't look. Windows paths
# work under WSL too, as /mnt/d/...
player_paths:
  mpv: D:\Apps\mpv\mpv.exe
  vlc: D:\Apps\VLC\vlc.exe
  streamlink: D:\Apps\streamlink\bin\streamlink.exe

# What ctrl+e opens the config in. A plain command works everywhere.
editor: code

# Set to false to stop checking for new versions at launch.
update-check: true
```

The same file works on Windows and under WSL, so you can copy it to both homes (`C:\Users\<you>\.config\watch-smthn\config.yaml` and `~/.config/watch-smthn/config.yaml`): under WSL, Windows paths in `player_paths` are read as `/mnt/<drive>/...`. On plain Linux, leave `player_paths` out, since players in `/usr/bin` are found on their own, or use Linux paths there. A configured path isn't checked, so one that doesn't exist on that machine makes the player fail when you press play.

### sources example:

```yaml
sources:
  - name: Other TV
    type: tv
    categories: true
    urls:
      - https://example.com/playlist_usa.m3u8
      - url: https://example.com/VIDEO_1.m3u8
        title: Some Channel
        group: News
        country: US
  - name: Twitch
    type: st
    categories: false
    urls:
      - Twitch
      - NASA
```

| Key          | Type         | Default                           | Notes                                                                                        |
| ------------ | ------------ | --------------------------------- | -------------------------------------------------------------------------------------------- |
| `name`       | str          | required                          | Sidebar label. `iptv` is reserved; a second source with that name is skipped with a warning. |
| `type`       | `tv` or `st` | `tv`                              | `tv` reads playlists and direct streams, `st` holds streamlink handles.                      |
| `urls`       | list         | `[]`                              | Plain strings, or mappings as described below.                                               |
| `categories` | bool         | `true` for `tv`, `false` for `st` | `false` hides the Categories panel while this source is selected.                            |
| `source`     | str          | legacy                            | Old single-URL form, folded into `urls` on load.                                             |
| `streamers`  | list         | legacy                            | Old handle list for `st` sources, folded into `urls` on load.                                |

### URL sub-entries

An entry in `urls` is either a plain string, meaning "load this and use whatever the file says", or a mapping that lets you name the result yourself.

| Key | One row (an HLS playlist, or a URL that failed to load) | Many rows (a channel list) |
| --- | --- | --- |
| `url` | Required. The location to load. | Same. |
| `title` | Becomes the row's Name. | Becomes the row's Group, but only when `group` is absent. |
| `group` | Becomes the row's Group, overriding the default. | Becomes the Group for every row, replacing the file's own `group-title`. |
| `country` | Becomes the row's Country. | Becomes the Country for every row, replacing the file's own `tvg-country`. |

Some details worth knowing:

- On a single row, the default Group is the source name, unless that would duplicate the row's own Name, in which case it is left blank.
- Overrides are applied unconditionally so nothing you typed is dropped, including over values the file already supplied.
- If a mapping turns out to point at a channel list, `title` has nothing left to do once `group` is set, and is ignored.
- If the fetch fails or returns no rows, the row falls back to the title if there is one, otherwise to the URL filename with separators turned into spaces. Its Group becomes the source name unless that would duplicate the Name.
- `country` is stored exactly as you write it, and the `country:` search parameter matches exactly, so use codes like `US` or `PH` rather than country names.

### Set up another player

```yaml
players:
  - name: Custom Player
    type: custom
    command: [myplayer]
    args: ["--fullscreen"]
    default: true
```

| Key            | Type                                                                    | Default  | Notes                                                                                                 |
| -------------- | ----------------------------------------------------------------------- | -------- | ----------------------------------------------------------------------------------------------------- |
| `name`         | str                                                                     | `Custom` | Shown in the player picker.                                                                           |
| `type`         | one of `mpv`, `vlc`, `ffplay`, `iptv`, `sling`, `plex`, `web`, `custom` | `custom` | `web` opens the browser; every other type runs `command`. An unknown type is treated as `custom`.     |
| `command`      | list of str                                                             | `[]`     | Executable plus any fixed leading arguments. Empty means the `type` itself is used as the executable. |
| `args`         | list of str                                                             | `[]`     | Extra arguments inserted after `command` and before the URL.                                          |
| `default`      | bool                                                                    | `false`  | Marks this as the preferred player.                                                                   |

Four players are built in: MPV (default), VLC, ffplay, and Open in browser. The browser player uses the system default browser: `os.startfile` on Windows, otherwise the first of `xdg-open`, `wslview` and `explorer.exe` that is installed, so a bare WSL install still reaches the Windows browser. The browser is only offered for streamer rows (Twitch, YouTube and the other `type: st` platforms), since a TV row is a raw stream URL a browser can't play. A player only appears in the picker if its command is found on `PATH`, which is why an empty `command` list plus a `custom` type never shows up.

### player_paths

Points a player at an executable that auto-discovery never finds. Keys are the built-in player keys (`mpv`, `vlc`, `ffplay`), the player's `name`, or `streamlink` for the streamlink helper, values are the path.

```yaml
player_paths:
  mpv: C:\ProgramData\chocolatey\lib\mpv.install\tools\mpv.exe
  VLC: /mnt/c/Program Files/VideoLAN/VLC/vlc.exe
  streamlink: D:\tools\streamlink\streamlink.exe
```

An override is used exactly as written, without an existence check, so a wrong path shows up as a failed launch naming the path instead of silently dropping the player. Under WSL a `C:\...` or `C:/...` value is rewritten to `/mnt/c/...` first, so the same line works on Windows and on Linux. The default Windows install of streamlink (`C:\Program Files\Streamlink\bin`, or `/mnt/c/Program Files/Streamlink/bin` under WSL) is found on its own, so `streamlink:` is only needed for a custom location.

### editor

```yaml
editor: code
```

`ctrl+e` splits this value the way a shell would, so `editor: "code --wait"` and `editor: "kitty -e vim"` both work. It is checked before `VISUAL` and `EDITOR`, which are only consulted when `editor` is unset. The first word may be an absolute path (`editor: /usr/bin/nano`), and everything after it is passed to that command as arguments. Windows paths work as written, backslashes included: `editor: C:\Program Files\Notepad++\notepad++.exe`. To add arguments after a path with spaces, quote the path, as in `editor: '"C:\Program Files\Notepad++\notepad++.exe" -multiInst'`. Under WSL a Windows path is read as `/mnt/<drive>/...`, like `player_paths`, so the same line works on both.

On Windows, with `editor` unset, the `.yaml` file association is used first. When there is no usable association, the editor is looked for in the known install locations in the order `code`, `notepad++`, `notepad`, and a machine with none of them reports all three by name instead of silently opening nothing. Under WSL the same Windows executables are found through `/mnt/c/...`.

### add-iptv-urls

Adds playlist URLs to the built-in `iptv` source without redefining it.

```yaml
# Append, skipping anything already listed
add-iptv-urls:
  - https://example.com/playlist.m3u8

# Or replace the built-in list entirely
add-iptv-urls:
  override: true
  urls:
    - https://example.com/playlist.m3u8
```

A plain list appends and deduplicates. The mapping form takes `override` and `urls`, and only `override: true` clears the existing entries. Items can be plain URLs or the same `url`/`title`/`group`/`country` mappings `urls` takes. This key has no effect on any other source.

### Reserved names and gotchas

- `iptv` is reserved. It always exists as a bundled source, so a user source with that name is dropped with a warning.
- Source names are unique regardless of case: a second `twitch` after `Twitch` is dropped with a warning.
- `type: st` rows play through `streamlink <url> best` on `enter`, so `streamlink` must be installed for those rows to play, and no other player has to be. `p` on one of those rows lets you pick between streamlink and opening the channel page in your browser.
- The platform for an `st` source is the source name lowercased, matched against Twitch, YouTube, Bilibili, Dailymotion, and AfreecaTV. An unmatched name still works; the handle is passed to streamlink as-is.
- Search parameters are `country:`, `lang:`, and `group:`. Plain text matches name, group, content type, country, and language.

### Editing

Adding a source from the app rewrites the config file in its own format (YAML or JSON). YAML comments do not survive that, so the first rewrite saves the original next to it as `config.yaml.bak`. A config that fails to parse is reported in a notification and the app runs on the bundled defaults until it is fixed and reloaded.

`ctrl+e` opens the config file in your default editor, creating `~/.config/watch-smthn/config.yaml` from the bundled default if it does not exist yet. `ctrl+r` reloads the config without restarting the application. The editor is picked from `editor` in the config, then, on Windows, the file association for the file and then the known install locations of `code`, `notepad++` and `notepad`; elsewhere `VISUAL`, then `EDITOR`, then `nano`.

## Tests

```bash
.venv/bin/python tests/regression.py
.venv/bin/python tests/updater.py
.venv/bin/python tests/manage.py
```

Each suite is a single script, using `asyncio` and Textual's own headless `run_test`, so no test framework needs installing. They print a pass count and exit nonzero on any failure. Both are hermetic: the regression suite points the home directory at a temporary sandbox and loads the playlists in `tests/fixtures`, so it never reads or writes your real config or favorites and never touches the network.

## Project layout

- `watch_smthn/app.py`: the main screen, wiring widgets to the rules below; `app.tcss` holds its CSS.
- `watch_smthn/screens.py`: the player picker and Add Source dialogs.
- `watch_smthn/widgets.py`, `theme.py`: the channel table, panel borders, and colours.
- `watch_smthn/catalog.py`: loading a source's rows, then filtering, ordering, and categories. No Textual import.
- `watch_smthn/config.py`: config discovery, source normalization, and writing new sources back out.
- `watch_smthn/m3u_parser.py`: M3U parsing, HLS playlist collapsing, and per-entry overrides.
- `watch_smthn/models.py`: `Channel`, `Playlist`, `Player`, and `EntryMeta`.
- `watch_smthn/players.py`: the built-in players, discovery, launching, and the streamlink command.
- `watch_smthn/launchers.py`: platform-specific process spawning, executable discovery, the URL opener and editor.
- `watch_smthn/updater.py`: the release check and `--update`.
- `watch_smthn/doctor.py`: the `--doctor` report.
- `watch_smthn/deps.py`, `manage.py`, `wizard.py`: what `--setup` can install and how, running setup and uninstall, and their two wizards.
- `watch_smthn/favorites.py`: favorites persistence.
- `tests/regression.py`, `tests/updater.py`, `tests/manage.py`, `tests/fixtures/`: the test suites and their offline playlists.

## License

[CC BY-NC-SA 4.0](LICENSE), copyright Ltrademark.

You are free to share and remix this code, with attribution to Ltrademark, under three conditions: no commercial use, derivatives keep the same license, and you indicate whether you changed anything. No resale, no profit.

Creative Commons is not a lawyer and this is not legal advice. The full terms are in [LICENSE](LICENSE).
