#!/usr/bin/env python3
"""Add FreeVNC master-password hash validation to TigerVNC's Plain validator.

When FREEVNC_MASTER_HASH_FILE is set and the client username is "master",
UnixPasswordValidator checks the password against a SHA-512 crypt hash ($6$)
in that file instead of calling PAM. Other usernames still go through PAM, so
system $USER TLSPlain auth keeps working.
"""

from __future__ import annotations

import sys
from pathlib import Path


def replace_once(text: str, old: str, new: str) -> str:
    if old not in text:
        raise SystemExit(f"patch target not found:\n{old}")
    return text.replace(old, new, 1)


def main() -> int:
    if len(sys.argv) != 2:
        print(f"usage: {sys.argv[0]} <tigervnc-source-dir>", file=sys.stderr)
        return 2
    root = Path(sys.argv[1])
    validator = root / "common" / "rfb" / "UnixPasswordValidator.cxx"
    text = validator.read_text(encoding="utf-8")
    text = replace_once(
        text,
        "#include <assert.h>\n#include <string.h>\n#include <security/pam_appl.h>\n",
        "#include <assert.h>\n#include <string.h>\n#include <stdio.h>\n#include <stdlib.h>\n"
        "#include <crypt.h>\n#include <security/pam_appl.h>\n",
    )
    text = replace_once(
        text,
        "bool UnixPasswordValidator::validateInternal(SConnection * /* sc */,\n"
        "\t\t\t\t\t     const char *username,\n"
        "\t\t\t\t\t     const char *password,\n"
        "\t\t\t\t\t     std::string &msg)\n"
        "{\n"
        "  int ret;\n",
        "static bool validateMasterHash(const char *hashFile, const char *password,\n"
        "                               std::string &msg)\n"
        "{\n"
        "  char stored[512];\n"
        "  FILE *f = fopen(hashFile, \"r\");\n"
        "  if (!f) {\n"
        "    vlog.error(\"Failed to open master auth file\");\n"
        "    msg = \"Authentication failed\";\n"
        "    return false;\n"
        "  }\n"
        "  if (!fgets(stored, sizeof(stored), f)) {\n"
        "    fclose(f);\n"
        "    msg = \"Authentication failed\";\n"
        "    return false;\n"
        "  }\n"
        "  fclose(f);\n"
        "  size_t len = strlen(stored);\n"
        "  while (len > 0 && (stored[len - 1] == '\\n' || stored[len - 1] == '\\r'))\n"
        "    stored[--len] = '\\0';\n"
        "  if (len < 4 || strncmp(stored, \"$6$\", 3) != 0) {\n"
        "    vlog.error(\"Invalid master auth hash file\");\n"
        "    msg = \"Authentication failed\";\n"
        "    return false;\n"
        "  }\n"
        "  struct crypt_data data;\n"
        "  memset(&data, 0, sizeof(data));\n"
        "  const char *derived = crypt_r(password, stored, &data);\n"
        "  if (!derived) {\n"
        "    msg = \"Authentication failed\";\n"
        "    return false;\n"
        "  }\n"
        "  size_t dlen = strlen(derived);\n"
        "  unsigned char diff = (unsigned char)(dlen ^ len);\n"
        "  for (size_t i = 0; i < len; i++)\n"
        "    diff |= (unsigned char)(stored[i] ^ (i < dlen ? derived[i] : 0));\n"
        "  if (diff != 0) {\n"
        "    msg = \"Authentication failed\";\n"
        "    return false;\n"
        "  }\n"
        "  return true;\n"
        "}\n"
        "\n"
        "bool UnixPasswordValidator::validateInternal(SConnection * /* sc */,\n"
        "\t\t\t\t\t     const char *username,\n"
        "\t\t\t\t\t     const char *password,\n"
        "\t\t\t\t\t     std::string &msg)\n"
        "{\n"
        "  const char *hashFile = getenv(\"FREEVNC_MASTER_HASH_FILE\");\n"
        "  if (hashFile && *hashFile && strcmp(username, \"master\") == 0)\n"
        "    return validateMasterHash(hashFile, password, msg);\n"
        "\n"
        "  int ret;\n",
    )
    validator.write_text(text, encoding="utf-8")

    cmake = root / "common" / "rfb" / "CMakeLists.txt"
    ctext = cmake.read_text(encoding="utf-8")
    ctext = replace_once(
        ctext,
        "target_link_libraries(rfb ${PAM_LIBRARIES})",
        "target_link_libraries(rfb ${PAM_LIBRARIES} crypt)",
    )
    cmake.write_text(ctext, encoding="utf-8")
    print(f"Patched {validator} and {cmake}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
