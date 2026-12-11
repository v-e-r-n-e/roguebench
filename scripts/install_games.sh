#!/usr/bin/env bash
set -euo pipefail

# User-space installer for all 5 RogueBench games on Ubuntu 24.04 x86_64 (no sudo required).
ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
RUNTIME_DIR="${ROGUEBENCH_RUNTIME_DIR:-$ROOT_DIR/runtime}"
SYSROOT="$RUNTIME_DIR/sysroot"
GAMES_DIR="$RUNTIME_DIR/games"
BIN_DIR="$RUNTIME_DIR/bin"
TMP_DIR="$RUNTIME_DIR/tmp"

mkdir -p "$SYSROOT" "$GAMES_DIR" "$BIN_DIR" "$TMP_DIR"

LIB_PATH="$SYSROOT/lib/x86_64-linux-gnu:$SYSROOT/usr/lib/x86_64-linux-gnu:$SYSROOT/usr/lib"

download_and_extract_deb() {
    local pkg="$1"
    echo "[deb] Downloading $pkg..."
    (
        cd "$TMP_DIR"
        rm -f "${pkg}"_*.deb
        apt-get download "$pkg"
        for f in "${pkg}"_*.deb; do
            dpkg-deb -x "$f" "$SYSROOT"
        done
    )
}

fetch_url_deb() {
    local url="$1"
    local name
    name="$(basename "$url")"
    echo "[deb] Fetching $name..."
    curl -fsSL "$url" -o "$TMP_DIR/$name"
    dpkg-deb -x "$TMP_DIR/$name" "$SYSROOT"
}

echo "=== 1. Setting up Python venv ==="
if [ ! -d "$ROOT_DIR/.venv" ]; then
    python3 -m venv "$ROOT_DIR/.venv"
fi
"$ROOT_DIR/.venv/bin/pip" install --upgrade pip -q
"$ROOT_DIR/.venv/bin/pip" install -e "$ROOT_DIR" -q

echo "=== 2. Installing ADOM 3.3.3 (free ASCII Linux x86_64) ==="
ADOM_DIR="$GAMES_DIR/adom"
mkdir -p "$ADOM_DIR"
if [ ! -x "$ADOM_DIR/adom" ]; then
    ADOM_TGZ="$TMP_DIR/adom_linux_debian_64_3.3.3.tar.gz"
    if [ ! -f "$ADOM_TGZ" ]; then
        curl -fsSL "https://slackware.uk/sbosrcarch/by-name/games/adom/adom_linux_debian_64_3.3.3.tar.gz" -o "$ADOM_TGZ"
    fi
    tar -xzf "$ADOM_TGZ" -C "$ADOM_DIR" --strip-components=1
    chmod +x "$ADOM_DIR/adom"
fi

# ADOM 3.3.3 links against libncurses.so.5 / libtinfo.so.5 which Ubuntu 24.04 dropped.
if LD_LIBRARY_PATH="$LIB_PATH" ldd "$ADOM_DIR/adom" 2>&1 | grep -q "not found"; then
    echo "[adom] Fetching libncurses5/libtinfo5 compatibility libs from Debian archive..."
    POOL_URL="https://deb.debian.org/debian/pool/main/n/ncurses/"
    INDEX_HTML="$(curl -fsSL "$POOL_URL")"
    for pat in 'libtinfo5_6\.[0-9][^" ]*_amd64\.deb' 'libncurses5_6\.[0-9][^" ]*_amd64\.deb'; do
        DEB_NAME="$(echo "$INDEX_HTML" | grep -oE "$pat" | sort -V | tail -n 1 || true)"
        if [ -n "$DEB_NAME" ]; then
            fetch_url_deb "${POOL_URL}${DEB_NAME}"
        fi
    done
fi

cat > "$BIN_DIR/adom" <<EOF
#!/usr/bin/env bash
export LD_LIBRARY_PATH="$LIB_PATH\${LD_LIBRARY_PATH:+:\$LD_LIBRARY_PATH}"
exec "$ADOM_DIR/adom" "\$@"
EOF
chmod +x "$BIN_DIR/adom"
echo "[adom] ldd check:"
LD_LIBRARY_PATH="$LIB_PATH" ldd "$ADOM_DIR/adom" | grep -E "not found|ncurses|tinfo" || true

echo "=== 2b. Building lightweight user-space sysroot asset relocator ==="
REMAP_SO="$SYSROOT/librogue_remap.so"
gcc -shared -fPIC -O2 "$ROOT_DIR/scripts/sysroot_remap.c" -o "$REMAP_SO" -ldl

echo "=== 3. Installing NetHack 3.6.7 ==="
if [ ! -x "$SYSROOT/usr/lib/games/nethack/nethack-console" ]; then
    download_and_extract_deb nethack-common
    download_and_extract_deb nethack-console
fi
cat > "$BIN_DIR/nethack" <<EOF
#!/usr/bin/env bash
export ROGUEBENCH_SYSROOT="$SYSROOT"
export LD_LIBRARY_PATH="$LIB_PATH\${LD_LIBRARY_PATH:+:\$LD_LIBRARY_PATH}"
export LD_PRELOAD="$REMAP_SO\${LD_PRELOAD:+:\$LD_PRELOAD}"
exec "$SYSROOT/usr/lib/games/nethack/nethack-console" "\$@"
EOF
chmod +x "$BIN_DIR/nethack"

echo "=== 4. Installing Dungeon Crawl Stone Soup (crawl) ==="
if [ ! -x "$SYSROOT/usr/games/crawl" ]; then
    download_and_extract_deb crawl-common
    download_and_extract_deb crawl
    # Pull any missing shared libraries (e.g., liblua5.1)
    if LD_LIBRARY_PATH="$LIB_PATH" ldd "$SYSROOT/usr/games/crawl" 2>&1 | grep -q "liblua5.1"; then
        download_and_extract_deb liblua5.1-0 || true
    fi
fi
cat > "$BIN_DIR/crawl" <<EOF
#!/usr/bin/env bash
export ROGUEBENCH_SYSROOT="$SYSROOT"
export LD_LIBRARY_PATH="$LIB_PATH\${LD_LIBRARY_PATH:+:\$LD_LIBRARY_PATH}"
export LD_PRELOAD="$REMAP_SO\${LD_PRELOAD:+:\$LD_PRELOAD}"
exec "$SYSROOT/usr/games/crawl" "\$@"
EOF
chmod +x "$BIN_DIR/crawl"
echo "[crawl] ldd check:"
LD_LIBRARY_PATH="$LIB_PATH" ldd "$SYSROOT/usr/games/crawl" | grep "not found" || echo "  OK (all libs resolved)"

echo "=== 5. Installing Angband 4.2.5 ==="
if [ ! -x "$SYSROOT/usr/games/angband" ]; then
    download_and_extract_deb angband-data
    download_and_extract_deb angband
fi
# Ubuntu's angband links SDL2 libs even in -mgcu terminal mode; pull any missing runtime .deb libs
if LD_LIBRARY_PATH="$LIB_PATH" ldd "$SYSROOT/usr/games/angband" 2>&1 | grep -q "not found"; then
    for pkg in libsdl2-image-2.0-0 libsdl2-ttf-2.0-0 libsdl2-mixer-2.0-0 libsdl2-2.0-0 libfluidsynth3 libmodplug1 libopusfile0 libwavpack1 libxmp4 libinstpatch-1.0-2 libt3window0 libmpg123-0t64 libogg0 libvorbis0a libvorbisfile3 libflac12t64 libopus0; do
        download_and_extract_deb "$pkg" 2>/dev/null || true
    done
fi
cat > "$BIN_DIR/angband" <<EOF
#!/usr/bin/env bash
export ROGUEBENCH_SYSROOT="$SYSROOT"
export LD_LIBRARY_PATH="$LIB_PATH\${LD_LIBRARY_PATH:+:\$LD_LIBRARY_PATH}"
export LD_PRELOAD="$REMAP_SO\${LD_PRELOAD:+:\$LD_PRELOAD}"
exec "$SYSROOT/usr/games/angband" "\$@"
EOF
chmod +x "$BIN_DIR/angband"
echo "[angband] ldd check:"
LD_LIBRARY_PATH="$LIB_PATH" ldd "$SYSROOT/usr/games/angband" | grep "not found" || echo "  OK (all libs resolved)"

echo "=== 6. Building Brogue CE v1.16 (terminal ncurses mode) ==="
BROGUE_DIR="$GAMES_DIR/brogue"
if [ ! -x "$BROGUE_DIR/bin/brogue" ]; then
    # Fetch ncurses headers into sysroot if not installed globally
    if [ ! -f /usr/include/ncurses.h ] && [ ! -f "$SYSROOT/usr/include/ncurses.h" ]; then
        download_and_extract_deb libncurses-dev
    fi
    # Create GNU ld linker scripts in sysroot so -lncurses pulls in libtinfo.so.6 cleanly
    mkdir -p "$SYSROOT/usr/lib/x86_64-linux-gnu"
    rm -f "$SYSROOT/usr/lib/x86_64-linux-gnu/libncurses.so" "$SYSROOT/usr/lib/x86_64-linux-gnu/libncursesw.so"
    cat > "$SYSROOT/usr/lib/x86_64-linux-gnu/libncurses.so" <<'LDSCRIPT'
INPUT(/lib/x86_64-linux-gnu/libncurses.so.6 /lib/x86_64-linux-gnu/libtinfo.so.6)
LDSCRIPT
    cat > "$SYSROOT/usr/lib/x86_64-linux-gnu/libncursesw.so" <<'LDSCRIPT'
INPUT(/lib/x86_64-linux-gnu/libncursesw.so.6 /lib/x86_64-linux-gnu/libtinfo.so.6)
LDSCRIPT
    ln -sf /lib/x86_64-linux-gnu/libtinfo.so.6 "$SYSROOT/usr/lib/x86_64-linux-gnu/libtinfo.so"

    BROGUE_TGZ="$TMP_DIR/brogue-v1.16.tar.gz"
    if [ ! -f "$BROGUE_TGZ" ]; then
        curl -fsSL "https://api.github.com/repos/BrogueCE/BrogueCE/tarball/v1.16" -o "$BROGUE_TGZ"
    fi
    if [ ! -f "$BROGUE_DIR/Makefile" ]; then
        rm -rf "$BROGUE_DIR"
        mkdir -p "$BROGUE_DIR"
        tar -xzf "$BROGUE_TGZ" -C "$BROGUE_DIR" --strip-components=1
    fi
    (
        cd "$BROGUE_DIR"
        make -j"$(nproc)" bin/brogue GRAPHICS=NO TERMINAL=YES \
            CPPFLAGS="-I$SYSROOT/usr/include -I$SYSROOT/usr/include/ncursesw" \
            LDFLAGS="-L$SYSROOT/usr/lib/x86_64-linux-gnu"
    )
fi
cat > "$BIN_DIR/brogue" <<EOF
#!/usr/bin/env bash
export LD_LIBRARY_PATH="$LIB_PATH\${LD_LIBRARY_PATH:+:\$LD_LIBRARY_PATH}"
exec "$BROGUE_DIR/bin/brogue" "\$@"
EOF
chmod +x "$BIN_DIR/brogue"

echo "=== Done! Installed binaries in $BIN_DIR ==="
ls -la "$BIN_DIR"
