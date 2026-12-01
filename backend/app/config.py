from pathlib import Path
import os
from typing import Literal

from dotenv import load_dotenv
from pydantic import BaseModel, ConfigDict, Field, SecretStr


class Settings(BaseModel):
    model_config = ConfigDict(extra="ignore")

    model: str = "google_genai:gemini-3.5-flash"
    vertex_api_key: SecretStr = Field(default=SecretStr(""), exclude=True, repr=False)
    google_cloud_project: str = ""
    google_cloud_location: str = "global"
    database_path: Path = Path("data/roam.sqlite")
    checkpoint_path: Path = Path("data/checkpoints.sqlite")
    mcp_config_path: Path = Path("mcp.json")
    tool_timeout_seconds: float = 15
    max_tool_calls: int = 24
    max_run_seconds: float = 120
    frontend_origin: str = "http://localhost:5173"
    google_maps_browser_key: str = ""
    demo_enabled: bool = True
    agent_strategy: Literal["specialists", "single"] = "specialists"

    def __init__(self, **values):
        load_dotenv()
        environment = {key: os.environ[key.upper()] for key in type(self).model_fields if key.upper() in os.environ}
        super().__init__(**{**environment, **values})


settings = Settings()
