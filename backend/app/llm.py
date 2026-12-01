from app.config import Settings


def create_chat_model(settings: Settings):
    key = settings.vertex_api_key.get_secret_value().strip()
    if not key:
        raise ValueError("Set VERTEX_API_KEY in .env to use Gemini through Vertex AI.")
    model = settings.model.removeprefix("google_genai:")
    if not model.startswith("gemini-"):
        raise ValueError("MODEL must be a Gemini model, such as google_genai:gemini-3.5-flash.")

    from langchain_google_genai import ChatGoogleGenerativeAI

    options = {
        "model": model, "api_key": key, "vertexai": True,
        "timeout": settings.tool_timeout_seconds, "max_retries": 1,
    }
    # Express-mode keys need no project; project-scoped keys can specify their routing explicitly.
    if settings.google_cloud_project:
        options.update(project=settings.google_cloud_project, location=settings.google_cloud_location)
    return ChatGoogleGenerativeAI(**options)
