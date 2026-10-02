"""Application configuration.

All values are sourced from environment variables (or a local .env file during development).
See .env.example for the full list and where to obtain each one.
"""

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    steam_api_key: str
    app_base_url: str = "http://localhost:8000"
    session_secret_key: str
    # Swap for a postgresql+psycopg://... URL later; nothing else needs to change since all DB access goes through SQLAlchemy.
    database_url: str = "sqlite:///./gamepicker.db"

    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8")


settings = Settings() # type: ignore[call-arg]
