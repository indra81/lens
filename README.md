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
docker compose -f docker-compose.yml -f docker-compose.dev.yml up -d --build db keycloak api worker
cd frontend && npm install && npm run dev
```

- App: http://localhost:5173 — API docs: http://localhost:8000/api/docs
- Keycloak admin: http://localhost:8180 (user/password from `.env`). Create a user in realm
  `lens` to sign in; new users get the `member` role automatically.
- Backend unit tests: `cd backend && python3 -m venv .venv && .venv/bin/pip install -r requirements-dev.txt && .venv/bin/pytest`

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

**7. Old videos.** Queue everything already in the Drive folder (check first with `--dry-run`):

```bash
docker compose exec api python -m app.cli backfill --folder-id <DRIVE_FOLDER_ID> --dry-run
docker compose exec api python -m app.cli backfill --folder-id <DRIVE_FOLDER_ID>
```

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

- Videos stay "anyone with the link" on Drive. The API streams them using
  `GOOGLE_DRIVE_API_KEY`; the browser gets short-lived signed URLs. Keycloak protects the app
  and its analysis, not the raw Drive links.
- Search snippets contain member-written text; the frontend escapes them before
  highlighting (`SearchView.vue`). Keep it that way.
- The Keycloak admin console is reachable publicly at `/admin`. Consider limiting it to
  your IP in `nginx/templates/default.conf.template`.
