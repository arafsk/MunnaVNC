#!/usr/bin/env bash
set -euo pipefail
cd /src

ARCH="${ARCH:-$(uname -m)}"
echo "==> Building FreeVNC Server AppImage for architecture: $ARCH"

rm -rf build packaging/AppDir
mkdir -p dist

echo "==> PyInstaller onedir build"
python3 -m PyInstaller --noconfirm --clean --onedir --name freevnc-server \
  --add-data "app/ui/style.css:app/ui" \
  --add-data "resources/icon.png:resources" \
  --hidden-import gi \
  run.py > /tmp/pyinstaller.log 2>&1 || { tail -60 /tmp/pyinstaller.log; exit 1; }
du -sh dist/freevnc-server

echo "==> Completing transitive dependency closure for bundled GTK/GI libraries"
python3 - <<'PY'
import shutil, subprocess
from pathlib import Path

internal = Path("dist/freevnc-server/_internal")
skip_prefixes = (
    "linux-vdso", "ld-linux", "libc.so", "libm.so", "libpthread.so",
    "libdl.so", "librt.so", "libresolv.so", "libutil.so", "libanl.so",
)
copied = []
for _round in range(4):
    changed = False
    libs = list(internal.glob("*.so*"))
    for lib in libs:
        if not lib.is_file():
            continue
        out = subprocess.run(["ldd", str(lib)], capture_output=True, text=True).stdout
        for line in out.splitlines():
            line = line.strip()
            if "=>" not in line:
                continue
            name, rest = [x.strip() for x in line.split("=>", 1)]
            if any(name.startswith(p) for p in skip_prefixes):
                continue
            if (internal / name).exists():
                continue
            if rest.startswith("not found"):
                continue
            libpath = rest.split(" (")[0].strip()
            if not libpath or not Path(libpath).is_file():
                continue
            shutil.copy2(libpath, internal / name)
            copied.append(name)
            changed = True
    if not changed:
        break
print(f"added {len(copied)} transitive libraries: {', '.join(sorted(set(copied))[:20])}{'...' if len(set(copied)) > 20 else ''}")
PY

APPDIR="packaging/AppDir"
mkdir -p \
  "$APPDIR/usr/bin/freevnc-server" \
  "$APPDIR/usr/bin/.real" \
  "$APPDIR/usr/lib/freevnc" \
  "$APPDIR/usr/share/applications" \
  "$APPDIR/usr/share/icons/hicolor/256x256/apps"

cp -a dist/freevnc-server/. "$APPDIR/usr/bin/freevnc-server/"

# Copy engine binaries and their non-glibc shared libraries into the AppDir
python3 - <<'PY'
import os, shutil, subprocess, urllib.request, zipfile
from pathlib import Path

appdir = Path("packaging/AppDir")
real_dir = appdir / "usr/bin/.real"
lib_dir = appdir / "usr/lib/freevnc"
bin_dir = appdir / "usr/bin"
skip_prefixes = (
    "linux-vdso", "ld-linux", "libc.so", "libm.so", "libpthread.so",
    "libdl.so", "librt.so", "libresolv.so", "libutil.so",
)

def wrapper_script(name: str, target: str) -> str:
    # POSIX shell only; avoid external dirname and never inherit PyInstaller's
    # LD_LIBRARY_PATH (which can shadow host libraries with incompatible versions).
    extra = ""
    if name == "openssl":
        extra = 'export OPENSSL_CONF="$SELF_DIR/../share/freevnc/openssl.cnf"\n'
    return f"""#!/bin/sh
case "$0" in
  */*) SELF_DIR=$(CDPATH= cd -- "${{0%/*}}" && pwd -P) ;;
  *) SELF_DIR=$(pwd -P) ;;
esac
export LD_LIBRARY_PATH="$SELF_DIR/../lib/freevnc"
{extra}exec "$SELF_DIR/.real/{target}" "$@"
"""

copied_libs = set()
share_dir = appdir / "usr/share/freevnc"
share_dir.mkdir(parents=True, exist_ok=True)
if Path("/etc/ssl/openssl.cnf").is_file():
    shutil.copy2("/etc/ssl/openssl.cnf", share_dir / "openssl.cnf")

tool_sources = []
compiled_x0 = Path("/usr/local/bin/x0vncserver")
if compiled_x0.is_file():
    tool_sources.append(("x0vncserver", str(compiled_x0), "x0vncserver"))
else:
    x0_real = shutil.which("X0tigervnc") or (
        "/usr/bin/X0tigervnc" if Path("/usr/bin/X0tigervnc").is_file() else None
    )
    if not x0_real:
        raise SystemExit("ERROR: X0tigervnc binary not found (install tigervnc-scraping-server)")
    tool_sources.append(("x0vncserver", x0_real, "x0tigervnc"))
compiled_w0 = Path("/usr/local/bin/w0vncserver")
if compiled_w0.is_file():
    w0_real = str(compiled_w0)
else:
    w0_real = shutil.which("w0vncserver")
if not w0_real:
    raise SystemExit("ERROR: w0vncserver binary not found (build TigerVNC 1.16.2 w0vncserver)")
tool_sources.append(("w0vncserver", w0_real, "w0vncserver"))
for tool in ("vncpasswd", "openssl"):
    source = shutil.which(tool)
    if not source:
        raise SystemExit(f"ERROR: required build tool missing: {tool}")
    tool_sources.append((tool, source, tool))
secret_tool = shutil.which("secret-tool")
if secret_tool:
    tool_sources.append(("secret-tool", secret_tool, "secret-tool"))

for tool, source, target_name in tool_sources:
    real_target = real_dir / target_name
    shutil.copy2(Path(source).resolve(), real_target)
    os.chmod(real_target, 0o755)
    wrapper_path = bin_dir / tool
    wrapper_path.write_text(wrapper_script(tool, target_name))
    os.chmod(wrapper_path, 0o755)
    out = subprocess.run(["ldd", source], capture_output=True, text=True).stdout
    for line in out.splitlines():
        line = line.strip()
        if "=>" not in line:
            continue
        name, rest = line.split("=>", 1)
        name = name.strip()
        rest = rest.strip()
        if any(name.startswith(p) for p in skip_prefixes):
            continue
        if rest.startswith("not found"):
            print(f"WARNING: {tool} dependency not found: {name}")
            continue
        libpath = rest.split(" (")[0].strip()
        if not libpath or not Path(libpath).is_file():
            continue
        if name in copied_libs:
            continue
        copied_libs.add(name)
        shutil.copy2(libpath, lib_dir / name)
    print(f"bundled {tool} from {source} -> .real/{target_name}")

# rathole tunnel binary (Apache-2.0) with its non-glibc closure and license.
rathole_version = os.environ.get("RATHOLE_VERSION", "0.5.0")
_machine = os.uname().machine
rathole_asset = (
    "rathole-aarch64-unknown-linux-musl.zip"
    if _machine in ("aarch64", "arm64")
    else "rathole-x86_64-unknown-linux-gnu.zip"
)
rathole_zip = Path("/tmp/rathole.zip")
urllib.request.urlretrieve(
    f"https://github.com/rathole-org/rathole/releases/download/v{rathole_version}/{rathole_asset}",
    rathole_zip,
)
rathole_extract = Path("/tmp/rathole-extract")
rathole_extract.mkdir(exist_ok=True)
with zipfile.ZipFile(rathole_zip) as zf:
    zf.extractall(rathole_extract)
rathole_src = next((p for p in rathole_extract.rglob("rathole") if p.is_file()), None)
if rathole_src is None:
    raise SystemExit("ERROR: rathole binary not found in release zip")
rathole_real = real_dir / "rathole"
shutil.copy2(rathole_src.resolve(), rathole_real)
os.chmod(rathole_real, 0o755)
(bin_dir / "rathole").write_text(wrapper_script("rathole", "rathole"))
os.chmod(bin_dir / "rathole", 0o755)
out = subprocess.run(["ldd", str(rathole_real)], capture_output=True, text=True).stdout
for line in out.splitlines():
    line = line.strip()
    if "=>" not in line:
        continue
    name, rest = line.split("=>", 1)
    name = name.strip()
    rest = rest.strip()
    if any(name.startswith(p) for p in skip_prefixes):
        continue
    if rest.startswith("not found"):
        print(f"WARNING: rathole dependency not found: {name}")
        continue
    libpath = rest.split(" (")[0].strip()
    if not libpath or not Path(libpath).is_file():
        continue
    if name in copied_libs:
        continue
    copied_libs.add(name)
    shutil.copy2(libpath, lib_dir / name)
print(f"bundled rathole {rathole_version} from {rathole_asset} -> .real/rathole")
license_sources = {
    "RATHOLE-APACHE-2.0.txt": "packaging/licenses/RATHOLE-APACHE-2.0.txt",
    "TIGERVNC-LICENCE.txt": "packaging/licenses/TIGERVNC-LICENCE.txt",
    "TIGERVNC-SOURCE-OFFER.txt": "packaging/licenses/TIGERVNC-SOURCE-OFFER.txt",
    "THIRD_PARTY_NOTICE.txt": "packaging/licenses/THIRD_PARTY_NOTICE.txt",
}
licenses_out = share_dir / "licenses"
licenses_out.mkdir(parents=True, exist_ok=True)
for name, src in license_sources.items():
    path = Path(src)
    if not path.is_file():
        raise SystemExit(f"ERROR: {src} missing")
    shutil.copy2(path, licenses_out / name)
print(f"bundled {len(license_sources)} license/notice files")

print(f"copied {len(copied_libs)} shared libraries into {lib_dir}")
PY

cp packaging/AppRun "$APPDIR/AppRun"
chmod +x "$APPDIR/AppRun"
cp packaging/freevnc-server.desktop "$APPDIR/freevnc-server.desktop"
cp packaging/freevnc-server.desktop "$APPDIR/usr/share/applications/freevnc-server.desktop"
cp resources/icon.png "$APPDIR/freevnc-server.png"
cp resources/icon.png "$APPDIR/.DirIcon"
cp resources/icon.png "$APPDIR/usr/share/icons/hicolor/256x256/apps/freevnc-server.png"

# Desktop file sanity check
desktop-file-validate "$APPDIR/freevnc-server.desktop"

# Reproducible builds: fix the source epoch, rewrite PyInstaller's base_library.zip
# entry timestamps, and normalize every AppDir file/directory/symlink mtime before
# appimagetool. This makes rebuilds of the same source/tag byte-identical where
# the toolchain is otherwise deterministic.
if [ -z "${SOURCE_DATE_EPOCH:-}" ]; then
  TAG="$(git -C /src describe --tags --abbrev=0 2>/dev/null || true)"
  if [ -n "$TAG" ]; then
    SOURCE_DATE_EPOCH="$(git -C /src log -1 --format=%ct "$TAG" 2>/dev/null || true)"
  fi
fi
SOURCE_DATE_EPOCH="${SOURCE_DATE_EPOCH:-1700000000}"
export SOURCE_DATE_EPOCH
echo "==> Normalizing build metadata (SOURCE_DATE_EPOCH=$SOURCE_DATE_EPOCH)"
python3 - "$APPDIR/usr/bin/freevnc-server/_internal/base_library.zip" "$SOURCE_DATE_EPOCH" <<'PY'
import os, sys, zipfile, time

src, epoch = sys.argv[1], int(sys.argv[2])
dt = time.gmtime(epoch)[:6]
tmp = src + ".tmp"
with zipfile.ZipFile(src) as zin, zipfile.ZipFile(tmp, "w") as zout:
    zout.comment = zin.comment
    for info in sorted(zin.infolist(), key=lambda item: item.filename):
        data = zin.read(info.filename)
        zi = zipfile.ZipInfo(info.filename, date_time=dt)
        zi.compress_type = info.compress_type
        zi.external_attr = info.external_attr
        zi.internal_attr = info.internal_attr
        zi.create_system = info.create_system
        zi.comment = info.comment
        zout.writestr(zi, data, compress_type=info.compress_type)
os.replace(tmp, src)
print(f"normalized base_library.zip entry timestamps to {dt}")
PY
find "$APPDIR" -depth -exec touch -h -d "@$SOURCE_DATE_EPOCH" {} +

echo "==> Fetching appimagetool 1.9.1 (pinned + hash-checked)"
case "$ARCH" in
  aarch64|arm64) TOOL_URL="https://github.com/AppImage/appimagetool/releases/download/1.9.1/appimagetool-aarch64.AppImage"; TOOL_SHA="f0837e7448a0c1e4e650a93bb3e85802546e60654ef287576f46c71c126a9158"; APPIMAGE_ARCH="aarch64" ;;
  x86_64|amd64) TOOL_URL="https://github.com/AppImage/appimagetool/releases/download/1.9.1/appimagetool-x86_64.AppImage"; TOOL_SHA="ed4ce84f0d9caff66f50bcca6ff6f35aae54ce8135408b3fa33abfc3cb384eb0"; APPIMAGE_ARCH="x86_64" ;;
  *) echo "Unsupported architecture: $ARCH"; exit 1 ;;
esac
curl -sSL -o /tmp/appimagetool.AppImage "$TOOL_URL"
echo "$TOOL_SHA  /tmp/appimagetool.AppImage" | sha256sum -c -
chmod +x /tmp/appimagetool.AppImage

OUT="dist/FreeVNC-Server-${APPIMAGE_ARCH}.AppImage"
echo "==> Building $OUT"
ARCH="$APPIMAGE_ARCH" /tmp/appimagetool.AppImage --appimage-extract-and-run --no-appstream "$APPDIR" "$OUT"
chmod +x "$OUT"
ls -lh "$OUT"
sha256sum "$OUT" > "${OUT}.sha256"
cat "${OUT}.sha256"
