# KnowFlow MCP server

Lets MCP-compatible AI apps (Claude Code, Claude Desktop, Cursor) search and read your KnowFlow knowledge base, create notes, and run the research agent.

It is a thin client of the KnowFlow REST API. It logs in as you, so every permission check of the API still applies. It runs locally over stdio and never touches the database directly.

## Tools

| Tool | What it does |
|---|---|
| `list_workspaces` | Lists your workspaces and their ids |
| `search_documents` | Searches indexed documents (hybrid search + rerank) |
| `search_workspace` | Searches documents and notes together |
| `get_document` | Reads a document in order, 10 parts at a time |
| `create_note` | Creates a note |
| `update_note` | Replaces a note's title or content |
| `generate_report` | Runs the research agent and returns the report (slow, costs money) |

## Setup

Requires Python 3.11+ and a running KnowFlow backend.

```bash
cd mcp-server
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env   # then fill in your own values
```

`.env` is git-ignored. Never commit it.

| Variable | Meaning |
|---|---|
| `KNOWFLOW_API_URL` | Backend URL, e.g. `http://localhost:8000` |
| `KNOWFLOW_EMAIL` / `KNOWFLOW_PASSWORD` | Your KnowFlow login |
| `KNOWFLOW_LOGIN_PATH` | Defaults to `/auth/login` |
| `KNOWFLOW_DEFAULT_WORKSPACE_ID` | Optional default workspace |

## Try it

```bash
npx @modelcontextprotocol/inspector .venv/bin/python server.py
```

Connect, open Tools, and run `list_workspaces`.

## Use it from Claude Code

```bash
claude mcp add knowflow --scope user -- "/absolute/path/to/mcp-server/.venv/bin/python" "/absolute/path/to/mcp-server/server.py"
```

Then ask: "Use KnowFlow to find what the roadmap says about the agent phase."

## Security notes

- Credentials stay in the local `.env`. A revocable API-token system would be the next step before running this remotely.
- Document text is passed to the connected AI model, so documents are treated as untrusted data. Keep the client's tool-approval prompts on, especially for `create_note`, `update_note` and `generate_report`.