from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    database_url: str = "postgresql+psycopg://lens:lens@localhost:5432/lens"

    # Keycloak: tokens carry the public issuer URL; keys are fetched over the internal network.
    keycloak_issuer: str = "https://auth.missiv.online/realms/lens"
    keycloak_jwks_url: str = "http://keycloak:8080/realms/lens/protocol/openid-connect/certs"
    allowed_clients: tuple[str, ...] = ("lens-web", "lens-ingest")

    public_base_url: str = "https://lens.missiv.online"
    url_signing_secret: str = "dev-only-change-me"
    signed_url_ttl_s: int = 6 * 3600

    google_drive_api_key: str = ""

    gemini_api_key: str = ""
    gemini_model: str = "gemini-2.5-flash-lite"

    media_dir: str = "/data/media"
    work_dir: str = "/data/work"
    # In production nginx serves screenshots via X-Accel-Redirect; in dev the API serves them.
    media_via_nginx: bool = True


settings = Settings()
