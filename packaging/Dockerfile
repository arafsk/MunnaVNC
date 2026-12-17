FROM debian:bookworm

ENV DEBIAN_FRONTEND=noninteractive

RUN apt-get update -qq && apt-get install -y -qq \
    python3 python3-gi gir1.2-gtk-3.0 python3-pip python3-venv \
    tigervnc-scraping-server tigervnc-viewer \
    xvfb xauth x11-utils x11-xserver-utils \
    openssl ca-certificates curl file procps psmisc net-tools \
    imagemagick xdotool librsvg2-bin desktop-file-utils \
    libglib2.0-bin shared-mime-info >/dev/null

RUN python3 -m pip install --break-system-packages -q pyinstaller

WORKDIR /src
