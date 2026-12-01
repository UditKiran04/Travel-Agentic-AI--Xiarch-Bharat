# Roam travel assistant

Local travel planning workspace using Python Deep Agents, MCP tools, and React.
The default demo uses labelled Jaipur fixtures. All bookings are simulated.

## Development

```sh
cp .env.example .env
uv sync
uv run uvicorn app.main:app --app-dir backend --reload
```

In another terminal:

```sh
cd frontend
npm install
npm run dev
```

Implementation and provider setup documentation will be added with the completed features.
