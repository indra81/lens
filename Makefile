# Lens — common commands. Run `make` to list them.
#
# Local (Mac):  make up, make frontend, make down
# EC2 server:   make prod-up, make prod-logs, make prod-down

DEV     := docker compose -f docker-compose.yml -f docker-compose.dev.yml
# On the server, deploy.env (written by the GitHub Actions deploy) pins the image version.
PROD    := docker compose $(if $(wildcard deploy.env),--env-file .env --env-file deploy.env)
SERVICES := db keycloak api worker

.DEFAULT_GOAL := help
.PHONY: keycloak-security elements import-dates related-words help up down restart logs ps frontend frontend-install test psql migrate shell \
        prod-up prod-down prod-logs prod-ps release github-secrets backup backup-list restore export-data import-data cert renew backfill-dry backfill ingest worker-stop worker-start duplicates status login-theme-build login-theme-use cert-add keycloak-urls

help: ## List the commands
	@grep -E '^[a-zA-Z_-]+:.*## ' $(MAKEFILE_LIST) | awk 'BEGIN {FS = ":.*## "} {printf "  \033[36m%-17s\033[0m %s\n", $$1, $$2}'

# ── Local development ────────────────────────────────────────────────────────

up: ## Start db, Keycloak, api and worker locally (rebuilds images)
	$(DEV) up -d --build $(SERVICES)
	@echo "API: http://localhost:8000/api/docs  Keycloak: http://localhost:8180  Frontend: make frontend"

down: ## Stop the local stack (data is kept)
	$(DEV) down

restart: ## Recreate api and worker so they pick up .env changes (also starts a stopped worker)
	$(DEV) up -d --no-deps --force-recreate api worker

status: ## Processing progress: done, left, speed, current video, failures
	@docker compose exec api python -m app.cli status

reprocess: ## Queue videos that haven't had the AI analysis yet [ARGS=--all: every video; ARGS=--with-music: videos with songs]
	@docker compose exec api python -m app.cli reprocess $(ARGS)

retag: ## Summary and tags again for every analysed video, from stored data (no downloads; ~$0.004 each)
	@docker compose exec api python -m app.cli retag

import-dates: ## Upload dates from the channel's list: FILE=dates.txt (or .docx) [ARGS=--apply to store]
	@test -f "$(FILE)" || { echo 'Usage: make import-dates FILE=<list>.txt [ARGS=--apply]'; exit 1; }
	@docker compose exec -T api python -m app.cli import-dates $(ARGS) < "$(FILE)"

related-words: ## Search words for topics not done yet ("spaceships" finds UFO) [ARGS=--again: all]
	@docker compose exec api python -m app.cli related-words $(ARGS)

elements: ## Visible elements in frames of analysed videos [ARGS=--limit 3, or --video <id>]
	@docker compose exec api python -m app.cli elements $(ARGS)

geocode: ## Map coordinates for place and landmark topics not looked up yet [ARGS=--again: all again]
	@docker compose exec api python -m app.cli geocode $(ARGS)

dynasty-tags: ## List existing tags that are dynasties [ARGS=--apply to re-file them]
	@docker compose exec api python -m app.cli dynasty-tags $(ARGS)

login-theme-build: ## Build the Keycloak login pages (frontend/src/keycloak -> keycloak/themes/lens); commit the result
	cd frontend && npm run build:keycloak

keycloak-security: ## Keycloak: admin console via tunnel only, password policy, brute-force limits, 2FA for admins, login and account theme
	scripts/keycloak-security.sh

login-theme-use: keycloak-security ## Keycloak: show the Lens login pages (part of keycloak-security)

worker-stop: ## Pause video processing and Drive syncs (finishes the current video first)
	docker compose stop -t 600 worker

worker-start: ## Resume video processing and Drive syncs
	docker compose start worker

logs: ## Follow api and worker logs
	$(DEV) logs -f api worker

ps: ## Show local container status
	$(DEV) ps

frontend-install: ## Install frontend packages
	cd frontend && npm install

frontend: ## Run the Vue dev server on http://localhost:5173
	cd frontend && npm run dev

test: ## Run the backend unit tests
	cd backend && [ -d .venv ] || python3 -m venv .venv
	cd backend && .venv/bin/pip install -q -r requirements-dev.txt && .venv/bin/pytest

psql: ## Open a psql shell on the lens database
	$(DEV) exec db sh -c 'psql -U "$$POSTGRES_USER" -d lens'

migrate: ## Apply database migrations
	$(DEV) exec api alembic upgrade head

shell: ## Open a shell in the api container
	$(DEV) exec api bash

ingest: ## Add one Drive video locally (ID=<drive file id> [TITLE="..."])
	@[ -n "$(ID)" ] || (echo 'Usage: make ingest ID=<drive file id> [TITLE="..."]' && exit 1)
	@set -a && . ./.env && set +a && \
	TOKEN=$$(curl -sf -d grant_type=client_credentials -d client_id=lens-ingest \
	  --data-urlencode "client_secret=$$LENS_INGEST_CLIENT_SECRET" \
	  http://localhost:8180/realms/lens/protocol/openid-connect/token \
	  | python3 -c 'import sys,json; print(json.load(sys.stdin)["access_token"])') && \
	BODY=$$(ID='$(ID)' TITLE='$(TITLE)' python3 -c 'import os,json; print(json.dumps({"drive_file_id": os.environ["ID"], "title": os.environ["TITLE"] or None}))') && \
	curl -sS -X POST http://localhost:8000/api/ingest -H "Authorization: Bearer $$TOKEN" \
	  -H 'Content-Type: application/json' -d "$$BODY" && echo

# ── EC2 server ───────────────────────────────────────────────────────────────

prod-up: ## Server: build and start everything, including nginx (needs certificates)
	$(PROD) up -d --build

prod-down: ## Server: stop everything
	$(PROD) down

prod-logs: ## Server: follow api, worker and nginx logs
	$(PROD) logs -f api worker nginx

prod-ps: ## Server: show container status
	$(PROD) ps

release: ## Deploy: tag main and push the tag, which starts the GitHub deploy (VERSION=v1.2.0)
	@test -n "$(VERSION)" || { echo "Usage: make release VERSION=v1.2.0"; exit 1; }
	@test "$$(git branch --show-current)" = main || { echo "Switch to main first"; exit 1; }
	git pull --ff-only
	git tag -a "$(VERSION)" -m "Release $(VERSION)"
	git push origin "$(VERSION)"

github-secrets: ## Copy .env and the Drive key into the GitHub secrets/variables [ENV_FILE=.env]
	scripts/github-secrets.sh $(ENV_FILE)

backup: ## Server: dump both databases and the media to S3 (BACKUP_S3_BUCKET; cron runs this nightly)
	scripts/backup.sh $(ARGS)

backup-list: ## Server: list the backups in S3
	@aws s3 ls "s3://$$(sed -n 's/^BACKUP_S3_BUCKET=//p' .env)/lens/"

restore: ## Server: restore a backup (BACKUP=<time or folder>) [ARGS=--check to only test it]
	@test -n "$(BACKUP)" || { echo "Usage: make restore BACKUP=2026-12-03T0330Z [ARGS=--check]"; exit 1; }
	scripts/restore.sh "$(BACKUP)" $(ARGS)

# Moving the analysed library from the Mac to the server (README: "Moving the data to the server").
# Only the lens database and media (thumbnails, screenshots, covers); Keycloak users are not copied.
export-data: ## Mac: write the lens database and media to backups/ (run make worker-stop first)
	@mkdir -p backups
	docker compose exec -T db sh -c 'pg_dump -U "$$POSTGRES_USER" -d lens -Fc' > backups/lens.dump
	docker compose exec -T api tar -C /data/media -cf - . > backups/media.tar
	@ls -lh backups/lens.dump backups/media.tar

import-data: ## Server: replace the lens database and media with backups/ from export-data
	@test -f backups/lens.dump && test -f backups/media.tar || { echo "Copy backups/lens.dump and backups/media.tar here first"; exit 1; }
	$(PROD) stop -t 600 worker
	$(PROD) stop api
	$(PROD) exec -T db sh -c 'pg_restore -U "$$POSTGRES_USER" -d lens --clean --if-exists --no-owner --exit-on-error' < backups/lens.dump
	@# A video that was being processed during the export starts again on the server.
	$(PROD) exec -T db sh -c 'psql -U "$$POSTGRES_USER" -d lens -c "UPDATE jobs SET status = '"'"'queued'"'"', locked_at = NULL, locked_by = NULL WHERE status = '"'"'running'"'"'"'
	$(PROD) run --rm --no-deps -T --user root api tar -C /data/media -xf - < backups/media.tar
	$(PROD) start api worker

# The domains from .env (APP_DOMAIN, AUTH_DOMAIN), for the certificate commands.
ENV_DOMAINS = $(shell sed -nE 's/^(APP|AUTH)_DOMAIN=//p' .env 2>/dev/null)

cert: ## Server: first-time TLS certificate for the .env domains (port 80 must be free; EMAIL=you@example.com)
	@[ -n "$(EMAIL)" ] || (echo "Usage: make cert EMAIL=you@example.com" && exit 1)
	docker run --rm -p 80:80 -v "$(CURDIR)/certbot/conf:/etc/letsencrypt" certbot/certbot:v3.0.1 \
	  certonly --standalone $(foreach d,$(ENV_DOMAINS),-d $(d)) \
	  --email "$(EMAIL)" --agree-tos --no-eff-email

cert-add: ## Server: certificate for other domains while the site keeps running (DOMAINS="site auth.site old...")
	@[ -n "$(DOMAINS)" ] || (echo 'Usage: make cert-add DOMAINS="example.com auth.example.com"' && exit 1)
	$(PROD) --profile certbot run --rm --entrypoint certbot certbot certonly --webroot -w /var/www/certbot \
	  --cert-name $(firstword $(DOMAINS)) $(foreach d,$(DOMAINS),-d $(d)) --non-interactive --agree-tos \
	  $(if $(EMAIL),--email "$(EMAIL)" --no-eff-email,--register-unsafely-without-email)

keycloak-urls: ## Server: web addresses Keycloak sends people back to (DOMAINS="new.site old.site")
	@[ -n "$(DOMAINS)" ] || (echo 'Usage: make keycloak-urls DOMAINS="example.com old.example.com"' && exit 1)
	scripts/keycloak-urls.sh $(DOMAINS)

renew: ## Server: renew certificates and reload nginx (used by cron)
	$(PROD) --profile certbot run --rm certbot && $(PROD) exec nginx nginx -s reload

# Backfill runs inside the api container, so it works locally and on the server.
# FOLDER is optional when DRIVE_ROOT_FOLDER_ID is set in .env. Sub folders become series.
backfill-dry: ## List the Drive videos (and series) that would be added [FOLDER=<id>]
	docker compose exec api python -m app.cli backfill $(if $(FOLDER),--folder-id "$(FOLDER)") --dry-run $(ARGS)

duplicates: ## List identical videos in a Drive folder, read-only [FOLDER=<id>]
	docker compose exec api python -m app.cli duplicates $(if $(FOLDER),--folder-id "$(FOLDER)")

backfill: ## Add and queue every Drive video, sub folders included [FOLDER=<id>]
	docker compose exec api python -m app.cli backfill $(if $(FOLDER),--folder-id "$(FOLDER)") $(ARGS)
