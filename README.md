# Lens

A private study platform for the Telegram/Drive video archive: every video is transcribed,
its screens are analysed (text screens are screenshotted and transcribed, other scenes are
described: landmarks, events, people), music is identified, and everything is tagged and
searchable down to the second. Members add notes and tags.

```
Telegram channel ─► EC2 script ─► Google Drive ─► POST /api/ingest ─► jobs (Postgres)
                                                                          │
                       Postgres + pgvector ◄── worker: ffmpeg · Gemini · Chromaprint · embeddings
                                                                          │
     browser ─► nginx ─► Vue app ──► FastAPI ──► streams video from Google Drive
                  └────► Keycloak (auth.missiv.online)
```

| Part | Tech | Where |
|---|---|---|
| Frontend | Vue 3 + Vite + TypeScript, keycloak-js | `frontend/` |
| API | Python 3.12, FastAPI, SQLAlchemy Core (plain SQL) | `backend/app/` |
| Worker | Same image, Postgres job queue (`SKIP LOCKED`) | `backend/worker/` |
| Database | Postgres 17 + pgvector, full-text search | `backend/alembic/versions/` |
| Auth | Keycloak 26, realm `lens` imported from `keycloak/realm-lens.json` | |
| Edge | nginx + Let's Encrypt | `nginx/templates/` |

Roles: `member` (default for every user: watch, search, add notes and tags),
`admin` (remove any tag or note, merge tags, reprocess videos), `ingest` (the script).

## Status

Working: ingest, duplicate detection, job queue with retries, Drive streaming with
seeking, video list/detail/search, notes, member tags, tag merging, admin status.

Next (stubs in `backend/worker/pipeline.py`): keyframe extraction, Gemini transcription,
frame analysis (OCR + scene description), music identification, summary/tags, embeddings,
then semantic search and Ask AI.

## Local development (Mac)

```bash
cp .env.example .env            # fill in passwords (any random values locally)
make up                         # db, Keycloak, api, worker (dev mode)
make frontend-install && make frontend
```

Run `make` to see every command. Locally, never use plain `docker compose up`: that is the
server setup, and its nginx needs the Let's Encrypt certificates that only exist on EC2.

- App: http://localhost:5173 — API docs: http://localhost:8000/api/docs
- Keycloak admin: http://localhost:8180 (user/password from `.env`). Create a user in realm
  `lens` to sign in; new users get the `member` role automatically.
- Backend unit tests: `make test`
- Logs: `make logs`. Database shell: `make psql`. Stop: `make down`.

## Deploying to the EC2 server

**1. Docker and swap** (once). The t3a.medium has 4 GiB RAM; swap keeps it from running out.

```bash
curl -fsSL https://get.docker.com | sudo sh && sudo usermod -aG docker ubuntu   # log out and in
sudo fallocate -l 4G /swapfile && sudo chmod 600 /swapfile && sudo mkswap /swapfile && sudo swapon /swapfile
echo '/swapfile none swap sw 0 0' | sudo tee -a /etc/fstab
```

**2. DNS.** A records for `lens.missiv.online` and `auth.missiv.online` → the server's
Elastic IP. Open ports 80 and 443 in the instance's security group.

**3. Code and secrets.**

```bash
sudo mkdir -p /opt/lens && sudo chown ubuntu /opt/lens
git clone <repo> /opt/lens && cd /opt/lens
cp .env.example .env && nano .env      # use `openssl rand -hex 32` for every secret
```

**3b. Drive access.** Copy the service account key to `/opt/lens/secrets/drive-service-account.json`
(`scp` it from your Mac; never commit it) and make it readable for the containers:
`chmod 644 secrets/drive-service-account.json`. The Videos folder is shared with the service
account's email as Viewer, so it can stay Restricted.

**4. TLS certificates** (once, before nginx runs; port 80 must be free):

```bash
docker run --rm -p 80:80 -v "$PWD/certbot/conf:/etc/letsencrypt" certbot/certbot:v3.0.1 \
  certonly --standalone -d lens.missiv.online -d auth.missiv.online \
  --email <your-email> --agree-tos --no-eff-email
```

Renewal, via `crontab -e`:

```
0 3 * * * cd /opt/lens && docker compose --profile certbot run --rm certbot && docker compose exec nginx nginx -s reload
```

**5. Start.**

```bash
docker compose up -d --build
docker compose logs -f api worker
```

**6. Keycloak.** Sign in at https://auth.missiv.online/admin with the admin user from `.env`.
In realm **lens**: create the members' accounts (Users → Add user → Credentials), and give
yourself the `admin` role. The realm file is only imported on the very first start; later
changes are made in the console.

**7. Old videos and series.** Set `DRIVE_ROOT_FOLDER_ID` in `.env` to the Drive folder with
all videos, then add everything in it, sub folders included. Check first with the dry run:

```bash
make backfill-dry
make backfill
```

Running it again is safe: known videos are skipped, new ones are added.

**Series come from Drive folders.** Each sub folder of the main folder is a series; episode
numbers come from the file names ("Part 3", "Ep 3", "03 - ..."). The Telegram script uploads to
the main folder; to put a video in a series, move it into the series sub folder on Drive. The
worker re-reads the folders every `DRIVE_SYNC_MINUTES` (default 30) and follows such moves,
including renamed folders and videos moved back out. `make backfill` does the same right away.

## Connecting the Telegram/Drive script

After the upload to Drive succeeds, register the video. The call is idempotent: sending
the same `drive_file_id` twice does nothing the second time.

```python
import requests

KEYCLOAK_TOKEN_URL = "https://auth.missiv.online/realms/lens/protocol/openid-connect/token"
LENS_INGEST_URL = "https://lens.missiv.online/api/ingest"

def register_with_lens(drive_file: dict, telegram_message_id: int, channel: str, posted_at: str):
    token = requests.post(KEYCLOAK_TOKEN_URL, data={
        "grant_type": "client_credentials",
        "client_id": "lens-ingest",
        "client_secret": LENS_INGEST_CLIENT_SECRET,   # same value as in /opt/lens/.env
    }, timeout=10).json()["access_token"]

    r = requests.post(LENS_INGEST_URL, headers={"Authorization": f"Bearer {token}"}, json={
        "drive_file_id": drive_file["id"],
        "title": drive_file.get("name"),
        "md5_checksum": drive_file.get("md5Checksum"),   # ask Drive for fields="id,name,md5Checksum,size,mimeType"
        "size_bytes": int(drive_file["size"]) if drive_file.get("size") else None,
        "mime_type": drive_file.get("mimeType"),
        "telegram_channel": channel,
        "telegram_message_id": telegram_message_id,
        "posted_at": posted_at,                          # ISO 8601
    }, timeout=10)
    r.raise_for_status()
    return r.json()   # {"video_id", "created", "queued", "duplicate_of", "status"}
```

A failure here should be logged, not stop the Telegram/Drive flow: the backfill command
picks up anything that was missed.

## Notes

- Lens reads Drive as a service account (`secrets/drive-service-account.json`, Viewer on the
  Videos folder); the browser only gets short-lived signed URLs from the API. Videos that are
  still shared "anyone with the link" remain reachable through those Drive links.
- Search snippets contain member-written text; the frontend escapes them before
  highlighting (`SearchView.vue`). Keep it that way.
- The Keycloak admin console is reachable publicly at `/admin`. Consider limiting it to
  your IP in `nginx/templates/default.conf.template`.
