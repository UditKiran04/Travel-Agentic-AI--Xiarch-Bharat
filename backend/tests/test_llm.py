import asyncio
import sys
from types import SimpleNamespace

import httpx
import pytest

from app.config import Settings
from app.llm import create_chat_model
from app.main import create_app


def test_vertex_key_required_before_sdk_import():
    with pytest.raises(ValueError, match="VERTEX_API_KEY"):
        create_chat_model(Settings(vertex_api_key=""))


def test_vertex_backend_is_explicit_and_does_not_use_ambient_developer_key(monkeypatch):
    monkeypatch.setenv("GOOGLE_GENAI_USE_VERTEXAI", "false")
    monkeypatch.setenv("GOOGLE_API_KEY", "unrelated-developer-key")
    monkeypatch.setitem(sys.modules, "langchain_google_genai", SimpleNamespace(ChatGoogleGenerativeAI=lambda **options: options))
    options = create_chat_model(Settings(model="google_genai:gemini-3.5-flash", vertex_api_key="vertex-test-key", google_cloud_project=""))
    assert options["vertexai"] is True
    assert options["api_key"] == "vertex-test-key"
    assert options["model"] == "gemini-3.5-flash"
    assert options["max_retries"] == 1
    assert "project" not in options


def test_project_scoped_vertex_key_configuration(monkeypatch):
    monkeypatch.setitem(sys.modules, "langchain_google_genai", SimpleNamespace(ChatGoogleGenerativeAI=lambda **options: options))
    options = create_chat_model(Settings(model="google_genai:gemini-3.5-flash", vertex_api_key="vertex-test-key", google_cloud_project="travel-project", google_cloud_location="global"))
    assert options["project"] == "travel-project"
    assert options["location"] == "global"
    assert options["vertexai"] is True


def test_vertex_key_is_redacted_and_excluded_from_serialization():
    settings = Settings(vertex_api_key="vertex-private-value")
    assert "vertex-private-value" not in str(settings)
    assert "vertex-private-value" not in settings.model_dump_json()
    assert "vertex_api_key" not in settings.model_dump()


def test_readiness_checks_vertex_key_and_never_returns_it(tmp_path, monkeypatch):
    monkeypatch.setattr("app.main.importlib.util.find_spec", lambda name: object())
    mcp = tmp_path / "mcp.json"
    mcp.write_text("{}")

    async def scenario():
        for key, ready in [("", False), ("vertex-private-value", True)]:
            app = create_app(Settings(database_path=tmp_path / "trips.sqlite", mcp_config_path=mcp,
                                      vertex_api_key=key, google_maps_browser_key="browser-key"))
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
                response = await client.get("/api/config")
                assert response.json()["live_available"] is ready
                assert "vertex-private-value" not in response.text
                assert "vertex_api_key" not in response.json()
    asyncio.run(scenario())
