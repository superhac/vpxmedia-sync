# PyInstaller spec: one file to run on each OS.
#   Linux:   dist/vpxmedia-sync          (one executable)
#   Windows: dist/vpxmedia-sync.exe      (one executable, a window app)
#   macOS:   dist/vpxmedia-sync.app      (an app bundle; zipped for release)
# Build with ./build.sh (Linux, macOS) or .\build.ps1 (Windows).
import sys

MAC = sys.platform == "darwin"
WIN = sys.platform == "win32"

a = Analysis(
    ["vpxmedia_sync/__main__.py"],
    pathex=["."],
    hiddenimports=["vpxmedia_sync.gui"],
    datas=[],
    excludes=["unittest", "pydoc", "test", "lib2to3"],
)
pyz = PYZ(a.pure)

if MAC:
    # A onefile .app is deprecated in PyInstaller; macOS gets a normal bundle.
    exe = EXE(pyz, a.scripts, [], exclude_binaries=True, name="vpxmedia-sync",
              console=False, argv_emulation=False, upx=False)
    coll = COLLECT(exe, a.binaries, a.datas, name="vpxmedia-sync", upx=False)
    app = BUNDLE(coll, name="vpxmedia-sync.app", bundle_identifier="com.vpinplay.vpxmedia-sync",
                 info_plist={"CFBundleDisplayName": "vpxmedia sync", "NSHighResolutionCapable": True})
else:
    exe = EXE(pyz, a.scripts, a.binaries, a.datas, [], name="vpxmedia-sync",
              # Windows: no console window behind the app; a command typed in
              # a Command Prompt still prints there (__main__.attach_console).
              console=not WIN, upx=False)
