from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    database_url: str = "postgresql+psycopg://lens:lens@localhost:5432/lens"

    # Keycloak: tokens carry the public issuer URL; keys are fetched over the internal network.
    keycloak_issuer: str = "https://auth.aporrhetaesoterika.xyz/realms/lens"
    keycloak_jwks_url: str = "http://keycloak:8080/realms/lens/protocol/openid-connect/certs"
    allowed_clients: tuple[str, ...] = ("lens-web", "lens-ingest")

    public_base_url: str = "https://aporrhetaesoterika.xyz"
    url_signing_secret: str = "dev-only-change-me"
    signed_url_ttl_s: int = 6 * 3600          # screenshots
    stream_url_ttl_s: int = 3600              # video links; the player asks for a new one when it expires

    # Drive sign-in: the service account key file is used when it exists, else the API key.
    google_service_account_file: str = "/secrets/drive-service-account.json"
    google_drive_api_key: str = ""
    # The Drive folder holding all videos; each sub folder is a series.
    drive_root_folder_id: str = ""
    # How often the worker re-reads the Drive folders (new videos, videos moved into a series).
    # 0 turns it off.
    drive_sync_minutes: int = 30

    gemini_api_key: str = ""
    gemini_model: str = "gemini-3.5-flash-lite"
    # Translations: the full Flash model. Flash-Lite turned statements into questions and once
    # translated "atone" as "kissed"; Flash costs ~4x as much, still ~$0.14 for a 76-minute video.
    gemini_translate_model: str = "gemini-3.5-flash"
    # Dub voices (worker/voices.py): "google" (Chirp 3 HD, falls back to Piper) or "piper".
    dub_engine: str = "google"
    dub_google_voice: str = "Charon"  # the Chirp 3 HD voice to prefer, where a language has it
    # Speech Gemini refuses to transcribe (worker/speech.py): "google" (Speech-to-Text) or "off".
    speech_fallback: str = "google"
    speech_location: str = "us"  # Chirp 3 runs in the us and eu regions
    app_name: str = "Lens"
    # Optional, free at https://acoustid.org/new-application: names the music in videos.
    acoustid_api_key: str = ""

    # Email alerts (Gemini credits used up), sent with the Gmail API as GMAIL_SENDER, a Workspace
    # user the service account may act as (domain-wide delegation, gmail.send scope).
    alert_email_to: str = ""
    gmail_sender: str = ""
    gmail_service_account_file: str = "/secrets/gmail-service-account.json"

    media_dir: str = "/data/media"
    work_dir: str = "/data/work"
    # In production nginx serves screenshots via X-Accel-Redirect; in dev the API serves them.
    media_via_nginx: bool = True

    # New translations started per 24 hours (each costs Gemini credits). Saved ones are free.
    translations_per_member_per_day: int = 10
    translations_per_day: int = 40
    # New dubs started per 24 hours (each takes the worker a few minutes of CPU). Saved ones are free.
    dubs_per_member_per_day: int = 5
    dubs_per_day: int = 20
    # Searches by meaning per member per minute (each one runs the local embedding model).
    semantic_searches_per_minute: int = 20
    # The API's own documentation pages (/api/docs); on in local development only.
    api_docs: bool = False


settings = Settings()
