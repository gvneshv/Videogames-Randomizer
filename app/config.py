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
    # Shown in the header, page titles and footer.
    # The project is not allowed to use Valve's trademark in its name, so the final name is still open;
    # changing it is a one-line (or one env var) edit, nothing else hard-codes it.
    site_name: str = "Videogames Randomizer"
    # Minimum time between two "Fetch my games" calls to Steam for the same user.
    # Re-fetching only matters right after buying something, so 10 minutes costs users nothing but caps what one person (or a script pressing the button) can make us do.
    sync_cooldown_seconds: int = 600
    # How many library syncs one worker process runs at the same time; further requests are told to retry shortly instead of queueing.
    # The limit is per process (see docs/ARCHITECTURE.md, "Per-process state").
    max_concurrent_syncs: int = 4

    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8")


# Required fields (steam_api_key, session_secret_key) are filled from the environment / .env at runtime, which static type checkers can't see - hence the ignore.
# Missing values still fail loudly at startup.
settings = Settings()  # type: ignore[call-arg]