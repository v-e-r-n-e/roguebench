FROM ubuntu:24.04

ENV DEBIAN_FRONTEND=noninteractive \
    PYTHONUNBUFFERED=1 \
    PATH="/usr/local/sbin:/usr/local/bin:/usr/games:/usr/sbin:/usr/bin:/sbin:/bin" \
    ROGUEBENCH_DATA_DIR="/data"

# 1. System packages + NetHack, DCSS (crawl), Angband, and build tools for Brogue CE
RUN apt-get update && apt-get install -y --no-install-recommends \
    python3 python3-pip python3-venv \
    curl ca-certificates gcc make libncurses-dev \
    nethack-console crawl angband \
    && rm -rf /var/lib/apt/lists/*

# Ensure standard binary names in /usr/local/bin and writable Angband var dirs
RUN ln -sf /usr/lib/games/nethack/nethack-console /usr/local/bin/nethack \
    && ln -sf /usr/games/crawl /usr/local/bin/crawl \
    && ln -sf /usr/games/angband /usr/local/bin/angband \
    && mkdir -p /var/games/angband/save /var/games/angband/scores /var/games/angband/panic /var/games/angband/archive \
    && chmod -R 777 /var/games/angband

# 2. Install ADOM 3.3.3 (Free ASCII Linux x86_64) + Debian ncurses5/tinfo5 compat libs
RUN set -eu; \
    mkdir -p /opt/adom /tmp/adom_build/ext; \
    curl -fsSL "https://slackware.uk/sbosrcarch/by-name/games/adom/adom_linux_debian_64_3.3.3.tar.gz" -o /tmp/adom_build/adom.tgz; \
    tar -xzf /tmp/adom_build/adom.tgz -C /opt/adom --strip-components=1; \
    chmod +x /opt/adom/adom; \
    ln -sf /opt/adom/adom /usr/local/bin/adom; \
    POOL_URL="https://deb.debian.org/debian/pool/main/n/ncurses/"; \
    INDEX_HTML="$(curl -fsSL "$POOL_URL")"; \
    for pat in 'libtinfo5_6\.[0-9][^" ]*_amd64\.deb' 'libncurses5_6\.[0-9][^" ]*_amd64\.deb'; do \
        DEB_NAME="$(echo "$INDEX_HTML" | grep -oE "$pat" | sort -V | tail -n 1)"; \
        curl -fsSL "${POOL_URL}${DEB_NAME}" -o "/tmp/adom_build/${DEB_NAME}"; \
        dpkg-deb -x "/tmp/adom_build/${DEB_NAME}" /tmp/adom_build/ext; \
    done; \
    cp -a /tmp/adom_build/ext/lib/x86_64-linux-gnu/lib*.so* /usr/local/lib/; \
    /sbin/ldconfig; \
    ldd /opt/adom/adom | grep -q "not found" && exit 1 || true; \
    rm -rf /tmp/adom_build

# 3. Compile Brogue CE v1.16 in pure terminal (ncurses) mode
RUN set -eu; \
    mkdir -p /tmp/brogue_build; \
    curl -fsSL "https://api.github.com/repos/BrogueCE/BrogueCE/tarball/v1.16" -o /tmp/brogue_build/brogue.tgz; \
    tar -xzf /tmp/brogue_build/brogue.tgz -C /tmp/brogue_build --strip-components=1; \
    cd /tmp/brogue_build; \
    make -j"$(nproc)" bin/brogue GRAPHICS=NO TERMINAL=YES; \
    install -m 755 bin/brogue /usr/local/bin/brogue; \
    rm -rf /tmp/brogue_build

# 4. Install RogueBench Python package
WORKDIR /app
COPY pyproject.toml README.md LICENSE ./
COPY roguebench ./roguebench
RUN pip3 install --no-cache-dir --break-system-packages .

RUN mkdir -p /data

EXPOSE 8788

CMD ["sh", "-c", "exec roguebench serve --host 0.0.0.0 --port ${PORT:-8788}"]
