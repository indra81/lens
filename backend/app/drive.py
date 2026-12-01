"""Google Drive access for files shared "anyone with the link" (API key, no OAuth)."""

from collections.abc import Iterator

import httpx

from app.config import settings

API = "https://www.googleapis.com/drive/v3/files"
METADATA_FIELDS = "id,name,description,mimeType,size,md5Checksum,createdTime,resourceKey,videoMediaMetadata"


def _headers(file_id: str, resource_key: str | None) -> dict[str, str]:
    # Older link-shared files may need their resource key to be readable.
    return {"X-Goog-Drive-Resource-Keys": f"{file_id}/{resource_key}"} if resource_key else {}


def _params(**extra) -> dict:
    return {"key": settings.google_drive_api_key, "supportsAllDrives": "true", **extra}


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
    r.raise_for_status()
    return r.json()


def list_videos_in_folder(folder_id: str) -> Iterator[dict]:
    """Yields every video file in a link-shared folder (not recursive)."""
    page_token = None
    while True:
        r = httpx.get(
            API,
            params=_params(
                q=f"'{folder_id}' in parents and mimeType contains 'video/' and trashed = false",
                fields=f"nextPageToken,files({METADATA_FIELDS})",
                pageSize=1000,
                includeItemsFromAllDrives="true",
                **({"pageToken": page_token} if page_token else {}),
            ),
            timeout=60,
        )
        r.raise_for_status()
        data = r.json()
        yield from data.get("files", [])
        page_token = data.get("nextPageToken")
        if not page_token:
            return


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
