# Linux build environment for MunnaVNC (Tauri v2).
# Produces .deb and .AppImage without needing a Linux host or VM.
FROM node:22-bookworm

ENV DEBIAN_FRONTEND=noninteractive

RUN apt-get update && apt-get install -y --no-install-recommends \
      libwebkit2gtk-4.1-dev \
      libgtk-3-dev \
      build-essential \
      curl \
      wget \
      file \
      libxdo-dev \
      libssl-dev \
      libayatana-appindicator3-dev \
      librsvg2-dev \
      libsoup-3.0-dev \
      pkg-config \
      ca-certificates \
      fuse \
      libpipewire-0.3-dev \
      libspa-0.2-dev \
      libdbus-1-dev \
      libclang-dev \
      clang \
      libgbm-dev \
      libdrm-dev \
      libwayland-dev \
      libxkbcommon-dev \
      libxkbcommon-x11-dev \
      libxcb1-dev \
      libxcb-shm0-dev \
      libxcb-randr0-dev \
      libxcb-xfixes0-dev \
      libxcb-composite0-dev \
      libegl1-mesa-dev \
      libgl1-mesa-dev \
    && rm -rf /var/lib/apt/lists/*

RUN curl --proto '=https' --tlsv1.2 -sSf https://sh.rustup.rs | sh -s -- -y --profile minimal \
    && /root/.cargo/bin/rustc --version

ENV PATH=/root/.cargo/bin:$PATH
ENV CARGO_TERM_COLOR=always

WORKDIR /app

# Dependency layer first for cache reuse
COPY package.json package-lock.json ./
RUN npm ci

COPY . .

# Tauri needs the frontend built; `tauri build` runs beforeBuildCommand itself.
RUN npm run tauri build -- --bundles deb,appimage

CMD ["sh", "-c", "ls -lh src-tauri/target/release/bundle/deb/*.deb src-tauri/target/release/bundle/appimage/*.AppImage 2>/dev/null"]
