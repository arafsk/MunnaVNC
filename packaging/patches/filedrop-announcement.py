#!/usr/bin/env python3
"""Add the FileDropEndpoint parameter and draft 1 announcement to TigerVNC 1.16.2.

Both x0vncserver and w0vncserver expose a FileDropEndpoint string parameter.
When a client declares the DesktopEndpoint pseudo-encoding (0x46445031) in
SetEncodings, the server sends a zero-sized framebuffer rectangle carrying
the endpoint version/flags/service/URL/token. An empty value withdraws.

Usage: filedrop-announcement.py <tigervnc-source-dir>
"""

import sys
from pathlib import Path

ROOT = Path(sys.argv[1]) if len(sys.argv) > 1 else Path.cwd()


def replace_once(rel, old, new):
    path = ROOT / rel
    text = path.read_text()
    if text.count(old) != 1:
        raise SystemExit(
            f"{rel}: expected exactly one occurrence of {old[:70]!r}, "
            f"found {text.count(old)}"
        )
    path.write_text(text.replace(old, new))


def write(rel, content):
    path = ROOT / rel
    if path.exists():
        raise SystemExit(f"{rel}: already exists")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content)


# Header-only so the existing librfb source list needs no change.
HEADER = """// Distributed under the Apache License 2.0 (see the TigerVNC license).
//
// File Drop draft 1 (DesktopEndpoint pseudo-encoding) announcement.
// The server sends a zero-sized framebuffer rectangle with encoding
// 0x46445031 carrying version/flags/service/URL/token.

#ifndef __RFB_FILEDROPENDPOINT_H__
#define __RFB_FILEDROPENDPOINT_H__

#include <cstddef>
#include <string>

#include <rdr/OutStream.h>

namespace rfb {

const int fileDropEndpointEncoding = 0x46445031;

// Defined by each engine binary from its FileDropEndpoint parameter;
// returns "" when the endpoint is withdrawn.
const char* fileDropEndpointValue();

namespace {

void append16(std::string& out, unsigned value) {
  out.push_back(static_cast<char>((value >> 8) & 0xFF));
  out.push_back(static_cast<char>(value & 0xFF));
}

bool parseEndpoint(const char* value, std::string& url, std::string& token,
                   bool& sameHost) {
  std::string text(value);
  sameHost = false;
  const char* prefix = "samehost ";
  if (text.compare(0, 9, prefix) == 0) {
    sameHost = true;
    text.erase(0, 9);
  }
  const auto space = text.find(' ');
  if (space == std::string::npos) return false;
  url = text.substr(0, space);
  token = text.substr(space + 1);
  while (!token.empty() && (token.back() == '\\r' || token.back() == '\\n' ||
                           token.back() == ' '))
    token.pop_back();
  return !url.empty() && !token.empty();
}

std::string buildPayload(const std::string& url, const std::string& token,
                         bool sameHost) {
  const std::string service = "file-drop";
  std::string payload;
  payload.push_back(1);  // version
  payload.push_back(sameHost ? 1 : 0);  // flags
  append16(payload, 0);  // reserved
  append16(payload, service.size());
  payload += service;
  append16(payload, url.size());
  payload += url;
  append16(payload, token.size());
  payload += token;
  return payload;
}

} // namespace

inline void sendFileDropEndpoint(rdr::OutStream* os, const char* value) {
  if (os == nullptr || value == nullptr || *value == '\\0') return;
  std::string url, token;
  bool sameHost = false;
  if (!parseEndpoint(value, url, token, sameHost)) return;
  const std::string payload = buildPayload(url, token, sameHost);
  os->writeU8(0);  // FramebufferUpdate
  os->pad(1);
  os->writeU16(1);  // one rectangle
  os->writeS16(0);  // x
  os->writeS16(0);  // y
  os->writeU16(0);  // width
  os->writeU16(0);  // height
  os->writeU32(fileDropEndpointEncoding);
  os->writeBytes(reinterpret_cast<const uint8_t*>(payload.data()),
                 payload.size());
  os->flush();
}

} // namespace rfb

#endif // __RFB_FILEDROPENDPOINT_H__
"""

PARAMETER_BLOCK = """core::StringParameter
  desktopName("desktop", "Name of VNC desktop", defaultDesktopName());
core::StringParameter
  fileDropEndpoint("FileDropEndpoint",
                   "File drop endpoint: [samehost ]URL TOKEN (empty withdraws)", "");

namespace rfb {
const char* fileDropEndpointValue() {
  // Captured once at first use; the parameter is set before any client
  // connects, and changes take effect on restart/reconnect.
  static const std::string value = [] { return fileDropEndpoint.getValueStr(); }();
  return value.c_str();
}
} // namespace rfb"""

# SConnection: announce after the client declares the encoding.
replace_once(
    "common/rfb/SConnection.cxx",
    "#include <rfb/SMsgWriter.h>",
    "#include <rfb/SMsgWriter.h>\n#include <rfb/FileDropEndpoint.h>",
)
replace_once(
    "common/rfb/SConnection.cxx",
    """  client.setEncodings(nEncodings, encodings);

  supportsLocalCursor();""",
    """  client.setEncodings(nEncodings, encodings);

  if (client.supportsEncoding(fileDropEndpointEncoding)) {
    sendFileDropEndpoint(getOutStream(), fileDropEndpointValue());
  }

  supportsLocalCursor();""",
)

# x0vncserver: parameter + value function.
replace_once(
    "unix/x0vncserver/x0vncserver.cxx",
    "#include <rfb/VNCServerST.h>",
    "#include <rfb/VNCServerST.h>\n#include <rfb/FileDropEndpoint.h>\n#include <string>",
)
replace_once(
    "unix/x0vncserver/x0vncserver.cxx",
    """core::StringParameter
  desktopName("desktop", "Name of VNC desktop", defaultDesktopName());""",
    PARAMETER_BLOCK,
)

# w0vncserver: same parameter and value function.
replace_once(
    "unix/w0vncserver/parameters.cxx",
    '#include "parameters.h"',
    '#include "parameters.h"\n#include <rfb/FileDropEndpoint.h>\n#include <string>',
)
replace_once(
    "unix/w0vncserver/parameters.cxx",
    """core::StringParameter
  desktopName("desktop", "Name of VNC desktop", defaultDesktopName());""",
    PARAMETER_BLOCK,
)

write("common/rfb/FileDropEndpoint.h", HEADER)

print("filedrop-announcement: patched", ROOT)