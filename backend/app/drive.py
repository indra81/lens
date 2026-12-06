"""Google Drive access.

Signs in as a service account when its key file exists (the folder can then stay Restricted;
share it with the service account's email as Viewer). Otherwise falls back to the API key,
which only works for folders and files shared "Anyone with the link".
"""

import json
import os
import threading
import time
from collections.abc import Iterator

import httpx
import jwt

from app.config import settings

API = "https://www.googleapis.com/drive/v3/files"
METADATA_FIELDS = "id,name,description,mimeType,size,md5Checksum,createdTime,resourceKey,videoMediaMetadata"


class DriveError(RuntimeError):
    pass


SCOPE = "https://www.googleapis.com/auth/drive.readonly"
_tokens: dict[str, dict] = {}  # scope -> {"value", "expires"}
_token_lock = threading.Lock()


def uses_service_account() -> bool:
    return bool(settings.google_service_account_file) and os.path.isfile(settings.google_service_account_file)


def is_configured() -> bool:
    return uses_service_account() or bool(settings.google_drive_api_key)


def _access_token(scope: str = SCOPE) -> str:
    """OAuth token for the service account, cached until a few minutes before it expires. Other
    Google services (Text-to-Speech) ask with their own scope."""
    with _token_lock:
        token = _tokens.setdefault(scope, {"value": None, "expires": 0.0})
        if token["value"] and time.time() < token["expires"] - 300:
            return token["value"]
        with open(settings.google_service_account_file) as f:
            account = json.load(f)
        now = int(time.time())
        assertion = jwt.encode(
            {
                "iss": account["client_email"],
                "scope": scope,
                "aud": account["token_uri"],
                "iat": now,
                "exp": now + 3600,
            },
            account["private_key"],
            algorithm="RS256",
            headers={"kid": account.get("private_key_id")},
        )
        r = httpx.post(
            account["token_uri"],
            data={"grant_type": "urn:ietf:params:oauth:grant-type:jwt-bearer", "assertion": assertion},
            timeout=30,
        )
        if not r.is_success:
            raise DriveError(f"Service account sign-in failed ({r.status_code}): {r.text[:300]}")
        data = r.json()
        token.update(value=data["access_token"], expires=time.time() + data.get("expires_in", 3600))
        return token["value"]


def _headers(file_id: str | None = None, resource_key: str | None = None) -> dict[str, str]:
    # Credentials go in headers, not the URL, so they never show up in logs or tracebacks.
    if uses_service_account():
        headers = {"Authorization": f"Bearer {_access_token()}"}
    else:
        headers = {"X-Goog-Api-Key": settings.google_drive_api_key}
    # Older link-shared files may need their resource key to be readable.
    if file_id and resource_key:
        headers["X-Goog-Drive-Resource-Keys"] = f"{file_id}/{resource_key}"
    return headers


def _params(**extra) -> dict:
    return {"supportsAllDrives": "true", **extra}


def _check(r: httpx.Response) -> None:
    """Raises with Google's own explanation instead of a bare status code."""
    if r.is_success:
        return
    try:
        error = r.json()["error"]
        reasons = [d["reason"] for d in error.get("details", []) if "reason" in d]
        detail = f"{error.get('message')} ({', '.join(reasons) or error.get('status')})"
    except Exception:  # noqa: BLE001 — not a JSON error body
        detail = r.text[:300]
    hint = ""
    if r.status_code == 403:
        hint = (
            " Check that the Google Drive API is enabled in the project of the service account"
            " or API key, and that an API key has no website/IP restrictions blocking the server."
        )
    elif r.status_code == 404:
        hint = " The file or folder doesn't exist or isn't shared 'Anyone with the link'."
    raise DriveError(f"Drive API {r.status_code}: {detail}.{hint}")


def media_request(file_id: str, resource_key: str | None, range_header: str | None) -> httpx.Request:
    headers = _headers(file_id, resource_key)
    if range_header:
        headers["Range"] = range_header
    return httpx.Request("GET", f"{API}/{file_id}", params=_params(alt="media"), headers=headers)


def get_metadata(file_id: str, resource_key: str | None = None) -> dict:
    r = httpx.get(
        f"{API}/{file_id}",
        params=_params(fields=METADATA_FIELDS),
        headers=_headers(file_id, resource_key),
        timeout=30,
    )
    _check(r)
    return r.json()


FOLDER_MIME = "application/vnd.google-apps.folder"


def _list(query: str, fields: str, headers: dict[str, str] | None = None) -> Iterator[dict]:
    """Yields every file matching a Drive search query, across all result pages."""
    page_token = None
    while True:
        r = httpx.get(
            API,
            params=_params(
                q=query,
                fields=f"nextPageToken,files({fields})",
                pageSize=1000,
                includeItemsFromAllDrives="true",
                **({"pageToken": page_token} if page_token else {}),
            ),
            headers=headers or _headers(),
            timeout=60,
        )
        _check(r)
        data = r.json()
        yield from data.get("files", [])
        page_token = data.get("nextPageToken")
        if not page_token:
            return


def list_videos_in_folder(folder_id: str) -> Iterator[dict]:
    """Yields every video file directly in a link-shared folder (not recursive)."""
    yield from _list(f"'{folder_id}' in parents and mimeType contains 'video/' and trashed = false", METADATA_FIELDS)


def check_folder(folder_id: str, resource_key: str | None = None) -> dict:
    """Fails with a clear message unless the folder is readable with the API key."""
    try:
        meta = get_metadata(folder_id, resource_key)
    except DriveError as exc:
        if "404" in str(exc):
            if uses_service_account():
                with open(settings.google_service_account_file) as f:
                    email = json.load(f).get("client_email")
                advice = f"Share the folder with {email} as Viewer."
            else:
                advice = (
                    "Share the folder itself as 'Anyone with the link' (Viewer), or set up a service"
                    " account (GOOGLE_SERVICE_ACCOUNT_FILE)."
                )
            raise DriveError(f"Drive can't see folder {folder_id}. {advice}") from exc
        raise
    if meta.get("mimeType") != FOLDER_MIME:
        raise DriveError(f"{folder_id} is a file ({meta.get('name')}), not a folder.")
    return meta


def walk_videos(
    root_folder_id: str, root_resource_key: str | None = None, _path: tuple[dict, ...] = ()
) -> Iterator[tuple[dict, tuple[dict, ...]]]:
    """Yields (video, folder_path) for every video under the folder, sub folders included.

    folder_path lists the sub folders between the root and the video as {"id", "name"} dicts;
    it is empty for videos directly in the root folder.
    """
    folder = _path[-1] if _path else {"id": root_folder_id, "resource_key": root_resource_key}
    subfolders = []
    for f in _list(
        f"'{folder['id']}' in parents and trashed = false"
        f" and (mimeType contains 'video/' or mimeType = '{FOLDER_MIME}')",
        METADATA_FIELDS,
        # Folders shared before 2021 may need their resource key to be listed.
        headers=_headers(folder["id"], folder.get("resource_key")),
    ):
        if f["mimeType"] == FOLDER_MIME:
            subfolders.append({"id": f["id"], "name": f["name"], "resource_key": f.get("resourceKey")})
        else:
            yield f, _path
    for sub in sorted(subfolders, key=lambda s: s["name"].lower()):
        yield from walk_videos(root_folder_id, root_resource_key, (*_path, sub))


def download(file_id: str, resource_key: str | None, dest_path: str) -> None:
    """Streams a file to disk without holding it in memory."""
    req = media_request(file_id, resource_key, None)
    with httpx.Client(timeout=httpx.Timeout(60, read=300), follow_redirects=True) as client:
        r = client.send(req, stream=True)
        try:
            if r.status_code != 200:
                r.read()
                raise RuntimeError(f"Drive download failed ({r.status_code}): {r.text[:300]}")
            with open(dest_path, "wb") as f:
                for chunk in r.iter_bytes(1024 * 1024):
                    f.write(chunk)
        finally:
            r.close()
