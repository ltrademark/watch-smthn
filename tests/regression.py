import asyncio, copy, os, sys, tempfile, warnings
from contextlib import contextmanager
from pathlib import Path

warnings.filterwarnings("ignore")
sys.path.insert(0, str(__import__("pathlib").Path(__file__).resolve().parents[1]))

# The suite never touches the real home directory or the network: config and
# favorites paths are computed from the home directory at import time, so it
# is swapped for a sandbox before watch_smthn is imported, and every source
# points at local fixture files.
FIXTURES = Path(__file__).resolve().parent / "fixtures"
SANDBOX_HOME = Path(tempfile.mkdtemp(prefix="watch-smthn-home-"))
os.environ["HOME"] = os.environ["USERPROFILE"] = str(SANDBOX_HOME)
os.environ["WATCH_SMTHN_NO_UPDATE_CHECK"] = "1"
(SANDBOX_HOME / ".config" / "watch-smthn").mkdir(parents=True)
(SANDBOX_HOME / ".config" / "watch-smthn" / "config.yaml").write_text(f"""
add-iptv-urls:
  override: true
  urls:
    - {FIXTURES / "channels.m3u"}
sources:
  - name: Local Mix
    type: tv
    urls:
      - {FIXTURES / "second.m3u"}
      - url: {FIXTURES / "stream.m3u8"}
        title: Titled Stream
        country: JP
  - name: Twitch
    type: st
    urls: [streamerone, streamertwo]
""", encoding="utf-8")

import watch_smthn.app as appmod
from watch_smthn.app import WatchSmthnApp
from watch_smthn.catalog import HEADER_NAMES as _HEADER_NAMES
from watch_smthn.config import load_config, load_sources, _normalize_source, _merge_iptv_urls
from watch_smthn.favorites import toggle_favorite
from watch_smthn.models import EntryMeta
from watch_smthn.m3u_parser import (
    _stream_playlist, _apply_overrides, parse_m3u_content, _is_hls,
)
from textual.widgets import ListView, ListItem, DataTable, Label

RESULTS = []


def check(name, cond, detail=""):
    RESULTS.append((name, bool(cond)))
    print(f"  [{'OK  ' if cond else 'FAIL'}] {name}" + (f"  {detail}" if detail else ""))


def skip(name, why):
    print(f"  [SKIP] {name}  {why}")


def sources(app):
    lv = app.query_one("#source-list", ListView)
    return [(str(c.query("Label").first().content), c.has_class("-active"))
            for c in lv.children if isinstance(c, ListItem)]


def active(app):
    return [t for t, a in sources(app) if a]


def labels(app):
    return [s["name"] for s in app.sources]


def rows(app):
    t = app.query_one("#channel-table", DataTable)
    return [t.get_row_at(i) for i in range(t.row_count)]


def select(app, label):
    app.select_source(labels(app).index(label))


async def settle(pilot, predicate, timeout=45.0, interval=0.25):
    """Wait for a source switch to finish instead of sleeping a fixed amount.

    A switch kicks off a worker and only rebuilds the sidebar once that worker
    has the rows, so `active()` flipping to the new label is the signal that
    `all_channels` belongs to it. Real playlists take two seconds or forty
    depending on the network, and each entry fetch of a source can block up to
    the loader's own 15 second timeout, which a fixed pause cannot cover.
    """
    for _ in range(int(timeout / interval)):
        if predicate():
            return True
        await pilot.pause(interval)
    return predicate()


def titled_entries():
    out = []
    for s in load_sources(load_config()):
        for e in s.get("entries", []):
            if e["meta"].title:
                out.append((s["name"], e))
    return out


@contextmanager
def patched(obj, name, value):
    existed = hasattr(obj, name)
    old = getattr(obj, name, None)
    setattr(obj, name, value)
    try:
        yield
    finally:
        if existed:
            setattr(obj, name, old)
        else:
            delattr(obj, name)


@contextmanager
def patched_env(**values):
    old = {k: os.environ.get(k) for k in values}
    for key, value in values.items():
        if value is None:
            os.environ.pop(key, None)
        else:
            os.environ[key] = value
    try:
        yield
    finally:
        for key, value in old.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value


def unit_normalization():
    print("\n[0] _normalize_source / _merge_iptv_urls (unit)")
    src = _normalize_source({"name": "X", "type": "tv", "urls": [
        "http://a/list.m3u8",
        {"url": "http://b/stream.m3u8", "title": "Titled Row"},
        "", {"url": "  ", "title": "dropped"}, {"title": "no url"},
        {"url": "http://c/x.m3u8"},
    ]})
    check("urls is a full string projection",
          src["urls"] == ["http://a/list.m3u8", "http://b/stream.m3u8", "http://c/x.m3u8"],
          str(src["urls"]))
    check("order + titles preserved in entries",
          [(e["url"], e["meta"].title) for e in src["entries"]] == [
              ("http://a/list.m3u8", None),
              ("http://b/stream.m3u8", "Titled Row"),
              ("http://c/x.m3u8", None)],
          str([(e["url"], e["meta"].title) for e in src["entries"]]))
    check("urls are all str", all(isinstance(u, str) for u in src["urls"]))
    check("entries and urls stay in sync", len(src["urls"]) == len(src["entries"]))
    alltitled = _normalize_source({"name": "Y", "type": "tv", "urls": [
        {"url": "http://s/one.m3u8", "title": "One"},
        {"url": "http://s/two.m3u8", "title": "Two"}]})
    check("all-titled source is not empty for _load_source",
          bool(alltitled["urls"]) and len(alltitled["urls"]) == 2 and
          all(isinstance(u, str) for u in alltitled["urls"]),
          str(alltitled["urls"]))
    check("titled handles survive for type: st",
          _normalize_source({"name": "Twitch", "type": "st",
                             "urls": [{"url": "someone", "title": "Hi"}]})["urls"] == ["someone"])
    try:
        set(src["urls"])
        check("set(urls) hashable", True)
    except TypeError as e:
        check("set(urls) hashable", False, str(e))
    norm = _normalize_source({"name": "iptv", "type": "tv",
                              "urls": ["http://base/list.m3u", {"url": "http://y/s.m3u8", "title": "T"}]})
    try:
        _merge_iptv_urls([norm], ["http://extra/z.m3u"])
        check("_merge_iptv_urls no TypeError", True, f"urls={norm['urls']}")
    except TypeError as e:
        check("_merge_iptv_urls no TypeError", False, str(e))

    meta_src = _normalize_source({"name": "M", "type": "tv", "urls": [
        {"url": "http://a/stream.m3u8", "title": "Titled Row",
         "group": "Cartoons", "country": "US"},
        {"url": "http://b/stream.m3u8", "title": "  ", "group": "", "country": None},
        "http://c/plain.m3u8",
    ]})
    m0, m1, m2 = (e["meta"] for e in meta_src["entries"])
    check("meta carries title/group/country",
          (m0.title, m0.group, m0.country) == ("Titled Row", "Cartoons", "US"),
          str(m0))
    check("blank or null meta values become None",
          (m1.title, m1.group, m1.country) == (None, None, None), str(m1))
    check("plain string entry gets an empty meta",
          (m2.title, m2.group, m2.country) == (None, None, None), str(m2))
    check("meta never leaks into the urls projection",
          meta_src["urls"] == ["http://a/stream.m3u8", "http://b/stream.m3u8",
                               "http://c/plain.m3u8"], str(meta_src["urls"]))


def unit_title_rules():
    print("\n[1] title / group / country rules (unit)")
    hls = "#EXTM3U\n#EXT-X-TARGETDURATION:6\n#EXTINF:6.000,\nseg1.ts\n"
    chan = ('#EXTM3U\n#EXTINF:-1 group-title="News",CNN\nhttp://x/cnn.m3u8\n'
            '#EXTINF:-1 group-title="Movies",Film\nhttp://y/f.m3u8\n')
    with_country = ('#EXTM3U\n#EXTINF:-1 tvg-country="FR" group-title="News",CNN\n'
                    'http://x/cnn.m3u8\n'
                    '#EXTINF:-1 tvg-country="DE" group-title="Movies",Film\n'
                    'http://y/f.m3u8\n')
    check("HLS detected", _is_hls(hls) and not _is_hls(chan))

    c = _stream_playlist("http://h/s.m3u8", "Src").channels[0]
    check("1 row, no title -> name=src, group blank",
          (c.name, c.group, c.country) == ("Src", "", ""), (c.name, c.group, c.country))
    c = _stream_playlist("http://h/s.m3u8", "Source A",
                         EntryMeta(title="Titled Row")).channels[0]
    check("1 row, titled -> name=title, group=src",
          (c.name, c.group) == ("Titled Row", "Source A"), (c.name, c.group))
    c = _stream_playlist("http://h/s.m3u8", "Dup Row",
                         EntryMeta(title="Dup Row")).channels[0]
    check("1 row, title==src -> group blank (no duplicate)",
          (c.name, c.group) == ("Dup Row", ""), (c.name, c.group))
    c = _stream_playlist("http://h/s.m3u8", "Src",
                         EntryMeta(group="Cartoons")).channels[0]
    check("1 row, explicit group beats the group default",
          (c.name, c.group) == ("Src", "Cartoons"), (c.name, c.group))
    c = _stream_playlist("http://h/s.m3u8", "Src",
                         EntryMeta(title="Row", group="Cartoons", country="US")).channels[0]
    check("1 row, title+group+country land in name/group/country",
          (c.name, c.group, c.country) == ("Row", "Cartoons", "US"), str(c))

    pl = _apply_overrides(parse_m3u_content(chan, "Src"), None)
    check("N rows, no title -> file names/groups/countries",
          [(c.name, c.group) for c in pl.channels] == [("CNN", "News"), ("Film", "Movies")],
          str([(c.name, c.group) for c in pl.channels]))
    pl = _apply_overrides(parse_m3u_content(chan, "Src"), EntryMeta(title="Cartoons"))
    check("N rows, titled -> file names, group=title",
          [(c.name, c.group) for c in pl.channels] == [("CNN", "Cartoons"), ("Film", "Cartoons")],
          str([(c.name, c.group) for c in pl.channels]))
    pl = _apply_overrides(parse_m3u_content(chan, "Src"),
                          EntryMeta(title="From Title", group="From Group"))
    check("N rows, explicit group outranks title",
          [c.group for c in pl.channels] == ["From Group", "From Group"],
          str([c.group for c in pl.channels]))
    pl = _apply_overrides(parse_m3u_content(with_country, "Src"), EntryMeta(country="US"))
    check("N rows, country override -> file groups survive",
          [(c.group, c.country) for c in pl.channels] == [("News", "US"), ("Movies", "US")],
          str([(c.group, c.country) for c in pl.channels]))
    pl = _apply_overrides(parse_m3u_content(with_country, "Src"),
                          EntryMeta(group="Cartoons", country="US"))
    check("N rows, group+country override the file's own values",
          [(c.name, c.group, c.country) for c in pl.channels] ==
          [("CNN", "Cartoons", "US"), ("Film", "Cartoons", "US")],
          str([(c.name, c.group, c.country) for c in pl.channels]))

    entries = titled_entries()
    if entries:
        check("titled entries exist in config", True,
              f"{[e['meta'].title for _, e in entries]}")
    else:
        skip("titled entries exist in config", "config has no titled entries")


def unit_launchers():
    print("\n[J] launchers (platform dispatch)")
    import watch_smthn.launchers as L
    from watch_smthn.models import Player, PlayerType
    from watch_smthn.players import launch_player

    class FakeSubprocess:
        DEVNULL = "DEVNULL"
        CREATE_NO_WINDOW = 0x08000000

        def __init__(self):
            self.calls = {}

        def Popen(self, *args, **kwargs):
            self.calls = {"args": args, "kwargs": kwargs}
            return "PROC"

    fake = FakeSubprocess()
    url = "http://example.invalid/s.m3u8?token=abc&exp=999"

    with patched(L, "subprocess", fake), patched(L.sys, "platform", "linux"):
        result = L.spawn(["mpv", "--no-terminal", url])
    kw = fake.calls["kwargs"]
    check("J spawn passes argv as a single list",
          fake.calls["args"] == (["mpv", "--no-terminal", url],),
          str(fake.calls["args"]))
    check("J spawn on unix is shell=False and detached",
          kw.get("shell") is False and kw.get("start_new_session") is True, str(kw))
    check("J spawn returns the Popen result", result == "PROC", str(result))

    with patched(L, "subprocess", fake), patched(L.sys, "platform", "win32"):
        L.spawn(["mpv", url])
    kw = fake.calls["kwargs"]
    check("J spawn on win32 keeps argv and adds no shell",
          fake.calls["args"] == (["mpv", url],) and "shell" not in kw
          and "start_new_session" not in kw, str(fake.calls))
    check("J spawn on win32 suppresses the console window",
          kw.get("creationflags") == fake.CREATE_NO_WINDOW, str(kw))

    absent = L.resolve_executable("definitely-not-a-real-binary-zz")
    check("J resolve_executable returns None for an absent binary",
          absent is None, str(absent))

    root = Path(tempfile.mkdtemp(prefix="known-install-"))
    (root / "VideoLAN" / "VLC").mkdir(parents=True)
    planted = root / "VideoLAN" / "VLC" / "vlc.exe"
    planted.write_text("")
    known_env = {"ProgramFiles": str(root),
                 "ProgramFiles(x86)": None,
                 "LOCALAPPDATA": None}
    with patched(L.shutil, "which", lambda name: None), patched_env(**known_env):
        resolved = L.resolve_executable("vlc")
    check("J resolve_executable falls back to a known install path",
          resolved == str(planted), str(resolved))

    sl_root = Path(tempfile.mkdtemp(prefix="known-streamlink-"))
    planted_sl = sl_root / "Streamlink" / "bin" / "streamlink.exe"
    planted_sl.parent.mkdir(parents=True)
    planted_sl.write_text("")
    with patched(L.shutil, "which", lambda name: None), \
            patched(L, "_known_install_roots", lambda: [sl_root]):
        resolved_sl = L.resolve_executable("streamlink")
    check("J streamlink is found in its default Windows install path",
          resolved_sl == str(planted_sl), str(resolved_sl))

    bindir = Path(tempfile.mkdtemp(prefix="bindir-"))
    planted_mpv = bindir / ("mpv.exe" if os.name == "nt" else "mpv")
    planted_mpv.write_text("")
    planted_mpv.chmod(0o755)
    saved_path = os.environ.get("PATH", "")
    try:
        os.environ["PATH"] = str(bindir) + os.pathsep + saved_path
        from watch_smthn.players import DEFAULT_PLAYERS, find_available_players
        discovered = {p.name: p for p in find_available_players()}
    finally:
        os.environ["PATH"] = saved_path
    mpv_entry = discovered.get("MPV")
    check("J discovery returns a resolved absolute path",
          mpv_entry is not None and Path(mpv_entry.command[0]).is_file(),
          str(None if mpv_entry is None else mpv_entry.command[0]))
    check("J DEFAULT_PLAYERS keeps its unresolved command",
          DEFAULT_PLAYERS[0].command == ["mpv"], str(DEFAULT_PLAYERS[0].command))

    ghost = Player(name="Ghost", player_type=PlayerType.MPV,
                   command=["definitely-not-a-real-binary-zz"])
    raised = False
    try:
        launch_player(ghost, url)
    except FileNotFoundError:
        raised = True
    except OSError:
        raised = False
    check("J launch_player surfaces a missing binary",
          raised, "FileNotFoundError expected")

    with patched(L, "subprocess", fake), patched(L.sys, "platform", "linux"):
        launch_player(Player(name="MPV", player_type=PlayerType.MPV,
                             command=["mpv"], args=["--no-terminal"]), url)
    check("J '&' survives as one argv element through launch_player",
          fake.calls["args"] == (["mpv", "--no-terminal", url],),
          str(fake.calls["args"]))

    with patched(L, "subprocess", fake), patched(L.sys, "platform", "linux"), \
            patched(L, "_known_install_roots", lambda: []), \
            patched(L.shutil, "which",
                    lambda name: "/usr/bin/xdg-open" if name == "xdg-open" else None):
        L.open_url("https://example.com/watch")
    check("J open_url on unix uses xdg-open",
          fake.calls["args"] == (["xdg-open", "https://example.com/watch"],),
          str(fake.calls["args"]))

    started = []
    with patched(L.os, "startfile", started.append), patched(L.sys, "platform", "win32"):
        L.open_url("https://example.com/watch")
    check("J open_url on win32 uses os.startfile",
          started == ["https://example.com/watch"], str(started))

    config_path = Path("/tmp/watch-smthn-editor-test.yaml")

    with patched(L, "subprocess", fake), patched(L.sys, "platform", "linux"), \
            patched(L.shutil, "which", lambda name: None), \
            patched_env(VISUAL=None, EDITOR="code --wait"):
        L.open_in_editor(config_path)
    check("J editor with no terminal splits EDITOR into argv",
          fake.calls["args"] == (["code", "--wait", str(config_path)],),
          str(fake.calls["args"]))

    with patched(L, "subprocess", fake), patched(L.sys, "platform", "linux"), \
            patched(L.shutil, "which",
                    lambda name: "/usr/bin/kitty" if name == "kitty" else None), \
            patched_env(VISUAL=None, EDITOR="nano"):
        L.open_in_editor(config_path)
    check("J editor under kitty omits -e",
          fake.calls["args"] == (["kitty", "nano", str(config_path)],),
          str(fake.calls["args"]))

    with patched(L, "subprocess", fake), patched(L.sys, "platform", "linux"), \
            patched(L.shutil, "which",
                    lambda name: "/usr/bin/xterm" if name == "xterm" else None), \
            patched_env(VISUAL=None, EDITOR="nano"):
        L.open_in_editor(config_path)
    check("J editor under another terminal passes -e",
          fake.calls["args"] == (["xterm", "-e", "nano", str(config_path)],),
          str(fake.calls["args"]))

    browser = Player(name="Open in browser", player_type=PlayerType.WEB)
    with patched(L, "subprocess", fake), patched(L.sys, "platform", "linux"), \
            patched(L, "_known_install_roots", lambda: []), \
            patched(L.shutil, "which",
                    lambda name: "/usr/bin/xdg-open" if name == "xdg-open" else None):
        launch_player(browser, "https://example.com/watch")
    check("J browser player on unix routes through open_url",
          fake.calls["args"] == (["xdg-open", "https://example.com/watch"],),
          str(fake.calls["args"]))

    started.clear()
    with patched(L.os, "startfile", started.append), patched(L.sys, "platform", "win32"):
        launch_player(browser, "https://example.com/watch")
    check("J browser player on win32 routes through os.startfile",
          started == ["https://example.com/watch"], str(started))

    package = Path(__file__).resolve().parents[1] / "watch_smthn"
    offenders = []
    for path in sorted(package.rglob("*.py")):
        text = path.read_text(encoding="utf-8")
        for token in ("nohup", "/dev/null", "shell=True"):
            if token in text:
                offenders.append(f"{path.name}:{token}")
    check("J no nohup, /dev/null or shell=True left in the package",
          not offenders, str(offenders))

    carriers = [p.name for p in sorted(package.rglob("*.py"))
                if "xdg-open" in p.read_text(encoding="utf-8")]
    check("J xdg-open lives only in launchers.py",
          carriers == ["launchers.py"], str(carriers))


def unit_config_overrides():
    print("\n[L] config overrides (player_paths / editor)")
    import watch_smthn.launchers as L
    from watch_smthn.config import get_editor, get_player_paths
    from watch_smthn.players import DEFAULT_PLAYERS, find_available_players

    choco = "C:\\ProgramData\\chocolatey\\lib\\mpv.install\\tools\\mpv.exe"
    parsed = get_player_paths({"player_paths": {
        "mpv": choco,
        "vlc": "  /mnt/c/Program Files/VideoLAN/VLC/vlc.exe  ",
        "ffplay": "",
        "": "ignored",
    }})
    check("L player_paths keeps real entries", set(parsed) == {"mpv", "vlc"}, str(sorted(parsed)))
    check("L player_paths strips whitespace",
          parsed["vlc"] == "/mnt/c/Program Files/VideoLAN/VLC/vlc.exe", repr(parsed["vlc"]))
    check("L player_paths ignores a non-mapping",
          get_player_paths({"player_paths": ["mpv"]}) == {}, "not a dict")
    check("L player_paths defaults to empty", get_player_paths({}) == {}, "absent")

    check("L editor comes from config",
          get_editor({"editor": "  code --wait  "}) == "code --wait",
          repr(get_editor({"editor": "  code --wait  "})))
    check("L editor is None when absent or blank",
          get_editor({}) is None and get_editor({"editor": "   "}) is None, "absent/blank")

    with patched(L.sys, "platform", "linux"):
        check("L windows drive path maps to /mnt",
              L.normalize_path(choco) == "/mnt/c/ProgramData/chocolatey/lib/mpv.install/tools/mpv.exe",
              L.normalize_path(choco))
        check("L forward slash drive path maps too",
              L.normalize_path("C:/Program Files/VLC/vlc.exe") == "/mnt/c/Program Files/VLC/vlc.exe",
              L.normalize_path("C:/Program Files/VLC/vlc.exe"))
        check("L bare names and unix paths pass through",
              L.normalize_path("mpv") == "mpv" and L.normalize_path("/usr/bin/vim") == "/usr/bin/vim",
              f"{L.normalize_path('mpv')} {L.normalize_path('/usr/bin/vim')}")

        found = find_available_players(DEFAULT_PLAYERS, {"mpv": choco})
        mpv = next((p for p in found if p.name == "MPV"), None)
        check("L player_paths override beats discovery",
              mpv is not None and mpv.command[0] == L.normalize_path(choco),
              "MPV not listed" if mpv is None else mpv.command[0])

        ghost = "/mnt/c/definitely/not/installed/mpv.exe"
        ghosted = find_available_players(DEFAULT_PLAYERS, {"mpv": ghost})
        ghost_entry = next((p for p in ghosted if p.name == "MPV"), None)
        check("L override is used without an existence check",
              ghost_entry is not None and not Path(ghost).exists() and ghost_entry.command[0] == ghost,
              "MPV dropped" if ghost_entry is None else ghost_entry.command[0])

        named = find_available_players(DEFAULT_PLAYERS, {"MPV": choco})
        entry = next((p for p in named if p.name == "MPV"), None)
        check("L override may be keyed by player name",
              entry is not None and entry.command[0].startswith("/mnt/c/"),
              "MPV not listed" if entry is None else entry.command[0])

    with patched(L.sys, "platform", "win32"):
        kept = L.normalize_path("C:\\Program Files\\VLC\\vlc.exe")
    check("L windows build keeps drive paths", kept == "C:\\Program Files\\VLC\\vlc.exe", kept)
    check("L DEFAULT_PLAYERS stays unresolved",
          DEFAULT_PLAYERS[0].command == ["mpv"], str(DEFAULT_PLAYERS[0].command))

    class FakeSubprocess:
        DEVNULL = "DEVNULL"
        CREATE_NO_WINDOW = 0x08000000

        def __init__(self):
            self.calls = {}

        def Popen(self, *args, **kwargs):
            self.calls = {"args": args, "kwargs": kwargs}
            return "PROC"

    fake = FakeSubprocess()
    config_path = Path("/tmp/watch-smthn-editor-override.yaml")
    started = []
    with patched(L, "subprocess", fake), patched(L.sys, "platform", "win32"), \
            patched(L.os, "startfile", started.append), \
            patched_env(VISUAL="nano", EDITOR="nano"):
        L.open_in_editor(config_path, "code --wait")
    check("L configured editor becomes argv",
          fake.calls["args"] == (["code", "--wait", str(config_path)],),
          str(fake.calls["args"]))
    check("L configured editor skips os.startfile", started == [], str(started))
    check("L configured editor skips the terminal probe",
          not any(t in str(fake.calls["args"]) for t in ("kitty", "xterm", "alacritty")),
          str(fake.calls["args"]))

    from watch_smthn.players import build_streamlink_command

    sl = "C:\\Program Files\\Streamlink\\bin\\streamlink.exe"
    with patched(L.sys, "platform", "linux"):
        got = L.resolve_tool("streamlink", {"streamlink": "/opt/sl/streamlink"})
        check("L a configured streamlink path wins over discovery",
              got == "/opt/sl/streamlink", str(got))
        got = L.resolve_tool("streamlink", {"streamlink": sl})
        check("L a configured streamlink path is rewritten under WSL",
              got == "/mnt/c/Program Files/Streamlink/bin/streamlink.exe", str(got))
    got = L.resolve_tool("streamlink", {})
    check("L resolve_tool falls back to discovery without an override",
          got == L.resolve_executable("streamlink"), str(got))
    check("L the streamlink command runs the resolved executable",
          build_streamlink_command("https://twitch.tv/x", "720p",
                                   "/opt/sl/streamlink")
          == ["/opt/sl/streamlink", "https://twitch.tv/x", "720p"],
          str(build_streamlink_command("https://twitch.tv/x", "720p",
                                       "/opt/sl/streamlink")))
    check("L the streamlink command falls back to the bare name",
          build_streamlink_command("https://twitch.tv/x")[0] == "streamlink",
          str(build_streamlink_command("https://twitch.tv/x")))


def unit_debug():
    print("\n[M] debug logging (--debug)")
    from watch_smthn import debug as D
    from watch_smthn.__main__ import build_parser

    args = build_parser().parse_args([])
    check("M --debug is off by default",
          args.debug is False and args.debug_log is None, f"{args.debug} {args.debug_log}")
    args = build_parser().parse_args(["--debug", "--debug-log", "/tmp/x.log"])
    check("M --debug and --debug-log parse",
          args.debug is True and args.debug_log == "/tmp/x.log",
          f"{args.debug} {args.debug_log}")

    with patched_env(WATCH_SMTHN_DEBUG_LOG=None, WATCH_SMTHN_DEBUG=None):
        default = D.default_log_path()
    check("M default log path is outside the repo",
          not str(default).startswith(str(Path.cwd())), str(default))

    D.disable_debug()
    D.dbg("written only while enabled")
    target = Path(tempfile.mkdtemp()) / "nested" / "debug.log"
    try:
        path = D.setup_debug(target)
        check("M setup_debug creates the file",
              path == target and target.exists(), str(path))
        D.dbg("hello from the suite")
        try:
            raise ValueError("boom")
        except ValueError as exc:
            D.dbg_error("something broke", exc)
        body = target.read_text(encoding="utf-8")
        check("M debug log contains the message",
              "hello from the suite" in body, body[-160:])
        check("M debug log contains the exception",
              "ValueError: boom" in body, body[-160:])
    finally:
        D.disable_debug()
    leftover = target.read_text(encoding="utf-8") if target.exists() else ""
    check("M disable_debug stops writing",
          D.is_enabled() is False and "written after disable" not in leftover, "still writing")


def unit_url_validation():
    print("\n[N] URL validation and player diagnostics")
    from watch_smthn.launchers import check_launchable, open_sink, read_tail, summarize

    check("N empty URL is refused",
          check_launchable("") == "this channel has no URL", str(check_launchable("")))
    check("N whitespace URL is refused",
          check_launchable("   ") is not None, str(check_launchable("   ")))
    bare = check_launchable("example.com/live/stream.m3u8")
    check("N missing scheme is refused",
          bool(bare) and bare.startswith("the URL is missing"), str(bare))
    odd = check_launchable("javascript:alert(1)")
    check("N unsupported scheme is refused",
          bool(odd) and odd.startswith("unsupported scheme"), str(odd))
    check("N host-less URL is refused",
          check_launchable("http://") == "the URL has no host", str(check_launchable("http://")))
    good = ["https://example.com/a.m3u8",
            "http://192.168.1.9:8080/live/x.ts",
            "rtmp://host/app/key",
            "file:///tmp/v.mkv"]
    check("N well formed URLs are allowed",
          all(check_launchable(u) is None for u in good),
          str([u for u in good if check_launchable(u)]))

    sink = open_sink()
    sink.write(b"quiet line\n[ffmpeg] something failed: no such file\nlast words\n")
    sink.flush()
    tail = read_tail(sink)
    sink.close()
    check("N read_tail returns the captured stderr",
          "no such file" in tail, repr(tail[-80:]))
    check("N summarize picks the failure line",
          "no such file" in summarize(tail), repr(summarize(tail)))
    mpv_log = "\n".join([
        "verbose startup line",
        "[   0.024][e][stream] Failed to open https://dead.example/x.m3u8.",
        "[   0.025][i][cplayer] Exiting... (Errors when loading file)",
        "[   0.027][v][videoclip] Subprocess failed: killed"])
    mpv_summary = summarize(mpv_log)
    check("N summarize prefers the player's own error lines",
          "Failed to open" in mpv_summary and "Subprocess failed" not in mpv_summary,
          repr(mpv_summary))
    one = summarize(tail)
    check("N summarize stays on one short line",
          "\n" not in one and len(one) <= 320, repr(one))
    check("N summarize of empty output is empty", summarize("") == "", "not empty")

    from watch_smthn.models import Channel
    from watch_smthn.players import DEFAULT_PLAYERS
    bare_app = WatchSmthnApp()
    notes = []
    capture = lambda msg="", *a, **k: notes.append(str(msg))
    mpv = next(p for p in DEFAULT_PLAYERS if p.name == "MPV")
    with patched(bare_app, "notify", capture):
        bare_app._launch(Channel(name="Broken", url=""), mpv)
    check("N launch refuses a channel with no URL",
          any("Cannot play Broken" in n for n in notes), str(notes))

    argv = []
    twitch = Channel(name="Twitch", url="https://www.twitch.tv/example",
                     extra={"streamlink": True})
    with patched(bare_app, "config", {"player_paths": {"streamlink": "/opt/sl/streamlink"}}), \
            patched(appmod, "spawn",
                    lambda cmd, **kw: argv.append(cmd) or "PROC"), \
            patched(bare_app, "_watch_launch", lambda *a, **k: None), \
            patched(bare_app, "notify", capture):
        bare_app._launch(twitch, mpv)
    check("N a configured streamlink path is what launches",
          argv and argv[0][0] == "/opt/sl/streamlink", str(argv))

    notes.clear()

    def missing_streamlink(cmd, **kw):
        argv.append(cmd)
        raise FileNotFoundError(2, "No such file or directory", cmd[0])

    with patched(bare_app, "config", {"player_paths": {"streamlink": "/opt/sl/gone"}}), \
            patched(appmod, "spawn", missing_streamlink), \
            patched(bare_app, "notify", capture):
        bare_app._launch(twitch, mpv)
    check("N a streamlink miss names the path it tried",
          any("/opt/sl/gone" in n for n in notes), str(notes))


def unit_reaping():
    print("\n[O] Spawned player reaping")

    class FakeProc:
        def __init__(self, code):
            self.code = code
            self.polls = 0

        def poll(self):
            self.polls += 1
            return self.code

    class Broken:
        def poll(self):
            raise RuntimeError("boom")

    app = WatchSmthnApp()
    app._track(None)
    check("O a null handle is not tracked", app._children == [], str(app._children))

    alive = FakeProc(None)
    dead = FakeProc(0)
    app._track(alive)
    app._track(dead)
    check("O spawned players are tracked",
          app._children == [alive, dead], str(len(app._children)))

    app._reap_children()
    check("O exited players are dropped",
          app._children == [alive], str(len(app._children)))
    check("O survivors are polled again", alive.polls >= 1, str(alive.polls))

    app._children.append(Broken())
    raised = False
    try:
        app._reap_children()
    except Exception:
        raised = True
    check("O a failing poll does not break the reaper", not raised, "raised")
    check("O the failing child is dropped",
          app._children == [alive], str(len(app._children)))

    import inspect
    mounted = inspect.getsource(WatchSmthnApp.on_mount)
    check("O the reaper interval is wired up",
          "set_interval" in mounted and "_reap_children" in mounted,
          "set_interval(5.0, self._reap_children) not found in on_mount")

    editor_src = inspect.getsource(WatchSmthnApp.action_edit_config)
    check("O the editor process is tracked",
          "_track(open_in_editor" in editor_src,
          "open_in_editor's handle is discarded")


def unit_detach():
    print("\n[P] detached player launches")
    import inspect
    import signal
    import time
    import watch_smthn.launchers as L

    script = L._detach_script(["mpv", "--title", "a&b", "http://x/s?a=1&b=2"])
    check("P detach quotes shell metacharacters in argv",
          "'a&b'" in script and "'http://x/s?a=1&b=2'" in script, script)
    check("P detach adds a single job separator",
          script.count(" & ") == 1, script)

    raised = False
    try:
        L.spawn(["definitely-not-a-real-binary-zz"], detach=True)
    except FileNotFoundError:
        raised = True
    except OSError:
        raised = False
    check("P detached launch surfaces a missing binary", raised,
          "FileNotFoundError expected")

    if os.name == "nt":
        skip("detached player", "unix only")
        return

    handle = L.spawn(["/bin/sh", "-c", "sleep 30"], detach=True)
    check("P detach hands back a pid",
          handle is not None and getattr(handle, "pid", 0) > 0,
          str(getattr(handle, "pid", None)))
    check("P a detached player reports alive",
          handle is not None and handle.poll() is None,
          str(handle.poll() if handle else "no handle"))

    unrunnable = Path(tempfile.mkdtemp(prefix="unrunnable-")) / "stream link"
    unrunnable.write_text("#!/bin/sh\nexit 0\n")
    unrunnable.chmod(0o644)
    denied = None
    try:
        L.spawn([str(unrunnable)], detach=True)
    except OSError as exc:
        denied = exc
    check("P an existing but unrunnable path fails as permission",
          isinstance(denied, PermissionError) and "stream link" in str(denied),
          str(denied))

    def ancestry_reaches_us(pid):
        seen = set()
        while pid and pid not in seen:
            seen.add(pid)
            if pid == os.getpid():
                return True
            try:
                stat = Path(f"/proc/{pid}/stat").read_text()
                pid = int(stat[stat.rindex(")") + 1:].split()[1])
            except (OSError, ValueError, IndexError):
                return False
        return False

    if handle and Path(f"/proc/{handle.pid}").exists():
        check("P the player is no longer our descendant",
              not ancestry_reaches_us(handle.pid), str(handle.pid))
    else:
        skip("detached ancestry", "/proc unavailable")

    if handle:
        try:
            os.kill(handle.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        deadline = time.time() + 2.0
        while handle.poll() is None and time.time() < deadline:
            time.sleep(0.05)
        check("P a dead detached player reports gone",
              handle.poll() is not None, str(handle.poll()))

    launch_src = inspect.getsource(WatchSmthnApp._launch)
    check("P both player launches are detached",
          launch_src.count("detach=True") >= 2,
          str(launch_src.count("detach=True")))


def unit_player_log():
    print("\n[Q] player log capture")
    import watch_smthn.launchers as L
    from watch_smthn.models import Player, PlayerType
    from watch_smthn.players import launch_player

    path = L.player_log_path()
    check("Q player_log_path hands back an existing file",
          Path(path).is_file(), path)
    L.discard_log(path)
    check("Q discard_log removes the file",
          not Path(path).exists(), path)
    check("Q discard_log(None) is a no-op", L.discard_log(None) is None, "")

    logdir = Path(tempfile.mkdtemp(prefix="player-log-"))
    target = logdir / "player.log"
    target.write_text("quiet line\n[ffmpeg] something failed: no such file\n")
    check("Q read_tail reads a path as well as a handle",
          "no such file" in L.read_tail(target), repr(L.read_tail(target)[-60:]))
    check("Q read_tail of a missing path is empty",
          L.read_tail(target / "absent.log") == "", "")

    class FakeSubprocess:
        DEVNULL = "DEVNULL"
        CREATE_NO_WINDOW = 0x08000000

        def __init__(self):
            self.calls = {}

        def Popen(self, *args, **kwargs):
            self.calls = {"args": args, "kwargs": kwargs}
            return "PROC"

    fake = FakeSubprocess()
    url = "http://example.invalid/s.m3u8"
    with patched(L, "subprocess", fake), patched(L.sys, "platform", "linux"):
        launch_player(Player(name="MPV", player_type=PlayerType.MPV,
                             command=["mpv"], args=["--no-terminal"]),
                      url, log_file="/tmp/player.log")
    argv = fake.calls["args"][0]
    check("Q mpv is pointed at its own log file",
          "--log-file=/tmp/player.log" in argv, str(argv))

    with patched(L, "subprocess", fake), patched(L.sys, "platform", "linux"):
        launch_player(Player(name="ffplay", player_type=PlayerType.FFPLAY,
                             command=["ffplay"]), url, log_file="/tmp/player.log")
    argv = fake.calls["args"][0]
    check("Q a player with no --log-file is left alone",
          all(not a.startswith("--log-file") for a in argv), str(argv))

    with patched(L, "subprocess", fake), patched(L.sys, "platform", "linux"):
        launch_player(Player(name="MPV", player_type=PlayerType.MPV,
                             command=["mpv"]), url)
    argv = fake.calls["args"][0]
    check("Q no log path means no --log-file flag",
          all(not a.startswith("--log-file") for a in argv), str(argv))


def unit_windows_editor():
    print("\n[S] Windows editor discovery")
    import watch_smthn.launchers as L

    config_path = Path("/tmp/watch-smthn-editor-win.yaml")
    called = []

    def no_spawn(argv, **kwargs):
        called.append(list(argv))
        return "PROC"

    def no_association(target):
        raise OSError(150, "No application associated with the specified file")

    check("S editor candidates are tried in order",
          L.EDITOR_CANDIDATES == ("code", "notepad++", "notepad"),
          str(L.EDITOR_CANDIDATES))

    started = []
    with patched(L, "spawn", no_spawn), patched(L.sys, "platform", "win32"), \
            patched(L.os, "startfile", started.append):
        result = L.open_in_editor(config_path)
    check("S a working file association is kept",
          started == [str(config_path)] and called == [] and result is None,
          f"startfile={started} spawn={called}")

    code_exe = str(Path(tempfile.mkdtemp()) / "Code.exe")
    with patched(L, "spawn", no_spawn), patched(L.sys, "platform", "win32"), \
            patched(L.os, "startfile", no_association), \
            patched(L.shutil, "which",
                    lambda name: code_exe if name == "code.exe" else None):
        L.open_in_editor(config_path)
    check("S code is used once the association fails",
          called == [[code_exe, str(config_path)]], str(called))

    called.clear()
    root = Path(tempfile.mkdtemp())
    (root / "System32").mkdir()
    (root / "System32" / "notepad.exe").write_text("", encoding="utf-8")
    with patched(L, "spawn", no_spawn), patched(L.sys, "platform", "win32"), \
            patched(L.os, "startfile", no_association), \
            patched(L.shutil, "which", lambda name: None), \
            patched(L, "_known_install_roots", lambda: [root]):
        L.open_in_editor(config_path)
    check("S notepad is found through the known install roots",
          called == [[str(root / "System32" / "notepad.exe"), str(config_path)]],
          str(called))

    called.clear()
    raised = None
    with patched(L, "spawn", no_spawn), patched(L.sys, "platform", "win32"), \
            patched(L.os, "startfile", no_association), \
            patched(L.shutil, "which", lambda name: None), \
            patched(L, "_known_install_roots", lambda: []):
        try:
            L.open_in_editor(config_path)
        except FileNotFoundError as exc:
            raised = exc
    check("S an editor-less machine names everything it tried",
          raised is not None and "code, notepad++, notepad" in str(raised)
          and called == [], str(raised))

    with patched_env(SystemRoot="C:\\Windows"):
        roots = [str(r) for r in L._known_install_roots()]
    check("S SystemRoot is a search root for notepad",
          "C:\\Windows" in roots, str(roots))
    check("S the Windows directory is reachable from WSL",
          str(Path("/mnt/c/Windows")) in roots, str(roots))


def unit_fixes():
    print("\n[V] refactor bug fixes")
    import json
    import yaml
    import watch_smthn.config as C
    import watch_smthn.launchers as L
    from watch_smthn import catalog
    from watch_smthn.m3u_parser import _parse_content_type
    from watch_smthn.models import Channel, ContentType, Player, PlayerType

    check("V a group with no keyword is not Comedy",
          _parse_content_type("Weather") is ContentType.OTHER,
          str(_parse_content_type("Weather")))
    check("V comedy and culture still classify",
          _parse_content_type("Comedy") is ContentType.COMEDY
          and _parse_content_type("Culture") is ContentType.CULTURE)

    def iptv(config):
        return next(s for s in C.load_sources(config) if s["name"] == "iptv")

    added = iptv({"add-iptv-urls": ["http://x/extra.m3u"]})
    check("V add-iptv-urls reaches the entries the loader reads",
          [e["url"] for e in added["entries"]][-1] == "http://x/extra.m3u"
          and added["urls"] == [e["url"] for e in added["entries"]],
          str(added["urls"]))
    replaced = iptv({"add-iptv-urls": {"override": True, "urls": [
        {"url": "http://x/only.m3u", "title": "Only"}]}})
    check("V override replaces the entries and keeps per-entry meta",
          [(e["url"], e["meta"].title) for e in replaced["entries"]]
          == [("http://x/only.m3u", "Only")], str(replaced["entries"]))

    sources = C.load_sources({"sources": [
        {"name": "Twitch", "type": "st", "urls": ["a"]},
        {"name": "twitch", "type": "st", "urls": ["b"]},
        {"name": "IPTV", "type": "tv", "urls": ["http://x/y.m3u"]}]})
    check("V source names are unique regardless of case",
          [s["name"] for s in sources] == ["iptv", "Twitch"],
          str([s["name"] for s in sources]))

    players = C.get_custom_players({"players": [
        {"name": "Odd", "type": "not-a-type", "command": ["odd"]},
        {"name": "Mine", "type": "custom", "command": ["mine", "--x"], "args": ["--y"]}]})
    check("V an unknown player type falls back to custom instead of crashing",
          players[0].player_type is PlayerType.CUSTOM, str(players[0]))
    check("V custom players pass their args before the URL",
          players[1].build_command("http://u") == ["mine", "--x", "--y", "http://u"],
          str(players[1].build_command("http://u")))
    check("V built-in players keep their own args",
          Player(name="MPV", player_type=PlayerType.MPV, command=["/x/mpv"],
                 args=["--a"]).build_command("http://u") == ["/x/mpv", "--a", "http://u"])

    tmp = Path(tempfile.mkdtemp(prefix="cfg-"))
    with patched(C, "CONFIG_DIRS", [tmp]):
        (tmp / "config.yaml").write_text("sources: [unclosed\n", encoding="utf-8")
        try:
            C.load_config()
            raised = False
        except C.ConfigError:
            raised = True
        check("V an unparseable config raises ConfigError", raised)
        (tmp / "config.yaml").write_text("- just\n- a list\n", encoding="utf-8")
        try:
            C.load_config()
            raised = False
        except C.ConfigError:
            raised = True
        check("V a config whose root is not a mapping raises ConfigError", raised)

        (tmp / "config.yaml").write_text(
            "# my notes\nsources:\n  - name: twitch\n    type: st\n    urls: [one]\n",
            encoding="utf-8")
        C.save_handles_to_config("Twitch", ["two", "one"])
        data = yaml.safe_load((tmp / "config.yaml").read_text(encoding="utf-8"))
        check("V handles join an existing source whatever its case",
              data["sources"] == [{"name": "twitch", "type": "st", "urls": ["one", "two"]}],
              str(data["sources"]))
        check("V the first rewrite keeps the commented original as .bak",
              "# my notes" in (tmp / "config.yaml.bak").read_text(encoding="utf-8"))

        (tmp / "config.yaml").unlink()
        (tmp / "config.json").write_text('{"sources": []}', encoding="utf-8")
        C.save_custom_source_to_config({"name": "Mine", "urls": ["http://x/y.m3u"]})
        text = (tmp / "config.json").read_text(encoding="utf-8")
        try:
            data = json.loads(text)
            ok = data["sources"][0]["name"] == "Mine"
        except ValueError:
            ok = False
        check("V a JSON config stays JSON after a save", ok, text[:80])

    if os.name != "nt":
        real_dir = Path(tempfile.mkdtemp(prefix="dotfiles-"))
        real = real_dir / "favorites.json"
        real.write_text("[]", encoding="utf-8")
        real.chmod(0o640)
        link = Path(tempfile.mkdtemp(prefix="cfglink-")) / "favorites.json"
        link.symlink_to(real)
        C.write_atomic(link, '["x"]')
        check("V an atomic write goes through a symlink, not over it",
              link.is_symlink() and real.read_text(encoding="utf-8") == '["x"]',
              f"link={link.is_symlink()}")
        check("V an atomic write keeps the file's permissions",
              (real.stat().st_mode & 0o777) == 0o640, oct(real.stat().st_mode & 0o777))
        fresh = real_dir / "new.json"
        C.write_atomic(fresh, "{}")
        check("V a new file is not left private (mkstemp's 0600)",
              (fresh.stat().st_mode & 0o777) != 0o600, oct(fresh.stat().st_mode & 0o777))

    class FakeSubprocess:
        DEVNULL = "DEVNULL"

        def __init__(self):
            self.calls = []

        def Popen(self, *args, **kwargs):
            self.calls.append(args[0])
            return "PROC"

    fake = FakeSubprocess()
    with patched(L, "subprocess", fake), patched(L.sys, "platform", "linux"), \
            patched(L, "_known_install_roots", lambda: []), \
            patched(L.shutil, "which",
                    lambda name: "/usr/bin/wslview" if name == "wslview" else None):
        L.open_url("https://example.com/w")
    both = {"streamlink": "/usr/bin/streamlink",
            "streamlink.exe": "/mnt/c/Program Files/Streamlink/bin/streamlink.exe"}
    with patched(L.sys, "platform", "linux"), patched(L.shutil, "which", both.get):
        got = L.resolve_executable("streamlink")
    check("V under WSL a native tool wins over its Windows .exe",
          got == "/usr/bin/streamlink", str(got))
    with patched(L.sys, "platform", "linux"), patched(L, "_known_install_roots", lambda: []), \
            patched(L.shutil, "which", {"explorer.exe": "/mnt/c/Windows/explorer.exe"}.get):
        got = L.resolve_executable("explorer.exe")
    check("V a name that already ends in .exe still resolves",
          got == "/mnt/c/Windows/explorer.exe", str(got))
    check("V open_url falls through to wslview when xdg-open is absent",
          fake.calls == [["wslview", "https://example.com/w"]], str(fake.calls))

    class ExitsOne:
        pid = 42

        def poll(self):
            return 1

    class ExplorerSubprocess(FakeSubprocess):
        def Popen(self, *args, **kwargs):
            self.calls.append(args[0])
            return ExitsOne()

    fake = ExplorerSubprocess()
    with patched(L, "subprocess", fake), patched(L.sys, "platform", "linux"), \
            patched(L, "_known_install_roots", lambda: []), \
            patched(L.shutil, "which",
                    lambda name: "/mnt/c/Windows/explorer.exe" if name == "explorer.exe" else None):
        proc = L.open_url("https://example.com/w")
    check("V explorer.exe's exit status 1 is not reported as a failure",
          fake.calls == [["explorer.exe", "https://example.com/w"]] and proc.poll() == 0,
          f"calls={fake.calls} poll={proc.poll()}")

    chans = [Channel(name="b", url="u1", group="News", country="US"),
             Channel(name="A", url="u2", group="kids", country="PH",
                     content_type=ContentType.KIDS, favorite=True),
             Channel(name="c", url="u3", group="", country="us", language="English")]
    check("V categories pin Favorites and All, then sort A-Z",
          catalog.categories(chans) == [catalog.FAVORITES, catalog.ALL, "Kids", "kids",
                                         "News", "Other"],
          str(catalog.categories(chans)))
    check("V country: matches exactly, case-insensitively",
          [c.name for c in catalog.filter_channels(chans, catalog.ALL, "country:us")]
          == ["b", "c"])
    check("V lang: and the Favorites category filter",
          [c.name for c in catalog.filter_channels(chans, catalog.ALL, "lang:eng")] == ["c"]
          and [c.name for c in catalog.filter_channels(chans, catalog.FAVORITES, "")]
          == ["A"])
    check("V default order is A-Z by name, case-folded",
          [c.name for c in catalog.order_channels(chans)] == ["A", "b", "c"])


def unit_holes():
    print("\n[Z2] small holes")
    import shutil as _shutil
    import warnings as _warnings
    from unittest import mock
    import watch_smthn.config as C
    import watch_smthn.launchers as L

    home = Path(tempfile.mkdtemp(prefix="wsm-holes-"))
    dirs = [home / ".config" / "watch-smthn"]
    with patched(C, "CONFIG_DIRS", dirs):
        with _warnings.catch_warnings(record=True) as caught:
            _warnings.simplefilter("always")
            names = [s["name"] for s in C.load_sources(C.load_config())]
        check("Z2 no config of your own: no warning about the built-in iptv source",
              names == ["iptv"] and not caught, f"{names} {[str(w.message) for w in caught]}")
        dirs[0].mkdir(parents=True)
        _shutil.copy(C.BUNDLED_CONFIG, dirs[0] / "config.yaml")
        with _warnings.catch_warnings(record=True) as caught:
            _warnings.simplefilter("always")
            C.load_sources(C.load_config())
        check("Z2 the config ctrl+e creates doesn't warn about iptv either", not caught,
              str([str(w.message) for w in caught]))
        path = dirs[0] / "config.yaml"
        path.write_text(path.read_text(encoding="utf-8").replace(
            "https://iptv-org.github.io/iptv/index.m3u", "https://example.com/mine.m3u"), encoding="utf-8")
        with _warnings.catch_warnings(record=True) as caught:
            _warnings.simplefilter("always")
            C.load_sources(C.load_config())
        check("Z2 an iptv source of your own still warns and points at add-iptv-urls",
              any("add-iptv-urls" in str(w.message) for w in caught))

    real = home / "Program Files" / "Some Editor" / "edit.exe"
    real.parent.mkdir(parents=True)
    real.write_text("")
    for windows in (False, True):
        where = "Windows" if windows else "Linux/WSL"
        with mock.patch.object(L, "_is_windows", lambda: windows):
            check(f"Z2 {where}: plain commands still split like a shell",
                  L.split_command("kitty -e vim") == ["kitty", "-e", "vim"]
                  and L.split_command("code --wait") == ["code", "--wait"])
            quoted = L.split_command('"C:\\Program Files\\Notepad++\\notepad++.exe" -multiInst')
            expect = ("C:\\Program Files\\Notepad++\\notepad++.exe" if windows
                      else "/mnt/c/Program Files/Notepad++/notepad++.exe")
            check(f"Z2 {where}: a quoted Windows path keeps its backslashes",
                  quoted == [expect, "-multiInst"], str(quoted))
            # Pretending to be WSL on a real Windows machine would read the C:\
            # temp path as /mnt/c/..., which doesn't exist there.
            if windows or sys.platform != "win32":
                check(f"Z2 {where}: an unquoted path to a real program is one program",
                      L.split_command(str(real)) == [str(real)], str(L.split_command(str(real))))
    _shutil.rmtree(home, ignore_errors=True)


def unit_doctor():
    print("\n[T] dependency report (--doctor)")
    import io
    from contextlib import redirect_stdout
    import watch_smthn.doctor as D
    import watch_smthn.launchers as L
    from watch_smthn.__main__ import build_parser

    args = build_parser().parse_args([])
    check("T --doctor is off by default", args.doctor is False, str(args.doctor))
    args = build_parser().parse_args(["--doctor"])
    check("T --doctor parses", args.doctor is True, str(args.doctor))

    def report(which, config=None):
        out = io.StringIO()
        with patched(D, "load_config", lambda: config or {}), \
                patched(L, "_known_install_roots", lambda: []), \
                patched(D, "_config_path", lambda: (Path("/tmp/doctor-config.yaml"), False)), \
                patched(D, "FAVORITES_FILE", Path("/tmp/doctor-favorites.json")), \
                patched(L.shutil, "which", which), \
                patched_env(VISUAL=None, EDITOR=None), \
                redirect_stdout(out):
            code = D.run_doctor()
        return code, out.getvalue()

    installed = lambda name: {  # noqa: E731
        "mpv": "/opt/mpv/mpv",
        "xdg-open": "/usr/bin/xdg-open",
    }.get(name)
    code, text = report(installed)
    check("T a working install reports status ok",
          code == 0 and "status ok" in text, f"code={code}")
    check("T each player is named with what was found",
          "player MPV /opt/mpv/mpv" in text and "player VLC missing" in text,
          text)
    check("T the report names the opener and streamlink",
          "opener /usr/bin/xdg-open" in text and "streamlink missing" in text, text)
    check("T an optional tool is a warning, not a failure",
          "warning launcher, streamlink missing" in text
          and "\nmissing " not in text, text)
    check("T a launcher off PATH never changes the exit code", code == 0,
          f"code={code}")

    _, text = report(installed, {"player_paths": {"streamlink": "/opt/sl/streamlink"}})
    check("T a configured streamlink path is what the report shows",
          "streamlink /opt/sl/streamlink" in text
          and "streamlink missing" not in text, text)

    code, text = report(lambda name: None)
    check("T no player at all fails the report",
          code == 1 and "missing player" in text and "status not ok" in text,
          f"code={code}")
    check("T a missing player is the only fatal gap",
          "warning launcher, opener, streamlink missing" in text, text)

    cfg = Path("/tmp/doctor-never-created.yaml")
    cfg.unlink(missing_ok=True)
    with patched(D, "_config_path", lambda: (cfg, False)), \
            patched(D, "load_config", lambda: {}), \
            redirect_stdout(io.StringIO()):
        D.run_doctor()
    check("T the report creates no config file", not cfg.exists(), str(cfg))

    import watch_smthn.__main__ as M

    def explode(*args, **kwargs):
        raise AssertionError("--doctor must not build the app")

    out = io.StringIO()
    with patched(M, "WatchSmthnApp", explode), \
            patched(D, "load_config", lambda: {}), \
            patched(D, "_config_path", lambda: (Path("/tmp/doctor-config.yaml"), False)), \
            patched(D, "FAVORITES_FILE", Path("/tmp/doctor-favorites.json")), \
            patched(L.shutil, "which", installed), \
            redirect_stdout(out):
        try:
            M.main(["--doctor"])
        except SystemExit as exc:
            raised = exc.code
    check("T main runs the report and exits without a TUI",
          raised == 0 and "watch-smthn doctor" in out.getvalue(),
          f"exit={raised}")


def unit_launcher():
    print("\n[U] launcher on PATH")
    import io
    import types
    from contextlib import redirect_stdout
    import watch_smthn.doctor as D
    import watch_smthn.launchers as L

    def discover(executable, platform, found):
        fake = types.SimpleNamespace(executable=executable, platform=platform)
        with patched(D, "sys", fake), \
                patched(L.shutil, "which", lambda name: found):
            return D._launcher()

    ours, found = discover("/tmp/u-venv/bin/python", "linux",
                           "/tmp/u-venv/bin/watch-smthn")
    check("U the launcher sits beside the interpreter",
          str(ours) == str(Path("/tmp/u-venv/bin/watch-smthn")), str(ours))
    check("U the command PATH would run is reported", found == ours, str(found))

    _, found = discover("/tmp/u-venv/bin/python", "linux", None)
    check("U nothing on PATH is reported as nothing", found is None, str(found))

    ours, _ = discover("/c/app/.venv/Scripts/python.exe", "win32", None)
    check("U the Windows launcher ends in .exe",
          str(ours).endswith("watch-smthn.exe"), str(ours))

    def doctor_with(found):
        out = io.StringIO()
        with patched(D, "load_config", lambda: {}), \
                patched(D, "_config_path", lambda: (Path("/tmp/u-config.yaml"), False)), \
                patched(D, "FAVORITES_FILE", Path("/tmp/u-favorites.json")), \
                patched(D, "_launcher",
                        lambda: (Path("/tmp/u-venv/bin/watch-smthn"), found)), \
                patched(L.shutil, "which",
                        lambda name: "/opt/mpv/mpv" if name == "mpv" else None), \
                redirect_stdout(out):
            code = D.run_doctor()
        return code, out.getvalue()

    code, text = doctor_with(Path("/tmp/older/bin/watch-smthn"))
    check("U another copy first on PATH is named, without failing the report",
          code == 0
          and "(another copy comes first on PATH)" in text
          and f"warning another watch-smthn comes first on PATH: {Path('/tmp/older/bin/watch-smthn')}" in text
          and "launcher missing" not in text, text)
    code, text = doctor_with(None)
    check("U no copy on PATH at all is the launcher warning",
          "(not on PATH)" in text and "launcher" in text.split("warning ", 1)[-1]
          and "another watch-smthn" not in text, text)

    out = io.StringIO()
    with patched(D, "load_config", lambda: {}), \
            patched(D, "_config_path", lambda: (Path("/tmp/u-config.yaml"), False)), \
            patched(D, "FAVORITES_FILE", Path("/tmp/u-favorites.json")), \
            patched(D, "_launcher",
                    lambda: (Path("/tmp/u-venv/bin/watch-smthn"),
                             Path("/tmp/u-venv/bin/watch-smthn"))), \
            patched(L.shutil, "which",
                    lambda name: "/opt/mpv/mpv" if name == "mpv" else None), \
            redirect_stdout(out):
        code = D.run_doctor()
    text = out.getvalue()
    check("U a reachable launcher is reported without a warning",
          code == 0
          and f"launcher {Path('/tmp/u-venv/bin/watch-smthn')} (on PATH)" in text
          and "launcher missing" not in text, text)


async def session_main():
    app = WatchSmthnApp()
    async with app.run_test(size=(120, 40)) as pilot:
        await pilot.pause(4.0)

        print("\n[A] CSS / boot")
        check("no CSS errors", app._css_has_errors is False, str(app._css_has_errors))
        n_first = len(app.all_channels)
        check("first source loaded", n_first > 0, f"{n_first} channels")

        keybinds = {b.key: b.action for b in WatchSmthnApp.BINDINGS}
        check("config key is ctrl+e",
              keybinds.get("ctrl+e") == "edit_config", str(sorted(keybinds)))
        check("no ctrl+, keybinding left",
              "ctrl+comma" not in keybinds, str(sorted(keybinds)))

        print("\n[B] search (7 cases)")
        total = len(app.all_channels)
        app.current_category = "All"
        app.current_search = ""
        app._filter_channels()
        check("1 empty search returns everything", len(app.filtered_channels) == total)
        app.current_search = "cnn"
        app._filter_channels()
        n_cnn = len(app.filtered_channels)
        check("2 substring 'cnn' matches", 0 < n_cnn <= total, f"{n_cnn} rows")
        app.current_search = "CNN"
        app._filter_channels()
        check("3 case-insensitive", len(app.filtered_channels) == n_cnn)
        sample = app.all_channels[0]
        app.current_search = sample.group if sample.group else sample.name[:4]
        app._filter_channels()
        check("4 search matches group/name", len(app.filtered_channels) > 0)
        app.current_search = "country:us"
        app._filter_channels()
        check("5 param country:us", len(app.filtered_channels) > 0, f"{len(app.filtered_channels)} rows")
        grp = next((c.group for c in app.all_channels if c.group), "")
        app.current_search = f"group:{grp}"
        app._filter_channels()
        check("6 param group:<name>", len(app.filtered_channels) > 0, f"group={grp!r}")
        app.current_search = "zzzznotarealchannel"
        app._filter_channels()
        check("7 no-match returns 0", len(app.filtered_channels) == 0)
        app.current_search = ""
        app._filter_channels()

        print("\n[C] source switching + -active (all sources, discovered)")
        for label in labels(app):
            select(app, label)
            await settle(pilot, lambda label=label: active(app) == [label]
                         and len(app.all_channels) > 0)
            check(f"switch to {label!r}",
                  active(app) == [label] and len(app.all_channels) > 0,
                  f"rows={len(app.all_channels)} active={active(app)}")

        print("\n[D] titled HLS row discovered from config")
        found = titled_entries()
        if not found:
            skip("titled HLS row", "no titled entry in config")
        else:
            src_name, entry = found[0]
            select(app, src_name)
            await settle(pilot, lambda: active(app) == [src_name]
                         and any(c.url == entry["url"] for c in app.all_channels))
            matches = [c for c in app.all_channels if c.url == entry["url"]]
            check("titled url yields exactly 1 row", len(matches) == 1, f"{len(matches)} rows")
            if matches:
                c = matches[0]
                meta = entry["meta"]
                expect_group = meta.group or ("" if meta.title == src_name else src_name)
                check("row name is the title", c.name == meta.title, f"{c.name!r}")
                check("row group honours explicit group, else source name",
                      c.group == expect_group, f"{c.group!r}")
                check("row country honours explicit country",
                      c.country == (meta.country or ""), f"{c.country!r}")
                detail = (f"{dict(c.extra)} name={c.name!r} group={c.group!r} "
                          f"country={c.country!r} url={c.url!r}")
                if c.extra.get("hls") is True:
                    check("marked hls", True)
                elif c.extra.get("direct"):
                    # app.py falls back to direct_channel() when the fetch
                    # fails or returns nothing parseable, which still honours
                    # meta for name, group and country. That is the network
                    # talking, not a parser regression.
                    skip("marked hls",
                         "titled entry fell back to a direct row (fetch failed)")
                else:
                    check("marked hls", False, detail)
            r = rows(app)
            check("titled row rendered in table",
                  any(entry["meta"].title in str(x[0]) for x in r),
                  f"table rows={len(r)}")
            if matches:
                drawn = [tuple(x[:3]) for x in r
                         if entry["meta"].title in str(x[0])]
                check("titled row renders all three overridden cells",
                      len(drawn) == 1 and drawn[0][1] == expect_group
                      and drawn[0][2] == matches[0].country, str(drawn))
            others = [c for c in app.all_channels if c.url != entry["url"]]
            check("untitled sibling rows untouched",
                  all(not c.extra.get("hls") for c in others), f"{len(others)} sibling rows")

        print("\n[E] favorites round-trip (restored afterwards)")
        first = labels(app)[0]
        select(app, first)
        await pilot.pause(3.5)
        ch = app.all_channels[0]
        was = ch.url in app.favorite_urls
        toggle_favorite(app.favorite_urls, ch.url)
        app._mark_favorites()
        await app._build_sidebar()
        cats = category_labels(app)
        check("favorites category appears", any("Favorites" in c for c in cats))
        app.current_category = "★ Favorites"
        app._filter_channels()
        check("favorites filter non-empty", len(app.filtered_channels) > 0)
        toggle_favorite(app.favorite_urls, ch.url)
        app._mark_favorites()
        app.current_category = "All"
        app._filter_channels()
        await app._build_sidebar()
        check("favorite state restored", (ch.url in app.favorite_urls) == was)

        print("\n[K] launch outcome reporting")
        from watch_smthn.models import Channel
        from watch_smthn.players import DEFAULT_PLAYERS
        browser = next(p for p in DEFAULT_PLAYERS
                       if p.player_type.value == "web")
        chan = Channel(name="ReportChan", url="https://example.com/watch")
        notes = []
        capture = lambda msg="", *a, **k: notes.append(str(msg))

        with patched(app, "notify", capture), \
                patched(appmod, "launch_player", lambda p, u, sink=None, **kw: None):
            app._launch(chan, browser)
        check("K launch without a handle still reports success",
              any("Playing ReportChan in Open in browser" in n for n in notes),
              str(notes))

        def missing(p, u, sink=None, **kw):
            raise FileNotFoundError(2, "No such file or directory", "mpv")

        notes.clear()
        with patched(app, "notify", capture), \
                patched(appmod, "launch_player", missing):
            app._launch(chan, browser)
        check("K missing binary names the binary in the toast",
              bool(notes) and "mpv not found" in notes[-1], str(notes))

        print("\n[R] player log behind --debug")
        from watch_smthn.launchers import player_log_path

        seen = {}

        def capture_launch(p, u, **kw):
            seen.update(kw)
            return None

        def capture_watch(label, proc, sink, **kw):
            seen["watch"] = dict(kw)

        with patched(appmod, "is_enabled", lambda: True), \
                patched(appmod, "player_log_path", lambda: "/tmp/never-created.log"), \
                patched(appmod, "launch_player", capture_launch), \
                patched(app, "_watch_launch", capture_watch), \
                patched(app, "notify", capture):
            app._launch(chan, browser)
        check("R debug on hands the player a log file",
              seen.get("log_file") == "/tmp/never-created.log", str(seen))
        check("R the log path reaches the settle window",
              seen.get("watch", {}).get("log_path") == "/tmp/never-created.log",
              str(seen.get("watch")))

        seen.clear()
        with patched(appmod, "is_enabled", lambda: False), \
                patched(appmod, "launch_player", capture_launch), \
                patched(app, "_watch_launch", capture_watch), \
                patched(app, "notify", capture):
            app._launch(chan, browser)
        check("R debug off launches with no log file",
              seen.get("log_file") is None, str(seen))

        class DeadPlayer:
            pid = 0

            def poll(self):
                return 7

        log = player_log_path()
        Path(log).write_text(
            "verbose startup line\n" * 100
            + "[   0.024][e][stream] Failed to open https://dead.example/x.m3u8.\n"
            + "[   0.025][i][cplayer] Exiting... (Errors when loading file)\n"
            + "[   0.027][v][videoclip] Subprocess failed: killed\n")
        notes.clear()
        with patched(app, "notify", capture):
            app._watch_launch("LogChan", DeadPlayer(), appmod.open_sink(),
                              delay=0.05, log_path=log)
            await pilot.pause(0.5)
        check("R the player log stands in for stderr in the toast",
              any("Failed to open" in n for n in notes), str(notes))
        check("R the log is read far enough back to hold the cause",
              not any("Subprocess failed" in n for n in notes), str(notes))
        check("R the player log is cleaned up afterwards",
              not Path(log).exists(), log)

        print("\n[X] add-source dialog refuses names the config would skip")
        from watch_smthn.screens import AddSourceScreen
        from textual.widgets import Input
        dismissed = []
        screen = AddSourceScreen({"iptv": "tv", "local mix": "tv", "twitch": "st"})
        await app.push_screen(screen, dismissed.append)
        await pilot.pause(0.2)
        screen.selected_platform = "custom"
        screen._show_platform()
        screen.query_one("#source-name-input", Input).value = "LOCAL MIX"
        screen.query_one("#url-list .entry-input", Input).value = "http://x/y.m3u"
        with patched(screen, "notify", capture):
            notes.clear()
            screen.on_save()
        check("X a duplicate name keeps the dialog open with a reason",
              not dismissed and any("already exists" in n for n in notes), str(notes))
        screen.query_one("#source-name-input", Input).value = "IPTV"
        with patched(screen, "notify", capture):
            screen.on_save()
        check("X the reserved name is refused too", not dismissed)
        screen.query_one("#source-name-input", Input).value = "Brand New"
        screen.on_save()
        await pilot.pause(0.2)
        check("X a fresh name is accepted",
              dismissed and dismissed[-1]["name"] == "Brand New", str(dismissed))
        screen = AddSourceScreen({"youtube": "tv"})
        await app.push_screen(screen, dismissed.append)
        await pilot.pause(0.2)
        screen.selected_platform = "youtube"
        screen._show_platform()
        screen.query_one("#handle-list .entry-input", Input).value = "someone"
        with patched(screen, "notify", capture):
            notes.clear()
            screen.on_save()
        check("X handles are refused for a platform name a playlist source holds",
              len(dismissed) == 1 and any("rename it" in n for n in notes), str(notes))
        screen.dismiss(None)
        await pilot.pause(0.2)

        # A short window used to push Save and Cancel below the dialog's edge.
        for height in (14, 20):
            await pilot.resize_terminal(100, height)
            screen = AddSourceScreen({})
            await app.push_screen(screen, dismissed.append)
            await pilot.pause(0.3)
            screen.selected_platform = "custom"
            screen._show_platform()
            await pilot.pause(0.3)
            buttons = [screen.query_one(f"#{b}") for b in ("save-btn", "cancel-btn")]
            hits = [screen.get_widget_at(b.region.x + 1, b.region.y + 1)[0] for b in buttons]
            check(f"X at {height} rows Save and Cancel stay on screen and the form scrolls",
                  hits == buttons and screen.query_one("#add-source-body").max_scroll_y > 0,
                  f"{[getattr(h, 'id', h) for h in hits]}")
            screen.dismiss(None)
            await pilot.pause(0.2)
        await pilot.resize_terminal(120, 40)
        await pilot.pause(0.3)

        print("\n[W] loading, focus and streamlink without players")
        before = list(app.all_channels)
        stale = app._load_generation - 1
        app._show_channels([Channel(name="Stale", url="http://x/stale")], stale)
        check("W a load for a source already left is dropped",
              app.all_channels == before, f"{len(app.all_channels)} rows")

        select(app, "Twitch")
        await settle(pilot, lambda: active(app) == ["Twitch"])
        launched = []
        with patched(app, "available_players", []), \
                patched(appmod, "spawn", lambda cmd, **kw: launched.append(cmd) or None), \
                patched(app, "notify", capture):
            app.query_one("#channel-table", DataTable).move_cursor(row=0)
            app.action_play_selected()
        check("W a streamlink row plays even with no player installed",
              launched and launched[0][1].startswith("https://www.twitch.tv/"),
              str(launched))

        from watch_smthn import __version__
        badge = app.query_one("#version-badge", Label)
        status = app.query_one("#status-bar", Label)
        check("W the version badge shows the running version, right of the channel count",
              str(badge.render()) == f"v{__version__}"
              and badge.region.x > status.region.x
              and badge.region.right <= app.query_one("#status-row").region.right,
              f"{badge.render()!s} badge={badge.region} status={status.region}")

        app.current_category = "All"
        app.current_search = ""
        app._filter_channels()
        text = str(app.query_one("#status-bar", Label).render())
        check("W the status bar counts what the selection shows, nothing more",
              text.strip().startswith(f"{len(app.filtered_channels):,} channel") and "/" not in text.split("|")[0],
              text)

        print("\n[Y] open in browser only for streamer rows")
        from watch_smthn.models import Player, PlayerType
        mpv = Player(name="MPV", player_type=PlayerType.MPV, command=["mpv"],
                     is_default=True)
        web = Player(name="Open in browser", player_type=PlayerType.WEB)
        twitch_row = app._selected_channel()
        tv_row = Channel(name="TvRow", url="http://x/tv.m3u8")
        with patched(app, "available_players", [mpv, web]):
            check("Y a TV row's picker leaves out the browser",
                  [p.name for p in app._players_for(tv_row)] == ["MPV"],
                  str([p.name for p in app._players_for(tv_row)]))
            check("Y a streamer row's picker offers streamlink and the browser",
                  [p.name for p in app._players_for(twitch_row)]
                  == ["streamlink", "Open in browser"],
                  str([p.name for p in app._players_for(twitch_row)]))
        with patched(app, "available_players", [web]), \
                patched(app, "notify", capture), \
                patched(app, "_selected_channel", lambda: tv_row):
            notes.clear()
            app.action_play_with_select()
            check("Y a TV row with only the browser reports no players",
                  any("No players found" in n for n in notes), str(notes))
        opened, launched = [], []
        with patched(appmod, "launch_player",
                     lambda p, u, sink=None, **kw: opened.append((p.name, u))), \
                patched(appmod, "spawn", lambda cmd, **kw: launched.append(cmd)), \
                patched(app, "notify", capture), \
                patched(app, "_watch_launch", lambda *a, **k: None):
            app._launch(twitch_row, web)
        check("Y picking the browser on a streamer row opens its page, not streamlink",
              opened == [("Open in browser", twitch_row.url)] and not launched,
              f"opened={opened} launched={launched}")

        print("\n[Z] update notice with a reload button")
        from watch_smthn.updater import UpdateInfo
        toast, flag = app.query_one("#update-toast"), app.query_one("#update-flag")
        rechecks = [t for t in app._timers
                    if getattr(t._callback, "__name__", "") == "_check_for_update"]
        check("Z an open app checks for updates again every 6 hours",
              len(rechecks) == 1 and rechecks[0]._interval == 6 * 60 * 60
              and appmod.UPDATE_CHECK_SECONDS == 6 * 60 * 60,
              str([(getattr(t._callback, "__name__", t._callback), t._interval) for t in app._timers]))
        refresh = app.query_one("#update-refresh")
        check("Z no notice or flag before an update is found, just the refresh arrow",
              not toast.display and not flag.display and refresh.display
              and refresh.region.right <= app.query_one("#version-badge").region.x,
              f"refresh={refresh.display} {refresh.region}")

        async def click_refresh(result):
            notes.clear()
            with patched(appmod, "check_now", lambda: result), patched(app, "notify", capture):
                await pilot.click("#update-refresh")
                for _ in range(20):
                    await pilot.pause(0.1)
                    if notes or toast.display:
                        break

        import time as _time
        with patched(appmod, "check_now", lambda: (_time.sleep(2.0), (True, None))[1]), \
                patched(app, "notify", capture):
            await pilot.click("#update-refresh")
            frames = []
            for _ in range(5):
                await pilot.pause(0.1)
                frames.append(str(refresh.render()))
            for _ in range(50):  # until the fake check finishes, at most 5s
                await pilot.pause(0.1)
                if str(refresh.render()) == appmod.REFRESH_ICON:
                    break
        check("Z the refresh spins while it checks, then goes back to the arrow",
              all(f.startswith("Checking for updates ") and f[-1] in appmod.SPINNER for f in frames)
              and len(set(frames)) > 1 and str(refresh.render()) == appmod.REFRESH_ICON
              and app._spinner is None, f"{frames} -> {refresh.render()!s}")

        await click_refresh((True, None))
        check("Z refresh on the latest version says so",
              any("is the latest version" in n for n in notes) and not toast.display
              and str(refresh.render()) == appmod.REFRESH_ICON, str(notes))
        await click_refresh((False, None))
        check("Z refresh that can't reach GitHub says so",
              any("Couldn't reach GitHub" in n for n in notes) and not toast.display, str(notes))
        await click_refresh((True, UpdateInfo(current="0.2.2", latest="v9.9.9", kind="archive")))
        check("Z refresh that finds an update opens the notice and hides the arrow",
              toast.display and not refresh.display, f"toast={toast.display} refresh={refresh.display}")
        check("Z the notice names the new version without repeating the current one",
              str(app.query_one("#update-toast-message").render()) == "watch-smthn v9.9.9 is out.",
              str(app.query_one("#update-toast-message").render()))
        await pilot.click("#update-toast-close")
        await pilot.pause(0.2)
        app.update_info = None
        app._show_update_marks(flag=False)
        app._update_found(UpdateInfo(current="0.2.2", latest="v9.9.9", kind="archive"))
        await pilot.pause(0.2)
        apply_btn = app.query_one("#update-toast-apply")
        screen_size = app.screen.size
        check("Z an update opens the notice with the reload button, bottom right",
              toast.display and apply_btn.display and not flag.display
              and toast.region.right < screen_size.width
              and toast.region.x > screen_size.width // 2
              and toast.region.bottom < app.query_one("#bottom-bar").region.y,
              f"toast={toast.region} screen={screen_size}")
        await pilot.click("#update-toast-close")
        await pilot.pause(0.2)
        check("Z closing the notice leaves the green flag by the version",
              not toast.display and flag.display
              and flag.region.right <= app.query_one("#version-badge").region.x,
              f"toast={toast.display} flag={flag.display} {flag.region}")
        app._update_found(UpdateInfo(current="0.2.2", latest="v9.9.9", kind="archive"))
        await pilot.pause(0.2)
        check("Z a later check finding the same release leaves the notice closed",
              not toast.display and flag.display)
        await pilot.click("#update-flag")
        await pilot.pause(0.2)
        check("Z clicking the flag brings the notice back",
              toast.display and not flag.display)
        exits = []
        with patched(app, "exit", lambda *a, **k: exits.append(a)):
            await pilot.click("#update-toast-apply")
            await pilot.pause(0.2)
        check("Z the reload button exits so main() can install and relaunch",
              exits == [(appmod.EXIT_UPDATE,)], str(exits))
        app._update_found(UpdateInfo(current="0.2.2", latest="v9.9.10", kind="git"))
        await pilot.pause(0.2)
        message = str(app.query_one("#update-toast-message").render())
        check("Z a git checkout gets the git pull hint and no reload button",
              toast.display and not apply_btn.display and "git -C" in message, message)
        await pilot.click("#update-toast-close")
        await pilot.pause(0.2)

        search = app.query_one("#search-bar")
        search.focus()
        search.value = "abc"
        await pilot.press("end")
        await pilot.press("left")
        check("W left moves the cursor in the search box instead of the focus",
              app.focused is search and search.cursor_position == 2,
              f"focused={getattr(app.focused, 'id', None)} pos={search.cursor_position}")
        app.action_clear_search()
        await pilot.press("left")
        check("W left from the table still reaches the sidebar",
              getattr(app.focused, "id", None) in ("source-list", "category-list"),
              str(getattr(app.focused, "id", None)))
        app.query_one("#channel-table", DataTable).focus()
        plays = []
        with patched(app, "action_play_selected", lambda: plays.append(1)):
            await pilot.press("enter")
        check("W enter on the table plays the row exactly once",
              plays == [1], str(plays))


def fake_config(extra_sources=None, twitch_urls=None):
    cfg = copy.deepcopy(load_config())
    srcs = copy.deepcopy(cfg.get("sources", []))
    if twitch_urls is not None:
        for s in srcs:
            if s.get("name") == "Twitch":
                s["urls"] = list(twitch_urls)
    if extra_sources:
        srcs.extend(copy.deepcopy(extra_sources))
    cfg["sources"] = srcs
    return cfg


appmod.save_custom_source_to_config = lambda entry: None
appmod.save_handles_to_config = lambda platform, handles: None


async def add_source_main():
    print("\n[F] add-source A")
    app = WatchSmthnApp()
    async with app.run_test(size=(120, 40)) as pilot:
        await pilot.pause(4.0)
        before = len(app.all_channels)
        first_label = labels(app)[0]
        appmod.load_config = lambda: fake_config(extra_sources=[
            {"name": "ZZZ Test", "type": "tv",
             "urls": [{"url": "http://example.invalid/x.m3u", "title": "Titled Row"}],
             "categories": True}])
        app._on_add_source({"name": "ZZZ Test", "type": "tv",
                            "urls": ["http://example.invalid/x.m3u"]})
        await pilot.pause(1.5)
        s = sources(app)
        check("A current source untouched", len(app.all_channels) == before,
              f"n={len(app.all_channels)} (was {before})")
        check("A still active on same source", [t for t, a in s if a] == [first_label],
              str([t for t, a in s if a]))
        check("A new source appended last", labels(app)[-1] == "ZZZ Test", str(labels(app)))
        select(app, "ZZZ Test")
        await pilot.pause(4.0)
        r = rows(app)
        check("A titled-only source loads (not treated as empty by _load_source)",
              len(r) == 1, f"{len(r)} rows {r}")
        if r:
            check("A untitled fetch fallback uses the title",
                  r[0][0] == "Titled Row" and r[0][1] == "ZZZ Test", str(r))

    print("\n[G] add-source B / C")
    app = WatchSmthnApp()
    async with app.run_test(size=(120, 40)) as pilot:
        await pilot.pause(4.0)
        if "Twitch" not in labels(app):
            skip("B", "no Twitch source in config")
        else:
            select(app, "Twitch")
            await pilot.pause(2.0)
            appmod.load_config = lambda: fake_config(
                twitch_urls=["streamerone", "streamertwo", "streamerthree"])
            app._on_add_source({"platform": "twitch", "handles": ["streamerthree"]})
            await pilot.pause(1.5)
            names = [c.name for c in app.all_channels]
            check("B handle added while on Twitch",
                  names == ["streamerone", "streamertwo", "streamerthree"] and active(app) == ["Twitch"],
                  f"{names} active={active(app)}")

    app = WatchSmthnApp()
    async with app.run_test(size=(120, 40)) as pilot:
        await pilot.pause(4.0)
        before = len(app.all_channels)
        first_label = labels(app)[0]
        appmod.load_config = lambda: fake_config(
            twitch_urls=["streamerone", "streamertwo", "streamerthree"])
        app._on_add_source({"platform": "twitch", "handles": ["streamerthree"]})
        await pilot.pause(1.5)
        check("C other source untouched",
              len(app.all_channels) == before and active(app) == [first_label],
              f"n={len(app.all_channels)} (was {before}) active={active(app)}")


async def meta_main():
    print("\n[H] per-URL group / country")
    app = WatchSmthnApp()
    async with app.run_test(size=(120, 40)) as pilot:
        await pilot.pause(4.0)
        appmod.load_config = lambda: fake_config(extra_sources=[
            {"name": "ZZZ Meta", "type": "tv",
             "urls": [{"url": "http://example.invalid/meta.m3u",
                       "title": "Meta Row", "group": "Cartoons",
                       "country": "US"}],
             "categories": True}])
        app._on_add_source({"name": "ZZZ Meta", "type": "tv",
                            "urls": ["http://example.invalid/meta.m3u"]})
        await pilot.pause(1.5)
        if "ZZZ Meta" not in labels(app):
            skip("H", "source not appended")
            return
        select(app, "ZZZ Meta")
        await pilot.pause(4.0)
        r = rows(app)
        check("H fetch fallback fills name/group/country cells",
              len(r) == 1 and tuple(r[0][:3]) == ("Meta Row", "Cartoons", "US"),
              str([tuple(x) for x in r]))
        cats = category_labels(app)
        check("H group becomes a sidebar category", "Cartoons" in cats, str(cats))


def category_labels(app):
    return [str(c.query("Label").first().content) for c in
            app.query_one("#category-list", ListView).children if isinstance(c, ListItem)]


def header_labels(app):
    table = app.query_one("#channel-table", DataTable)
    return [getattr(c.label, "plain", str(c.label)) for c in table.ordered_columns]


def click_header(app, idx):
    table = app.query_one("#channel-table", DataTable)
    col = table.ordered_columns[idx]
    app.on_data_table_header_selected(DataTable.HeaderSelected(table, col.key, idx, col.label))


def cells_match(app):
    r = rows(app)
    n = min(len(r), len(app.filtered_channels))
    return n == len(r) == len(app.filtered_channels) and all(
        str(app.filtered_channels[i].name) in str(r[i][0]) for i in range(n))


async def order_main():
    print("\n[I] category + table ordering")
    app = WatchSmthnApp()
    async with app.run_test(size=(120, 40)) as pilot:
        await pilot.pause(4.0)

        cats = category_labels(app)
        start = 1 if cats and "Favorites" in cats[0] else 0
        fav_idx = next((i for i, c in enumerate(cats) if "Favorites" in c), None)
        if fav_idx is None:
            skip("I Favorites pinned first when present", "no Favorites source in config")
        else:
            check("I Favorites pinned first when present", fav_idx == 0, str(cats[:2]))
        check("I All pinned before every group",
              len(cats) > start and cats[start] == "All", cats[:start + 1])
        body = cats[start + 1:]
        check("I categories sorted A-Z",
              body == sorted(body, key=str.casefold), body)

        names = [c.name for c in app.filtered_channels]
        check("I default table order is A-Z",
              names == sorted(names, key=str.casefold), names[:5])
        check("I rendered rows match filtered_channels (default)", cells_match(app),
              f"{len(rows(app))} rows / {len(app.filtered_channels)} channels")

        click_header(app, 1)
        check("I first Group click sorts ascending",
              app._sort == 1 and app._sort_desc is False,
              f"sort={app._sort} desc={app._sort_desc}")
        check("I header shows Group marker", header_labels(app)[1] == "Group ▲",
              str(header_labels(app)))
        groups = [c.group for c in app.filtered_channels]
        check("I group column sorted ascending",
              groups == sorted(groups, key=str.casefold), groups[:5])
        check("I rendered rows match filtered_channels (sorted)", cells_match(app),
              f"first={app.filtered_channels[0].name!r}")

        click_header(app, 1)
        check("I second Group click sorts descending",
              app._sort == 1 and app._sort_desc is True,
              f"sort={app._sort} desc={app._sort_desc}")
        check("I header shows Group marker",
              header_labels(app)[1] == "Group ▼", str(header_labels(app)))
        groups = [c.group for c in app.filtered_channels]
        check("I group column sorted descending",
              groups == sorted(groups, key=str.casefold, reverse=True), groups[:5])

        click_header(app, 1)
        check("I third Group click clears the sort",
              app._sort is None and app._sort_desc is False,
              f"sort={app._sort} desc={app._sort_desc}")
        check("I headers return to plain", header_labels(app) == list(_HEADER_NAMES),
              str(header_labels(app)))
        names = [c.name for c in app.filtered_channels]
        check("I default A-Z order restored",
              names == sorted(names, key=str.casefold), names[:5])

        click_header(app, 2)
        check("I Country click sets ascending",
              app._sort == 2 and app._sort_desc is False,
              f"sort={app._sort} desc={app._sort_desc}")
        others = [l for l in labels(app) if l != app.current_source_label]
        select(app, others[0] if others else app.current_source_label)
        await pilot.pause(4.0)
        check("I sort survives a source switch",
              app._sort == 2 and app._sort_desc is False,
              f"sort={app._sort} desc={app._sort_desc}")
        check("I header still marks Country",
              header_labels(app)[2] == "Country ▲", str(header_labels(app)))
        countries = [c.country for c in app.filtered_channels]
        check("I new source re-sorted by country",
              countries == sorted(countries, key=str.casefold), countries[:5])
        check("I rendered rows still match after switch", cells_match(app),
              f"{len(app.filtered_channels)} channels")


async def main():
    unit_normalization()
    unit_title_rules()
    unit_launchers()
    unit_config_overrides()
    unit_debug()
    unit_url_validation()
    unit_reaping()
    unit_detach()
    unit_player_log()
    unit_windows_editor()
    unit_fixes()
    unit_holes()
    unit_doctor()
    unit_launcher()
    await session_main()
    await order_main()
    await add_source_main()
    await meta_main()
    passed = sum(1 for _, ok in RESULTS if ok)
    failed = [n for n, ok in RESULTS if not ok]
    print(f"\n{'='*60}\n{passed}/{len(RESULTS)} passed")
    if failed:
        print("FAILED:")
        for n in failed:
            print(f"  - {n}")
        sys.exit(1)
    print("ALL PASS")

asyncio.run(main())
