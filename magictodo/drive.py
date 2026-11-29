"""Drive links for deliverables (task sgax): the Google Drive page of a file under life/.

Every artifact file lives in the Insync mirror of Alex's Drive, so it also has a Drive page. On his
phone a drive.google.com / docs.google.com link opens the Drive (or Docs, Sheets) app, which can show
or hand off anything the browser can't: Word and Excel files, big PDFs, videos. This finds that page.

- A Google-native stub (`.gddoc`, `.gdsheet` ...; Insync writes them) holds its own URL: read it.
- Any other file: walk the Drive API from My Drive's root, one folder name at a time (folder ids are
  cached for the life of the process). Read-only use of the drive-reorg OAuth token
  (`~/.config/drive-reorg/drive-write-token.json`, client in `devtools/spam/credentials.json`).

The id is cached on the artifact row (`artifacts.drive_id`), so each file is looked up once. A file
Insync hasn't uploaded yet is simply not found: no link, and it is tried again next time.
Tests: nothing here runs while MAGICTODO_LIFE_ROOT is set, unless MAGICTODO_DRIVE=1.
"""

from __future__ import annotations

import json
import os
import threading
import time
from pathlib import Path

GD_EXT = (".gddoc", ".gdsheet", ".gdslides", ".gddraw", ".gdform", ".gdmap", ".gdscript", ".gdsite", ".gdjam")
FOLDER = "application/vnd.google-apps.folder"
TOKEN = Path(os.environ.get("MAGICTODO_DRIVE_TOKEN", Path.home() / ".config/drive-reorg/drive-write-token.json"))
CREDS = Path(os.environ.get("MAGICTODO_DRIVE_CREDS", "/home/you/gdrive/life/devtools/spam/credentials.json"))
API = "https://www.googleapis.com/drive/v3/files"

_lock = threading.Lock()
_access: tuple[str, float] | None = None   # (token, expires at)
_folders: dict[str, str] = {}              # Drive-relative folder path -> id ('' = My Drive)


class DriveError(Exception):
    pass


def enabled() -> bool:
    return os.environ.get("MAGICTODO_DRIVE") == "1" or (
        "MAGICTODO_LIFE_ROOT" not in os.environ and TOKEN.exists() and CREDS.exists())


def file_url(fid: str) -> str:
    return f"https://drive.google.com/file/d/{fid}/view"


def stub_url(p: Path) -> str | None:
    """The page of a Google-native file from Insync's local stub, or None if `p` isn't one."""
    if p.suffix.lower() not in GD_EXT:
        return None
    try:
        d = json.loads(p.read_text()[:4096])
    except (OSError, ValueError):
        return None
    url = d.get("url")
    if isinstance(url, str) and url.startswith("https://"):
        return url
    return file_url(d["file_id"]) if isinstance(d.get("file_id"), str) else None


def _token(client) -> str:
    global _access
    if _access and _access[1] > time.time() + 60:
        return _access[0]
    t = json.loads(TOKEN.read_text())
    c = json.loads(CREDS.read_text())["installed"]
    r = client.post(c["token_uri"], data={"client_id": c["client_id"], "client_secret": c["client_secret"],
                                          "refresh_token": t["refresh_token"], "grant_type": "refresh_token"})
    if r.status_code != 200:
        raise DriveError(f"token refresh: HTTP {r.status_code}")
    j = r.json()
    _access = (j["access_token"], time.time() + float(j.get("expires_in", 3600)))
    return _access[0]


def _child(client, pid: str, name: str, folder: bool) -> list[dict]:
    q = "'{}' in parents and name = '{}' and trashed = false".format(pid, name.replace("\\", "\\\\").replace("'", "\\'"))
    q += f" and mimeType {'=' if folder else '!='} '{FOLDER}'"
    r = client.get(API, params={"q": q, "fields": "files(id,name,size,modifiedTime)", "pageSize": 10},
                   headers={"Authorization": f"Bearer {_token(client)}"})
    if r.status_code != 200:
        raise DriveError(f"files.list: HTTP {r.status_code}")
    return r.json().get("files", [])


def find_id(p: Path, drive_root: Path) -> str | None:
    """The Drive id of local file `p` (under the mirror `drive_root`), or None if Drive has no such
    file yet. Several files with the same name: the one whose size matches."""
    import httpx
    rel = p.relative_to(drive_root).parts
    with _lock, httpx.Client(timeout=15) as client:
        pid, sofar = "root", ""
        for part in rel[:-1]:
            sofar = f"{sofar}/{part}"
            if sofar not in _folders:
                hits = _child(client, pid, part, True)
                if len(hits) != 1:
                    return None
                _folders[sofar] = hits[0]["id"]
            pid = _folders[sofar]
        hits = _child(client, pid, rel[-1], False)
    if len(hits) > 1:
        size = str(p.stat().st_size)
        hits = [h for h in hits if h.get("size") == size] or hits
    return hits[0]["id"] if hits else None
