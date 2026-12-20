# vpxmedia-sync

Fills your Visual Pinball X tables' media (wheels, logos, toppers, game
info, audio…) from the [vpxmedia](https://media.vpinplay.com) library. It
runs on Linux, macOS and Windows as a single file, with a window or from
the command line.

![The vpxmedia-sync window after a download](docs/screenshot.png)

## How a sync works

1. **Send table list.** The client scans your tables and sends their
   names and media file names to vpxmedia. It sends no files and no full
   paths.
2. **Pick on the website.** The review page opens in your browser. Check
   the matches, pick the media for each table, and click **Send to
   cabinet**.
3. **Download media.** Back in the client, download what you picked. Each
   file is checked (size and SHA-1) before it goes in. A file it replaces
   is moved to a backup folder, never deleted, and **Undo last download**
   puts it back.

Only one table layout is supported: every table in a folder of its own,
with its media in `medias/` inside it, named `(Type) name.ext`. This is
how Visual Pinball X's own frontend and VPinFE keep media.

```
Tables/
  Bad Girls (Gottlieb 1988)/
    Bad Girls (Gottlieb 1988).vpx
    medias/
      (Wheel) Bad Girls (Gottlieb 1988).png
```

Only vpxmedia's media types take part: Wheel, Logo, GameInfo, GameHelp,
Audio, AudioLaunch, Topper, RealDMD, RealColorDMD, Loading, Other. Other
files in `medias/` are never sent or touched.

## Download

Take the file for your system from the latest release:

| System | File |
|---|---|
| Windows (64-bit) | `vpxmedia-sync-windows-x86_64.exe` |
| macOS, Apple silicon | `vpxmedia-sync-macos-arm64.zip` |
| macOS, Intel | `vpxmedia-sync-macos-x86_64.zip` |
| Linux x86-64 | `vpxmedia-sync-linux-x86_64` |
| Linux ARM64 (e.g. Raspberry Pi 5) | `vpxmedia-sync-linux-arm64` |

- **Windows:** run the `.exe`. The builds aren't signed yet, so SmartScreen
  may warn: click *More info* → *Run anyway*.
- **macOS:** unzip and move `vpxmedia-sync.app` to Applications. The first
  time, right-click it → *Open* (it isn't signed or notarised yet). If
  macOS says it's damaged, run
  `xattr -dr com.apple.quarantine /Applications/vpxmedia-sync.app`.
- **Linux:** `chmod +x vpxmedia-sync-linux-x86_64` and run it. The window
  needs a desktop; the command line works without one.

## First run

You need an account on https://media.vpinplay.com.

- **Log in** with your username and password. The client saves only the
  account's API key; the password is never stored.
- **Tables folders**: read from Visual Pinball X's settings
  (`[Frontend] TableFolders` in `VPinballX.ini`) when set there; otherwise
  the client asks once. You can change them at any time.
- **Profile**: a short name for this cabinet, such as `basement`, asked at
  the first send. One account can sync several cabinets, each under its own
  profile. Two cabinets must not share one: each would replace the other's
  table list. When you reinstall, pick the cabinet's existing profile to
  keep its history.

## Command line

With no command the window opens. The same steps as commands:

```
vpxmedia-sync send [--dry-run] [--tables FOLDER]... [--no-browser]
vpxmedia-sync download [--dry-run] [--yes] [SCAN]
vpxmedia-sync undo [SCAN]
vpxmedia-sync login | logout | list
vpxmedia-sync profile [NAME]
vpxmedia-sync tables [FOLDER...] | tables --vpx
vpxmedia-sync --version
```

- `send --dry-run` prints what would be sent and sends nothing.
- `download --dry-run` shows every change and makes none.
- `tables --vpx` forgets the saved folders and goes back to VPX's
  setting.

On macOS, the command is
`/Applications/vpxmedia-sync.app/Contents/MacOS/vpxmedia-sync`. On
Windows the `.exe` is a window app: run from a Command Prompt with a
command, it prints there, but the prompt doesn't wait for it to finish.
Use `start /wait vpxmedia-sync.exe download --yes` in scripts.

## Where things are kept

| | Linux | macOS | Windows |
|---|---|---|---|
| API key, settings (`key`, `state.json`) | `~/.config/vpxmedia-sync/` | `~/Library/Application Support/vpxmedia-sync/` | `%APPDATA%\vpxmedia-sync\` |
| SHA-1 cache | `~/.cache/vpxmedia-sync/` | `~/Library/Caches/vpxmedia-sync/` | `%LOCALAPPDATA%\vpxmedia-sync\cache\` |
| Download journals, log | `~/.local/state/vpxmedia-sync/` | `~/Library/Application Support/vpxmedia-sync/state/` | `%LOCALAPPDATA%\vpxmedia-sync\state\` |

`XDG_CONFIG_HOME`, `XDG_CACHE_HOME` and `XDG_STATE_HOME` are honoured on
Linux. The key file is mode 600 on Linux and macOS; on Windows it is in
your own `%APPDATA%`, which other users can't read.

Replaced files go to `<tables folder>/.vpxmedia-backup/<scan>/<table>/medias/`.
The backups of the last 3 downloads are kept. A download that is cut off
(closed window, lost network) is finished the next time you download.

## Safety

The client follows the rules of the sync API (API.md on the server,
section 7.2):
- It writes only inside a table's `medias/` folder and its own backup
  folder.
- It refuses any plan item whose names contain a path, start with a
  dot, or aren't valid file names on Windows.
- It downloads only from the vpxmedia media library, and never sends the
  API key there.

## Building

PyInstaller builds only for the system it runs on. The GitHub Actions
workflow (`.github/workflows/build.yml`) builds all five files. A tag
`v<version>` that matches `vpxmedia_sync/__init__.py` publishes them as a
release. A tag that doesn't match fails the build and publishes nothing.

To release: set `__version__` in `vpxmedia_sync/__init__.py`, commit and
push, then tag that commit and push the tag:

```
git tag v1.0.0
git push origin v1.0.0
```

Locally (Python 3.10 or newer, with Tk):

```
./build.sh          # Linux: dist/vpxmedia-sync; macOS: dist/vpxmedia-sync.app
.\build.ps1         # Windows: dist\vpxmedia-sync.exe
```

From source, without building: `python3 -m vpxmedia_sync` (needs only the
standard library; `certifi` is used when installed).

Tests (no network; a fake server on 127.0.0.1):

```
python3 -m unittest discover -s tests
```

## Layout

| File | Does |
|---|---|
| `vpxmedia_sync/paths.py` | Where this client and VPX keep their files, per OS |
| `vpxmedia_sync/common.py` | Errors, the UI hook (console or window), JSON files, state, key |
| `vpxmedia_sync/api.py` | The sync API, login, downloads (HTTPS with certifi) |
| `vpxmedia_sync/profile.py` | The sync profile |
| `vpxmedia_sync/tables.py` | Tables folders, finding tables, the scan |
| `vpxmedia_sync/sync.py` | Send, plan checks, download, report, undo |
| `vpxmedia_sync/cli.py` | Command line |
| `vpxmedia_sync/gui.py` | The window (tkinter) |
| `vpxmedia-sync.spec` | PyInstaller build |
