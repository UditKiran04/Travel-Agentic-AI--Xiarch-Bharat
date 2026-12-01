from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    model: str = "openai:gpt-4.1-mini"
    database_path: Path = Path("data/roam.sqlite")
    checkpoint_path: Path = Path("data/checkpoints.sqlite")
    mcp_config_path: Path = Path("mcp.json")
    tool_timeout_seconds: float = 15
    max_tool_calls: int = 24
    max_run_seconds: float = 120
    frontend_origin: str = "http://localhost:5173"
    google_maps_browser_key: str = ""
    demo_enabled: bool = True


settings = Settings()
