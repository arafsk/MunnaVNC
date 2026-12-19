#!/usr/bin/env python3
"""Upload through the file-drop endpoint inside the AppImage container.

Runs inside the clean container (python3 available) against the packaged
app's endpoint on 127.0.0.1:5902, then checks the file landed in the inbox.
"""

from __future__ import annotations

import pathlib
import sys

sys.path.insert(0, "/repo/tests")

from draft_client import DraftClient, entry_for_path  # noqa: E402

TOKEN = sys.argv[1]
INBOX = pathlib.Path(sys.argv[2])
NAME = "appimage-upload.txt"
source = pathlib.Path("/tmp") / NAME
source.write_bytes(b"uploaded through the AppImage in a clean container\n")

client = DraftClient("127.0.0.1", 1)
client.endpoint_url = "https://127.0.0.1:5902/"
client.token = TOKEN
response = client.send_offers([entry_for_path(source)])
entry = response["files"][0]
if entry["result"] != "accept":
    print(f"FAIL offer rejected: {entry}")
    sys.exit(1)
client.upload_tus(source, entry["upload"]["url"])
if (INBOX / NAME).read_bytes() != source.read_bytes():
    print("FAIL file did not land with matching bytes")
    sys.exit(1)
print("PASS draft client uploads through the packaged AppImage endpoint and the file lands")