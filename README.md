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
                  └────► Keycloak (auth.aporrhetaesoterika.xyz)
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

Working: ingest from the Telegram/Drive script, duplicate detection, Drive streaming with
seeking, video analysis (transcript, screens, text on screen, music, summary, topics, dates),
search by words and by meaning, series, topics, connections, timeline, notes, translations,
subtitles, dubbed audio,
admin processing page with an audit log, Lens login pages, and the protections in **Security**.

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
- The site name comes from `APP_NAME` in `.env` (`npm run dev` reads it; restart it after a change).
  The login pages use `KEYCLOAK_APP_NAME` when set, otherwise `APP_NAME`.
- Backend unit tests: `make test`
- Logs: `make logs`. Database shell: `make psql`. Stop: `make down`.

## Deploying to the EC2 server

**1. Docker and swap** (once). The t3a.medium has 4 GiB RAM; swap keeps it from running out.

```bash
curl -fsSL https://get.docker.com | sudo sh && sudo usermod -aG docker ubuntu   # log out and in
sudo apt-get install -y make rsync     # make for make import-data/backup/restore, rsync for the deploy
sudo fallocate -l 4G /swapfile && sudo chmod 600 /swapfile && sudo mkswap /swapfile && sudo swapon /swapfile
echo '/swapfile none swap sw 0 0' | sudo tee -a /etc/fstab
```

**2. DNS.** A records for `aporrhetaesoterika.xyz` and `auth.aporrhetaesoterika.xyz` → the server's
Elastic IP. Open ports 80 and 443 in the instance's security group.

**3. Folder and the `deploy` user.** Lens runs as its own Linux user, `deploy`, separate from
`ubuntu` (your login, desktop and other jobs). The GitHub Actions runner on the server runs as
`deploy` and fills `/opt/lens`: the compose file, Keycloak realm and database init, plus `.env`
and the Drive key written from the GitHub secrets (see **CI/CD**). Nothing secret is made by
hand on the server.

```bash
sudo adduser --disabled-password --gecos "" deploy && sudo usermod -aG docker deploy
sudo mkdir -p /opt/lens && sudo chown deploy:deploy /opt/lens
```

`deploy` has no password and no SSH key: you reach it with `sudo -iu deploy` from `ubuntu`.
Membership of the `docker` group amounts to root on this server.

**4. The GitHub Actions runner** (once), so deploys run on the server: see *CI/CD → One-time setup*.

**All server commands below run as `deploy` in `/opt/lens`.** From your `ubuntu` login:

```bash
sudo -iu deploy
cd /opt/lens
```

The Videos folder is shared with the service account's email as Viewer, so it can stay Restricted.

**4. TLS certificates** (once, before nginx runs; port 80 must be free):

```bash
docker run --rm -p 80:80 -v "$PWD/certbot/conf:/etc/letsencrypt" certbot/certbot:v3.0.1 \
  certonly --standalone -d aporrhetaesoterika.xyz -d auth.aporrhetaesoterika.xyz \
  --email <your-email> --agree-tos --no-eff-email
```

Renewal, via `crontab -e` as `deploy`:

```
0 3 * * * cd /opt/lens && make renew >> $HOME/lens-renew.log 2>&1
```

**5. Start.** Deploys come from GitHub Actions (see **CI/CD** below): merge to `main`, then
`make release VERSION=v1.0.0`; the server gets its `.env`, pulls the new images and restarts.
Logs: `make prod-logs`.

**6. Keycloak.** Open the admin console through the SSH tunnel (see **Security → Keycloak admin
console**) and sign in with the admin user from `.env`. In realm **lens**: create the members' accounts (Users → Add user → Credentials), and give
yourself the `admin` role. The realm file is only imported on the very first start; later
changes are made in the console.

**7. Old videos and series.** Set `DRIVE_ROOT_FOLDER_ID` (a GitHub variable, see **CI/CD**) to the Drive folder with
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

KEYCLOAK_TOKEN_URL = "https://auth.aporrhetaesoterika.xyz/realms/lens/protocol/openid-connect/token"
LENS_INGEST_URL = "https://aporrhetaesoterika.xyz/api/ingest"

def register_with_lens(drive_file: dict, telegram_message_id: int, channel: str, posted_at: str):
    token = requests.post(KEYCLOAK_TOKEN_URL, data={
        "grant_type": "client_credentials",
        "client_id": "lens-ingest",
        "client_secret": LENS_INGEST_CLIENT_SECRET,   # the LENS_INGEST_CLIENT_SECRET GitHub secret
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
- The Keycloak admin console is not on the internet: see **Security**.

## Cloudflare

The domain's DNS is at Cloudflare with the proxy on (orange cloud), so visitors reach Cloudflare
and Cloudflare reaches the server. What that needs, and what is already arranged:

- **SSL/TLS mode Full (strict)** in Cloudflare (SSL/TLS → Overview). The server keeps its own
  Let's Encrypt certificate; "Flexible" would make Cloudflare talk plain HTTP to it, which nginx
  redirects to HTTPS, in a loop.
- **Certificates renew as before** (`make renew`, cron): Let's Encrypt's check goes through
  Cloudflare to the server, which answers it on port 80 and, for when "Always Use HTTPS" is on,
  also on 443. To test without renewing:
  `docker compose --profile certbot run --rm certbot --dry-run` (in `/opt/lens`).
- **Real visitor addresses:** nginx believes Cloudflare's `CF-Connecting-IP` header only from
  Cloudflare's address ranges (listed at the top of `nginx/templates/default.conf.template`), so the
  rate limits count each visitor, not each Cloudflare server, and the logs, the API and Keycloak
  see the visitor. Cloudflare publishes the list at https://www.cloudflare.com/ips/; it changes
  rarely, but compare it now and then.
- **The deploy's health check** asks the server itself (`curl --resolve …:127.0.0.1`), not through
  Cloudflare, whose bot protection answers 403 to a script on a cloud server.
- **Videos** stream through Cloudflare uncached (`/api/stream/…` has no file extension, so
  Cloudflare passes it on). Seeking and long videos work: each part is its own short request.
  Cloudflare's free plan isn't meant for serving a lot of video; for a small audience that's
  fine, and with a growing one turn the proxy off (grey cloud) for the site's record.
- Turning the proxy off (DNS only) needs no change on the server: everything above keeps working.

## Security

What protects the site, and what to do when it gets in the way.

- **Sign-in:** Keycloak with PKCE; every API call needs a member, admin or ingest token. Videos
  and screenshots use signed links that expire.
- **Passwords:** at least 10 characters, not the username or email (asked at the next change).
  10 wrong passwords lock an account for a minute, growing to 15 minutes; it unlocks by itself,
  or in the admin console (Users → the user → turn off "Temporarily locked").
- **Two-step sign-in:** on for the Keycloak admin (master realm). Optional for members: avatar
  menu → **Account & security** → Signing in → authenticator app. To require it for someone:
  admin console → realm lens → Users → the user → Required user actions → Configure OTP; for
  everyone: Authentication → Required actions → Configure OTP → "Set as default action" (new
  users) plus the per-user step for existing ones. Lost phone: Users → the user → Credentials →
  delete the OTP entry.
- **Rate limits** (nginx, per address; over the limit the answer is 429): API 10 a second
  (bursts of 40), videos and screenshots 30 a second, Keycloak pages 5 a second, password and
  code forms 10 a minute, token requests 60 a minute.
- **Translations:** at most 10 new translations per member and 40 for the whole site per 24
  hours. Saved ones are always free.
- **Dubs:** at most 5 new dubs per member and 20 for the whole site per 24 hours (each takes
  the worker a few minutes of CPU). Saved ones are always free.
- **Headers:** Content-Security-Policy (scripts only from the site), no framing by other sites,
  HSTS, no camera/microphone/location access.
- **Video links** are signed for the member who opened the video and last an hour; the player gets a new one by itself when it expires. Each playback is
  logged with the member's Keycloak id, so a shared link can be traced
  (`make prod-logs | grep "stream "`). Screenshot links last 6 hours.
- **Searches by meaning** run the embedding model on the server: at most 20 per member per
  minute; repeated queries come from a cache.
- **Admin actions** (editing or deleting someone else's note, removing topics, merging topics,
  marking topics as different, reprocessing, dropping translations) are kept in the `admin_audit`
  table, with the deleted text, and listed on the Processing page.
- The API refuses to start on the public site without its own `URL_SIGNING_SECRET`.
- The API documentation (`/api/docs`) is only on in local development.
- The limits above are defaults in `backend/app/config.py` (`translations_per_member_per_day`,
  `translations_per_day`, `dubs_per_member_per_day`, `dubs_per_day`, `stream_url_ttl_s`, `semantic_searches_per_minute`) and the nginx
  template; change them there and release.
- `make keycloak-security` applies the Keycloak settings above (and the name on the login
  pages: `KEYCLOAK_APP_NAME`, otherwise `APP_NAME`); see below.

### Keycloak admin console

nginx blocks `/admin` and Keycloak's master (admin) realm, so the admin console is not on the
internet. Keycloak listens for it only on the server itself, on `127.0.0.1:8081`, and you reach
that through an SSH tunnel from your Mac.

**1. Open the tunnel** (same SSH login as for the server; add `-i ~/.ssh/<your key>` if you
normally pass a key) and leave it running:

```bash
ssh -N -L 8081:localhost:8081 ubuntu@aporrhetaesoterika.xyz
```

`-N` only forwards, it opens no shell, so the terminal seems to hang: that is the tunnel. The
server's IP works instead of the domain too (and is needed if the domain is ever put behind a
proxy such as Cloudflare). The local port must be **8081**: Keycloak sends the console's sign-in
to `http://localhost:8081`, so another local port breaks the sign-in.

**2. Open http://localhost:8081/admin/** and sign in with your Keycloak admin account and the
one-time code from your authenticator app.

**3. Close the tunnel** with Ctrl+C when done.

When it does not work:

- *"Address already in use"*: a tunnel is already open (`lsof -nP -iTCP:8081` shows it), so just
  use it, or close the other one.
- *The sign-in page is a 404, or opens on `auth.<domain>`*: the master realm's address was not
  moved to the tunnel yet. On the server run `make keycloak-security` (below).
- *"Connection refused"* in the tunnel's terminal: Keycloak is not running or still starting;
  check with `make prod-ps` on the server.
- *Locked out after wrong tries*: the master realm locks the account after 5 wrong passwords
  (for a minute, growing to 15 minutes); wait and try again.

**Keycloak settings from the command line.** `make keycloak-security` (security settings) and
`make keycloak-urls` (see **Moving to another domain**) run on the server, as `deploy` in
`/opt/lens`. They talk to Keycloak's admin API on the same local port and ask for the admin
username, password and one-time code (Enter uses the login from `.env`):

```bash
make keycloak-security
```

The deploy runs `make keycloak-security` too, with the login from `.env`. Keycloak only reads that
login on its very first start, so when the admin was renamed, got another password or has
two-step sign-in, the deploy warns "Keycloak security settings not applied" and the site carries
on. The settings are kept in Keycloak's database: run it by hand once, and again only when
`scripts/keycloak_admin.py` changes. After the deploy that first blocked `/admin`, run it before
using the tunnel: it moves the console's sign-in to the tunnel address.

Locally there is no tunnel: the dev Keycloak's console is http://localhost:8180, and port 8081
stays free for a tunnel to the server.

## Changing how videos are tagged

After a change to the tagging prompt (a new tag kind, say), the tags don't need a full
reprocess. `make retag` queues every analysed video for the summary, tags and search index again,
from the transcripts and screenshots already stored: no downloads, about $0.005 and a few
seconds per video, done by the running workers. A video's old tags that no video uses any more are
deleted; merges still apply.

Dynasties are tagged even when a video names them only in passing ("a Merovingian
necropolis"), on top of the 12 regular tags. A dynasty is kept only when its name really occurs
in the video's transcript, on-screen text, title or description, so none are borrowed from the
existing-tags list; a single passing line in a long video can still be missed.

The same step also collects the **dates** a video names (years, exact days, decades,
centuries, spans; BC as negative years) for the Timeline page and each video's "Dates
mentioned". A year, month or day is kept only when its number occurs in the video's own material.
Videos analysed before the timeline existed get their dates with `make retag`.

To file existing tags under a new kind without re-tagging, as for dynasties:
`make dynasty-tags` lists the candidates (one Gemini call), and after checking the list
`make dynasty-tags ARGS=--apply` re-files exactly those.

## Translations

On a video page, **Translate** offers about 40 languages, with a search box. A language
that isn't listed can be typed in there ("Yoruba", "Haitian Creole"); once translated, it is
listed for everyone. The first time someone picks
a language for a video, Gemini translates it (title, summary, transcript, dates mentioned,
key visuals, text on screen, tags and those section headings) and the result is saved in `video_translations`. Everyone after gets the
saved copy at no cost. The page remembers the last language picked and shows it
automatically on videos that already have it.

- It runs in the api container (it already has `GEMINI_API_KEY`), in parts, with progress on the page.
- Admins see **Translate again** to replace a bad translation.
- Add a language to the list: one line in `LANGUAGES` in `backend/app/translate.py`.
- When the Gemini credits are used up, the page says so; nothing is saved and it can be tried again later.
- Reprocessing a video (new transcript) makes its translations again at the end, reusing every
  line, slide, tag and heading whose text didn't change (corrections included); only new or
  changed text goes to Gemini. Dubs are dropped: they followed the old transcript's timing, and
  are made again when someone asks.
- Cost: about $0.002 a minute of video per language with Gemini 3.5 Flash (a 76-minute talk
  into Dutch: $0.16).

## Subtitles and dubbed audio

Under the title, next to **Translate** (a menu: it translates the page's text) are on/off
switches for the player: black with white text when on, white with black text when off:

- **Subtitles** (CC icon): the transcript as subtitles in the player (also in full screen). With a
  translation shown they are the translated lines, and on by default; otherwise the English
  translation or the words as spoken. Sung lines show between ♪.
- **Text on screen** (with a translation): the translated text on screen, at the top of the
  picture while that text is visible. Translations made before 2026-12-04 don't include the
  text on screen, so the switch doesn't appear for them; an admin's **Translate again** adds it.
- **Dubbed audio** (with a translation, in 32 languages; off when a video opens, the member
  switches it on per video): the translated lines spoken by a
  voice, in step with the video, with the video's own sound turned down, and back up while a
  song plays. When no one has asked for that language yet, switching it on asks the worker to
  make it (it goes before the analysis queue; the progress shows under the buttons) and it plays
  once ready. The worker saves it as `<media>/<video id>/dub-<lang>.m4a`
  (about 1 MB per 5 minutes). Everyone after gets the saved file. Admins see **Dub again**.

The voice is Google Cloud Text-to-Speech (`DUB_ENGINE=google`, the default): natural
Chirp 3 HD voices, called with the Drive service account. Enable the **Cloud Text-to-Speech API**
in that service account's Google Cloud project (billing on). The first million characters a
month are free, then about $30 per million (a 76-minute talk is about 22,000 characters, so
about $0.65 once the free allowance is used); under Google Cloud's terms the text is not used to
train models. `DUB_GOOGLE_VOICE` picks the Chirp 3 HD voice (default `Charon`) where a language
has it. Lines too long for their time are first shortened by Gemini (a fraction of a cent).

[Piper](https://github.com/OHF-Voice/piper1-gpl) is the fallback: free, run by the worker itself,
but robotic. It is used when `DUB_ENGINE=piper`, when Google fails (API off, no service
account) or has no voice for the language. Each Piper voice (~60 MB) is downloaded once into the
work volume; one voice per language is set in `VOICES` in `backend/app/dubbing.py`. The
languages offered for dubbing are those with a Piper voice. The dub records which voice made it
(`video_dubs.voice`, `google:<voice>` for Google).

### Passages Gemini refuses

Gemini's recitation check won't repeat some quoted texts word for word, often Bible verses or
songs. What the worker does instead, and records in `gemini_refusals` for the admin's
**Processing** page ("Passages Gemini refused", with links to the moment in the video):

- **Speech**: the refused 5-minute piece is halved again and again (down to about 37 s), so the
  rest keeps its exact words; the last bit is asked for a paraphrase, and if that is refused too,
  sent to Google Cloud Speech-to-Text (Chirp 3, no recitation check). Enable the
  **Cloud Speech-to-Text API** in the service account's project; about $0.016 a minute, so a
  fraction of a cent per gap. `SPEECH_FALLBACK=off` turns it off (the stretch is then left out).
- **Text on screen**: a refused slide is read with Tesseract.
- **Hide** (admins) on a "Text on screen" entry takes out text that was misread, such as scribbles
  copied as letters. The screenshot and its description stay; a reprocess reads the frame again.
  Gemini is also told to leave out writing it can't actually read.
- **Translation**: a line Gemini won't translate keeps its original language; correct it with
  the pencil on the video page (that also takes it off the list). Gemini also tends to hand back
  quoted lines in another language (Italian, Spanish) unchanged: those are asked again plainly,
  then translated from their English version; one still unchanged (3 words or more) is listed.
- **Summary**: skipped.

Videos analysed before these fixes are **refreshed in the background the first time someone
watches them** (`videos.analysis_version` below `ANALYSIS_VERSION` in `backend/app/services.py`;
job kind `refresh`, ahead of the queue). The page keeps showing what it has; the worker analyses
the video again and, at the end, adds only what is new in one transaction: transcript lines that
fill a gap, and slides with text where there was none. Old lines, slides, summary, tags, key
visuals and translations (with their corrections) stay; the new lines are translated into the
languages the video already has, and its dubs are made again. One refresh per video (a failed one
is tried again after a month). Bump `ANALYSIS_VERSION` after a future improvement to do the same.

Processing → **Older analyses** shows how many videos are still on an older version. Admins don't
have to wait for a visit to refresh one:

- **Refresh analysis** (admin button under the topics on a video page, next to **Reprocess from scratch**) and **Refresh** (in the refused
  passages list) refresh one video now, ahead of the queue, even one on the current version.
  Unlike **Reprocess video**, it keeps the transcript, translations, dubs and corrections.

It is recorded in the admin log.

### Suggest a fix

The AI transcribes and translates, so names and words can come out wrong. **Suggest a fix**
(next to **Dubbed audio** on a video page) lets members say what: the transcript or names, the
translation, text on screen, the title or description, or something else, with an optional
comment and the moment in the video. It goes to `fix_suggestions` and is emailed to
`ALERT_EMAIL_TO` (the same Gmail setup as the credits alert; without it, it is only listed), with
a link to that moment. Processing → **Suggested fixes** lists the open ones; the check mark takes
one off the list (recorded in the admin log). Suggesting again for the same video and part updates
the earlier one; at most 10 suggestions per member a day.

### Corrections by admins

Admins see a small pencil after each line (Processing → Admin actions records every change):

- **Original transcript line** (no translation picked): the words, and the English translation
  of a line not spoken in English. Saved translations into other languages keep their own line.
- **Description** (the summary under the title): kept when the summary is made again
  (`videos.summary_edited`; `make retag` and a reprocess leave it alone). Save it empty to let the
  next analysis write it.
- **Translated** transcript lines, text on screen, title and description (a translation picked):
  only that language changes.

Search by meaning still uses the old wording of a corrected line until the video is processed
again; full-text search sees the change at once. A reprocess from scratch makes a new transcript,
so corrected transcript lines are lost then.

### Watch progress

Like YouTube, each member's place in each video is kept (`watch_progress`): the player saves it
every 10 seconds while playing, on pause, at the end and when the page is left. Thumbnails (video
list, search, series) show a red bar for how far they got, and **Watched** once a video was seen
to the end (its last 8%, or for videos of 10 minutes and more its last 30 seconds). Opening a
started video continues where they left off ("Start from the beginning" goes back); a watched one
starts at the beginning and offers **Mark as not watched**. Each member only sees their own.

**My history (every member):** the avatar menu → **My history** (`/history`) lists the videos
the member watched, latest first and grouped by day, with how far they got and which translation
they had on; a search box filters by title. A row continues where they were, with that
translation; × removes it (the same as **Mark as not watched**: the place is forgotten too). The
server reads the history for the signed-in member only (`GET /api/me/history`).

**Watch history (admins):** Processing → **Watching** lists who watched which video, latest
first: how far they got, when, and with which translation (or the original; "spoken" when the
dub played). Pick a member to see only theirs; a row opens the video at their place with their
translation on, e.g. to check a translation a member says is wrong. It's the same
`watch_progress` row (one per member and video, the latest language), so a member's
**Mark as not watched** also removes it from the history. Members' names and languages are kept
from this version on; older rows show the name from the search or admin log, and no language.

### Screenshots and what they show

The analysis keeps a frame at each scene change (at most one every 2 s, at least one every 20 s;
up to 5 a minute), plus frames where **new text appears** over the same picture (a name card on a
portrait changes too few pixels to count as a scene change): the skipped keyframes are read locally
with Tesseract and kept when new words show up (a third of the frame limit at most). Tesseract
reads Latin, Greek and Cyrillic writing in every video, plus the scripts of the languages spoken in
it or written in its title (Arabic, Hebrew, Hindi, Chinese, Japanese... up to three more); small
frames (480p) are also read enlarged. Gemini describes each: one sentence, the text on screen, the key visual, and
a list of **visible elements** (objects, symbols, logos, artworks, animals, small background
details). Search covers all of it, so a word nobody says or writes ("owl statue", "cigarette")
still finds the moment, shown as **Shown** in the results.

- **Add screenshot** (under the player, any member): pause where something is shown that the
  screenshots miss and add it, with an optional note on what it shows. The browser takes the
  frame; the server re-encodes it (only pixels are kept) into `media/<video>/added/`, and the
  worker describes it within a minute or two (job kind `describe`, about $0.001; it goes before
  every other job). It appears under **Added screenshots** and in search, and stays through a
  Refresh or Reprocess. The member who added it, or an admin, can remove it; both are in the
  audit log. At most 60 per video.
- **Elements for videos analysed earlier:** new and refreshed videos get them automatically;
  older ones are listed by `make elements` (job kind `elements`): the video is downloaded again
  and only the elements are asked for, so descriptions, translations and corrections stay. About
  $0.00025 a frame (≈ $0.01 for a 10-minute video); these jobs run after everything else.

  ```bash
  make elements ARGS="--limit 3"          # try a few first (newest videos)
  make elements                           # then the rest; the command prints frames and cost
  ```

  One video at a time: **Scan for visible elements** on its page (admins; shown while it has
  older screenshots), or `make elements ARGS="--video <id>"`.

### Upload dates

`posted_at` is when a video's file reached Google Drive; **`uploaded_on`** is when it was first
published on the channel, where known. Lists (videos, search, music, map) sort by the upload date
and fall back to the Drive date; the video page and the video cards show it.

- **Import** from the channel's list of uploads, as text (`dates.txt`: per upload its title
  lines, maybe `[title](https://t.me/...)` and `Published Jun 19, 2020`, ending in a line
  `MM/DD/YYYY <file name>`) or the older Word layout (a date, `Text: <title>`, `File name: <file>`;
  `Originally Published: January 21, 2020`). A stated first publication date wins over the
  upload date. Titles are compared loosely (punctuation, `_` for `:`, Telegram links, the
  YouTube id in a downloaded file name, "AHK app" = "Alien Human Kind appendix"), but numbers
  must agree (part 2 never matches part 3) and a language or clip variant ("SPANISH",
  "trailer") is another video. A video listed more than once gets its earliest date, and a
  later re-upload without a "Published" line never replaces an older date. Titles several
  videos share ("Have a great weekend") are reported, not guessed.

  ```bash
  make import-dates FILE="dates.txt"                 # report only: matches, near matches, skipped
  make import-dates FILE="dates.txt" ARGS=--apply    # store them
  ```

  Copy the file to the server first (`scp`), and run it again whenever the list grows: it
  changes only what differs.
- **By hand** (admins): the pencil next to "Uploaded …" under the title, or **Add upload date**.
  A date set by hand is never changed by an import; **Clear** removes it.
- **New videos** from the download script (x-download-videos) bring it along: the script saves
  yt-dlp's `<name>.info.json` and sends its upload date as `uploaded_on` with `/api/ingest`.

### Topic search words

A topic is found by other words too: Gemini writes up to 10 search words per topic (other names,
spellings, abbreviations and the everyday words: "UFO" → flying saucer, alien spaceship, UAP),
so "spaceships" finds UFO on the Topics page ("also known as …") and as a topic chip above the
search results. New topics get them with the map lookup, every half hour (one small call); for
the existing ones, once (about $0.15 for 1,600 topics):

```bash
make related-words                # topics without search words
make related-words ARGS=--again   # all of them again (after a prompt change)
```


### Music names

The Music page groups plays of a song by title and artist (capitals don't matter), so two
spellings ("Paint It Black", "Paint It, Black") show as two songs. Admins fix that with the pencil
on a song: the new name changes every play of it, and the exact name of another song merges the
two (the dialog says so before saving). The correction is kept (`music_corrections`), so a
Refresh or Reprocess that detects the old name stores the new one. Each rename is in the audit log.

### Map

The **Map** tab shows the place and landmark topics on a world map (Leaflet, with OpenStreetMap's
map images; their policy asks for the credit line in the corner). Bigger pins have more videos,
nearby pins group into a numbered circle (the number of videos) until city level. Clicking a pin
lists its videos, each opening at the first moment the place comes up; `?place=<slug>` links
straight to a place.

Coordinates come from Gemini, which looks the names up once with a few video titles each (so
"Georgia" lands in the right country): `make geocode` for the first run (about $0.08 for ~500
places), after that the worker looks up new places every half hour. Planets, mythical places and
the like get no pin. Admins can, in the panel of a place, **Move pin** (then click on the map) or
**Take off map**; the list **Not on the map** below the map shows the places without a pin, to
place by hand. A hand-placed pin is never overwritten (`make geocode ARGS=--again` redoes the rest).

### Search log

Every search from the search bar is logged in `search_log`: who, the words, and how many
videos and moments it found. Processing → **Searches** shows the latest (tick **Only searches
that found nothing** to see what members miss) and the most searched words of the last 30 days;
click one to run it again (that is logged too).

### Song lyrics

Songs are transcribed too: each sung line is its own transcript line, marked as sung (♪ on the
page and in the subtitles), translated like the rest, and not dubbed. For well-known songs
Gemini may refuse to repeat the lyrics word for word; the line then gets a short paraphrase of
what it says, starting with "(paraphrased)". Videos analysed before this change have no lyrics
in their transcript; reprocess a video (Processing page, as admin) to get them, or all videos
with music at once (about $0.09 each; 355 videos ≈ $32):

```bash
make reprocess ARGS=--with-music   # on the server, in /opt/lens
```

Reprocessing also picks up text slides the old frame selection missed (white text on black),
but drops the video's saved translations and dubs; they are made again when someone asks.

## Email alerts

When the Gemini prepaid credits run out, the worker pauses (no video fails or loses an attempt),
emails once, checks again every 10 minutes and emails again when processing runs. Without the
settings below it still pauses, it just doesn't email.

The mail goes out through the Gmail API as a Google Workspace user, the same way
x-download-videos sends its mail: a service account with domain-wide delegation acts as that user.

1. **The key.** Reuse the x-download-videos key (already allowed to send), or create a service
   account key and, in the Workspace admin console (Security → Access and data control → API
   controls → Manage domain-wide delegation), add its client ID with the scope
   `https://www.googleapis.com/auth/gmail.send`. Save the key as
   `secrets/gmail-service-account.json` (gitignored):

   ```bash
   cp ../x-download-videos/service-account.json secrets/gmail-service-account.json
   ```

2. **`.env`**: who gets the mail, and the Workspace user it is sent as:

   ```
   ALERT_EMAIL_TO=you@example.com
   GMAIL_SENDER=sender@your-workspace-domain
   ```

3. **Load and test.** `.env` is read when a container is created, so recreate the workers
   (in dev mode; keep `--scale worker=N` at the number of workers you run), then send a test email:

   ```bash
   docker compose -f docker-compose.yml -f docker-compose.dev.yml up -d --no-deps --force-recreate --scale worker=1 worker
   docker compose exec worker python -m app.mailer
   ```

On the server the deploy writes the same settings from GitHub: the variables `ALERT_EMAIL_TO`
and `GMAIL_SENDER` and the secret `GMAIL_SERVICE_ACCOUNT_JSON` (`make github-secrets` sets them
from `.env` and the key file). Worker log lines `email sent` / `email not sent` show the result.

## Keycloak on the server

Keycloak runs as its own container. nginx sends `https://<AUTH_DOMAIN>` to it. It keeps
everything (users, passwords, roles, realm settings) in its own `keycloak` database, which
sits in the same Postgres container and volume as `lens`. On the first start it imports
`keycloak/realm-lens.json` and creates the admin user from `KEYCLOAK_ADMIN_*`. After that the
database is the only copy, so it is in the nightly backup together with `lens`. Its admin
console is only reachable through the SSH tunnel (**Security → Keycloak admin console**).

## Moving to another domain

The domains come from the GitHub variables `APP_DOMAIN` and `AUTH_DOMAIN`. To move, in order:

1. DNS: A records for the new site and auth names → the server's Elastic IP. Wait until they resolve.
2. On the server, one certificate for new and old names (it is stored under the first name,
   which must be the new `APP_DOMAIN`):
   `make cert-add DOMAINS="new.example new-auth.example old.example old-auth.example"`
3. On the server, let Keycloak accept sign-ins from both sites (asks for the Keycloak admin
   login, like `make keycloak-security`):
   `make keycloak-urls DOMAINS="new.example old.example"`
4. GitHub variables: new `APP_DOMAIN` and `AUTH_DOMAIN`, and `OLD_DOMAINS` = the old names
   (space separated). nginx then sends the old names to the new ones with a 301.
5. Release. The frontend is rebuilt with the new Keycloak address and Keycloak restarts with its
   new hostname; everyone signs in once more.
6. Update the two URLs in the Telegram/Drive script (see above).

Later, to drop the old names: `make keycloak-urls DOMAINS="new.example"`, clear `OLD_DOMAINS`,
and run `make cert-add` again with only the new names, so renewal does not fail on old names
that no longer point here.

## Login pages (Keycloak theme)

The sign-in pages use the `lens` Keycloak theme in `keycloak/themes/lens`: the Lens look
(Vuetify, the same colours, fonts and logo as the site) on a card over Michelangelo's
*The Creation of Adam* (public domain), placed so the two hands stay in view. Started from
[tharinduRE/keycloak-custom-theme](https://github.com/tharinduRE/keycloak-custom-theme) (MIT).

- Sign in, forgot password and update password are drawn with Vuetify by a small Vue app in
  `frontend/src/keycloak`. Every other Keycloak page (logout, errors, expired links) keeps its
  own form, shown in the same card.
- The templates (`*.ftl`) render plain HTML that also works without JavaScript; the app reads it
  and takes over. Texts come from Keycloak, so its translations still apply.
- After changing `frontend/src/keycloak`, run `make login-theme-build` and commit the result in
  `keycloak/themes/lens/login/resources/dist` (the server uses the files from git, no build there).
- Locally Keycloak runs in dev mode, so a page reload shows changes. On the server the deploy
  copies the theme and restarts Keycloak when it changed (a few seconds without sign-in).
- New installs get the theme from `realm-lens.json`; on existing ones the deploy sets it
  (`make keycloak-security`).
- The pages for setting up and entering an authenticator code use Keycloak's own forms inside
  the Lens card.
- Other picture: replace `keycloak/themes/lens/login/resources/img/background.jpg` and adjust
  `background-position` in `frontend/src/keycloak/login.css`.

### Account pages

The account pages (Account & security in the site's menu: personal info, password,
authenticator app, devices) use the same `lens` theme, in `keycloak/themes/lens/account`. They
are Keycloak's own account console (`keycloak.v3`) with only a stylesheet on top
(`resources/css/lens-account.css`: the site's fonts, colours and square corners, titles like the
site's), the Lens logo, and a small script that puts the name from `KEYCLOAK_APP_NAME` next to
it. Nothing to build; the console itself comes from Keycloak, so Keycloak upgrades keep working
(check the pages after one, in case PatternFly class names changed). Light or dark follows the
device setting, as the console does. Turned on like the login pages (`accountTheme`, set by
`make keycloak-security`; by hand: Realm settings → Themes → Account theme → `lens`).

## Backups

Every night `scripts/backup.sh` dumps both databases (`lens` and `keycloak`, one right after
the other) and the media volume, and uploads them to S3 as `lens/<time>/`. An S3 rule deletes
them after 14 days. The server writes to S3 through an IAM role on the instance, so no AWS keys
are stored on it. The role can't delete objects, so someone who breaks into the server can't
erase the backups. EBS snapshots of the whole disk are a second layer.

### One-time setup

**1. Bucket** (S3 → Create bucket, in the server's region): leave *Block all public access*
and the default encryption on. Under Management → *Create lifecycle rule*: prefix `lens/`,
*Expire current versions of objects* after 14 days.

**2. IAM role** (IAM → Roles → Create role → AWS service, EC2), with this inline policy
(replace `<bucket>`), then EC2 → the instance → Actions → Security → *Modify IAM role*:

```json
{
  "Version": "2012-10-17",
  "Statement": [
    { "Effect": "Allow", "Action": ["s3:PutObject", "s3:GetObject"], "Resource": "arn:aws:s3:::<bucket>/lens/*" },
    { "Effect": "Allow", "Action": "s3:ListBucket", "Resource": "arn:aws:s3:::<bucket>" }
  ]
}
```

**3. AWS CLI on the server, the bucket name, a first backup:**

```bash
sudo snap install aws-cli --classic                # on the server, as ubuntu
gh variable set BACKUP_S3_BUCKET --body <bucket>   # on the Mac, then redeploy the current tag
make backup && make backup-list                    # on the server, as deploy in /opt/lens
make restore BACKUP=<time from the list> ARGS=--check
```

`--check` restores into scratch databases, prints the numbers next to the live ones, and drops
them again. It changes nothing, so it's worth repeating now and then.

**4. Nightly**, via `crontab -e` as `deploy` (after the 03:00 certificate renewal):

```
30 3 * * * cd /opt/lens && scripts/backup.sh >> $HOME/lens-backup.log 2>&1
```

**5. EBS snapshots** (EC2 → Lifecycle Manager → Create policy → EBS snapshot policy): target
the server's volume by a tag (e.g. `Backup=lens`), daily, keep 7. They cover what the dumps
don't: certificates, `.env`, crontab.

### Restoring

```bash
make backup-list
make restore BACKUP=2026-12-03T0330Z
```

This replaces both databases and puts the media back. api, worker and keycloak are stopped
meanwhile; the worker finishes its current video first. Members keep their accounts as they
were at backup time.

## Moving the data to the server

The Mac analyses the existing library (about 1,200 videos); the server takes over afterwards and
only handles new videos. New uploads (the x-download-videos scripts) reach the server through
the Drive sync every `DRIVE_SYNC_MINUTES`, as long as their upload folder is inside
`DRIVE_ROOT_FOLDER_ID`, or straight away with the ingest call (see *Connecting the
Telegram/Drive script*).

What moves: the `lens` database (videos, series, transcripts, screenshots, music, tags, notes,
search index, job queue) and the media volume (thumbnails, screenshots, album covers). The
videos themselves stay in Drive. Keycloak users are not copied: create them again on the server.
Notes and tags made locally keep their author's name, but only an admin can remove them there.

**1. Keep the server from analysing the library itself.** Before the first release, turn its
Drive sync off, so it doesn't add and queue all videos a second time (and pay Gemini twice):

```bash
gh variable set DRIVE_SYNC_MINUTES --body 0
make release VERSION=v1.0.0          # first deploy: creates the empty database and volumes
```

**2. On the Mac**, once `make status` shows nothing left (or earlier: whatever is still queued
continues on the server). Stop the worker first, so the export has everything and the Mac doesn't
keep analysing videos the server will also take:

```bash
make worker-stop                     # finishes the current video, then stops processing and Drive syncs
make export-data                     # backups/lens.dump and backups/media.tar; wait until it prints both sizes
rsync -av --progress --chmod=Da+rx,Fa+r backups/ <ssh-host>:/tmp/lens-import/
```

`<ssh-host>` is how you normally SSH into the server: the `Host` alias from `~/.ssh/config` that
picks the right key (`ubuntu@<domain>` alone gives *Permission denied (publickey)*). `--chmod`
makes the files readable for the `deploy` user. Use a folder that doesn't exist on the server
yet: if another user created it, rsync reports `mkstemp … Permission denied` and saves nothing.
rsync should list both files without errors.

**3. On the server**, after the release's deploy has finished, as `deploy` (`sudo -iu deploy`):

```bash
ls -lh /tmp/lens-import/             # both files, the same sizes as on the Mac
cd /opt/lens && mkdir -p backups && cp /tmp/lens-import/* backups/
make import-data                     # stops api/worker, restores, starts them again
make status                          # same numbers as on the Mac
rm -r backups && exit
sudo rm -rf /tmp/lens-import         # back as ubuntu
```

**4. Turn the server's Drive sync on** and redeploy the same tag (Actions → Deploy → *Run
workflow*, tag `v1.0.0`):

```bash
gh variable set DRIVE_SYNC_MINUTES --body 30
```

From then on leave the Mac's worker stopped (`make worker-stop`), or both machines analyse
every new video. The local stack can keep running for development.

## CI/CD (GitHub Actions)

GitHub's counterpart of Bitbucket Pipelines: the workflows live in `.github/workflows/`.

| Workflow | When | What |
|---|---|---|
| `ci.yml` | every push to a branch, every pull request | backend tests (pytest), frontend type-check and build |
| `deploy.yml` | a pushed version tag (`v*`) on `main` | tests → build the backend and web images (tagged with the version) → push them to `ghcr.io` → deploy |

**Releasing** — pushing the tag is the approval; merging to `main` alone deploys nothing:

```bash
make release VERSION=v1.0.0      # on main: git tag -a v1.0.0 && git push origin v1.0.0
```

Tests and image builds run on GitHub's runners. The deploy job runs on the server itself, on a
self-hosted runner: it connects out to GitHub and waits for jobs, so the server needs no SSH
access from GitHub (whose runners use thousands of changing addresses). The deploy job:
1. checks the tag is on `main`;
2. writes the server's `/opt/lens/.env` and the service account keys in `secrets/` from the
   repository secrets and variables (the previous `.env` is kept as `.env.previous`);
3. copies `docker-compose.yml` and the config files to `/opt/lens`;
4. writes the image version to `/opt/lens/deploy.env`, pulls the images and restarts the stack.
   The api applies database migrations when it starts; the worker finishes its current video
   first (up to 10 minutes);
5. checks `https://<APP_DOMAIN>/api/health`.

**Roll back or redeploy:** Actions → Deploy → *Run workflow*, with an earlier tag (its images are
still in ghcr.io). Redeploying the current tag also puts changed secrets on the server. After
recreating the api by hand on the server (`docker compose up -d` after a change), also run `docker compose restart nginx`: nginx keeps
the old api address and answers 502 until it is restarted (the deploy does this itself).

### One-time setup

On a private repository on GitHub Free there are no environments or required reviewers, so
everything is a *repository* secret or variable (Settings → Secrets and variables → Actions).

**1. The `deploy` user**: see step 3 of *Deploying to the EC2 server*.

**2. The runner on the server.** In GitHub: the repository → Settings → Actions → Runners →
*New self-hosted runner* → Linux, x64. Keep that page open: it shows the download commands and
a registration token (valid for an hour). On the server, as `deploy`:

```bash
sudo -iu deploy
# the "Download" commands from the GitHub page, from the home folder: they create
# ~/actions-runner themselves (mkdir actions-runner && cd actions-runner, curl …, tar xzf …), then:
./config.sh --url https://github.com/<owner>/lens --token <token from the page> \
  --name lens-ec2 --labels lens --unattended
exit
```

Back as `ubuntu`, run it as a service that starts with the server:

```bash
cd /home/deploy/actions-runner && sudo ./svc.sh install deploy && sudo ./svc.sh start
sudo ./svc.sh status
```

The runner shows as *Idle* under Settings → Actions → Runners. It runs only jobs that ask for
the `lens` label (the deploy job). It is safe on a private repository with no outside
contributors: never use a self-hosted runner on a public one, where pull requests from forks
could run code on it. It updates itself; its logs are in `/home/deploy/actions-runner/_diag`.

**3. Log in the GitHub CLI** with your personal account: `brew install gh && gh auth login`.

**4. The app configuration**, copied from your `.env` and the keys in `secrets/`
(use a separate file if production values differ, e.g. `make github-secrets ENV_FILE=.env.production`):

```bash
make github-secrets
```

| Kind | Names |
|---|---|
| Secrets | `POSTGRES_PASSWORD`, `KEYCLOAK_DB_PASSWORD`, `KEYCLOAK_ADMIN_PASSWORD`, `LENS_INGEST_CLIENT_SECRET`, `URL_SIGNING_SECRET`, `GEMINI_API_KEY`, `GOOGLE_DRIVE_API_KEY`, `ACOUSTID_API_KEY`, `DRIVE_SERVICE_ACCOUNT_JSON`, `GMAIL_SERVICE_ACCOUNT_JSON` |
| Variables | `APP_NAME`, `KEYCLOAK_APP_NAME`, `APP_DOMAIN`, `AUTH_DOMAIN`, `POSTGRES_USER`, `KEYCLOAK_ADMIN_USER`, `GEMINI_MODEL`, `GEMINI_TRANSLATE_MODEL`, `DUB_ENGINE`, `DUB_GOOGLE_VOICE`, `SPEECH_FALLBACK`, `DRIVE_ROOT_FOLDER_ID`, `DRIVE_SYNC_MINUTES`, `BACKUP_S3_BUCKET`, `ALERT_EMAIL_TO`, `GMAIL_SENDER` |

`ALERT_EMAIL_TO`, `GMAIL_SENDER` and `GMAIL_SERVICE_ACCOUNT_JSON` are optional; see
[Email alerts](#email-alerts). `GEMINI_TRANSLATE_MODEL` (optional, default `gemini-3.5-flash`) is the model for translations: Flash-Lite, the default for
everything else, makes more translation slips. `KEYCLOAK_APP_NAME` (optional) is the name on the login pages; without it they show
`APP_NAME`. `OLD_DOMAINS` (optional) lists previous domain names that nginx
forwards to the current ones; see [Moving to another domain](#moving-to-another-domain).
`KEYCLOAK_ADMIN_USER` / `KEYCLOAK_ADMIN_PASSWORD` only create Keycloak's first admin; after
that the admin is managed in Keycloak itself.

The database passwords only take effect when the database is first created; changing them
later also needs an `ALTER USER` in Postgres.

Images are pushed with the workflow's own token, so no personal access token is needed; the
server logs in to ghcr.io with that token only for the duration of a deploy.
