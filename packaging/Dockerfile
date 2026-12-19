FROM debian:bookworm

ENV DEBIAN_FRONTEND=noninteractive

RUN apt-get update -qq && apt-get install -y -qq \
    python3 python3-gi gir1.2-gtk-3.0 python3-pip python3-venv \
    tigervnc-scraping-server tigervnc-viewer \
    xvfb xauth x11-utils x11-xserver-utils \
    openssl ca-certificates curl git file procps psmisc net-tools \
    imagemagick xdotool xclip openbox librsvg2-bin desktop-file-utils \
    libglib2.0-bin shared-mime-info \
    cmake g++ make pkg-config \
    libx11-dev libxext-dev libxdamage-dev libxfixes-dev libxrandr-dev libxtst-dev \
    libpixman-1-dev zlib1g-dev libjpeg-dev libpam0g-dev libgnutls28-dev \
    libglib2.0-dev libpipewire-0.3-dev uuid-dev libwayland-dev libxkbcommon-dev \
    wayland-protocols libcrypt-dev libsecret-tools \
    sway dbus xdg-desktop-portal xdg-desktop-portal-wlr >/dev/null

# Build patched TigerVNC 1.16.2 X11 + Wayland engines for this target architecture.
# Includes the 1.16.2 security fix, headless-keyboard guard, and FreeVNC's
# TLSPlain master-password hash validator.
COPY patches/ /tmp/build-patches/
RUN git clone --depth 1 --branch v1.16.2 https://github.com/TigerVNC/tigervnc.git /tmp/tigervnc && \
    python3 /tmp/build-patches/w0vncserver-no-keyboard.py /tmp/tigervnc && \
    python3 /tmp/build-patches/freevnc-auth-validator.py /tmp/tigervnc && \
    python3 /tmp/build-patches/filedrop-announcement.py /tmp/tigervnc && \
    cmake -S /tmp/tigervnc -B /tmp/tigervnc/build \
      -DCMAKE_BUILD_TYPE=Release -DBUILD_VIEWER=OFF -DBUILD_JAVA=OFF \
      -DENABLE_H264=OFF -DENABLE_NLS=OFF -DENABLE_SYSTEMD=OFF -DENABLE_SELINUX=OFF \
      -DENABLE_PWQUALITY=OFF -DENABLE_WAYLAND=ON -DENABLE_GNUTLS=ON -DENABLE_NETTLE=OFF \
      -DINSTALL_SYSTEMD_UNITS=OFF >/dev/null && \
    cmake --build /tmp/tigervnc/build --target x0vncserver w0vncserver -j"$(nproc)" >/dev/null && \
    install -m 0755 /tmp/tigervnc/build/unix/x0vncserver/x0vncserver /usr/local/bin/x0vncserver && \
    install -m 0755 /tmp/tigervnc/build/unix/w0vncserver/w0vncserver /usr/local/bin/w0vncserver && \
    rm -rf /tmp/tigervnc

RUN python3 -m pip install --break-system-packages -q pyinstaller

# rathole tunnel binary (Apache-2.0, v0.5.0) for integration tests.
RUN set -eux; \
    arch="$(dpkg --print-architecture)"; \
    case "$arch" in \
      amd64) asset="rathole-x86_64-unknown-linux-gnu.zip" ;; \
      arm64) asset="rathole-aarch64-unknown-linux-musl.zip" ;; \
      *) echo "Unsupported arch: $arch"; exit 1 ;; \
    esac; \
    curl -sSL -o /tmp/rathole.zip "https://github.com/rathole-org/rathole/releases/download/v0.5.0/${asset}"; \
    python3 -c "import zipfile; zipfile.ZipFile('/tmp/rathole.zip').extractall('/tmp/rathole')"; \
    install -m 0755 "$(find /tmp/rathole -type f -name rathole | head -1)" /usr/local/bin/rathole; \
    /usr/local/bin/rathole --version >/dev/null; \
    rm -rf /tmp/rathole /tmp/rathole.zip

WORKDIR /src
