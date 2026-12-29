"""KnowFlow MCP server: lets any MCP-compatible AI app use your knowledge base.

It is a thin client of the KnowFlow REST API, logged in as you, so every
permission check of the API still applies. It runs locally over stdio.
Never print to stdout here: stdout carries the protocol.
"""
from __future__ import annotations

import asyncio
import os
import time
from pathlib import Path

import httpx
from dotenv import load_dotenv
from mcp.server import MCPServer

load_dotenv(Path(__file__).parent / ".env")


def _required(name: str) -> str:
    value = os.getenv(name)
    if not value:
        raise SystemExit(f"Missing {name}. Copy .env.example to .env and fill it in.")
    return value


API_URL = _required("KNOWFLOW_API_URL").rstrip("/")
EMAIL = _required("KNOWFLOW_EMAIL")
PASSWORD = _required("KNOWFLOW_PASSWORD")
LOGIN_PATH = os.getenv("KNOWFLOW_LOGIN_PATH", "/auth/login")
DEFAULT_WORKSPACE = os.getenv("KNOWFLOW_DEFAULT_WORKSPACE_ID") or None

mcp = MCPServer("knowflow")

_client = httpx.AsyncClient(base_url=API_URL, timeout=90)
_token: str | None = None


async def _login() -> None:
    global _token
    resp = await _client.post(LOGIN_PATH, json={"email": EMAIL, "password": PASSWORD})
    if resp.status_code >= 400:
        raise ValueError("KnowFlow login failed. Check KNOWFLOW_EMAIL and KNOWFLOW_PASSWORD.")
    _token = resp.json()["access_token"]


async def _request(method: str, path: str, **kwargs):
    if _token is None:
        await _login()
    resp = None
    for attempt in (1, 2):
        resp = await _client.request(
            method, path, headers={"Authorization": f"Bearer {_token}"}, **kwargs
        )
        if resp.status_code == 401 and attempt == 1:
            await _login()  # token expired: log in again once
            continue
        break
    if resp.status_code >= 400:
        try:
            detail = resp.json().get("detail", resp.text)
        except ValueError:
            detail = resp.text
        raise ValueError(f"KnowFlow error {resp.status_code}: {detail}")
    return resp.json() if resp.content else None


def _ws(workspace_id: str | None) -> str:
    ws = workspace_id or DEFAULT_WORKSPACE
    if not ws:
        raise ValueError("Specify workspace_id. Use list_workspaces to find it.")
    return ws


@mcp.tool()
async def list_workspaces() -> str:
    """List the user's KnowFlow workspaces with their ids."""
    workspaces = await _request("GET", "/workspaces")
    if not workspaces:
        return "No workspaces found."
    return "\n".join(f"- {w['name']} (id: {w['id']})" for w in workspaces)


@mcp.tool()
async def search_documents(
    query: str,
    workspace_id: str | None = None,
    document_id: str | None = None,
    collection_id: str | None = None,
) -> str:
    """Search the user's indexed documents for passages relevant to a query.
    Optionally limit to one document or one collection. Returns passages with document names and ids."""
    body = {"query": query, "document_id": document_id, "collection_id": collection_id}
    data = await _request("POST", f"/workspaces/{_ws(workspace_id)}/knowledge/search", json=body)
    return data["text"]


@mcp.tool()
async def search_workspace(query: str, workspace_id: str | None = None) -> str:
    """Search everything in a workspace: all indexed documents and the user's notes."""
    body = {"query": query, "include_notes": True}
    data = await _request("POST", f"/workspaces/{_ws(workspace_id)}/knowledge/search", json=body)
    return data["text"]


@mcp.tool()
async def get_document(document_id: str, from_part: int = 0, workspace_id: str | None = None) -> str:
    """Read a document in order, 10 parts at a time. Use from_part (starting at 0) to continue."""
    data = await _request(
        "GET",
        f"/workspaces/{_ws(workspace_id)}/knowledge/documents/{document_id}",
        params={"from_part": from_part},
    )
    return data["text"]


@mcp.tool()
async def create_note(title: str, content: str, workspace_id: str | None = None) -> str:
    """Create a note in a workspace. The content is plain text or markdown."""
    note = await _request(
        "POST", f"/workspaces/{_ws(workspace_id)}/notes", json={"title": title, "content": content}
    )
    return f"Created note '{note['title']}' (id: {note['id']})."


@mcp.tool()
async def update_note(
    note_id: str,
    title: str | None = None,
    content: str | None = None,
    workspace_id: str | None = None,
) -> str:
    """Update a note's title and/or content. Content replaces the existing content entirely."""
    body = {k: v for k, v in {"title": title, "content": content}.items() if v is not None}
    if not body:
        raise ValueError("Provide a new title or new content.")
    note = await _request("PUT", f"/workspaces/{_ws(workspace_id)}/notes/{note_id}", json=body)
    return f"Updated note '{note['title']}' (id: {note['id']})."


@mcp.tool()
async def generate_report(task: str, workspace_id: str | None = None) -> str:
    """Run KnowFlow's research agent on a task and return the finished report (also saved as a note).
    Slow (about a minute) and costs money: use it only when the user asks for a report."""
    ws = _ws(workspace_id)
    started = await _request("POST", f"/workspaces/{ws}/agent/research", json={"task": task})
    deadline = time.monotonic() + 300
    while time.monotonic() < deadline:
        await asyncio.sleep(3)
        job = await _request("GET", f"/jobs/{started['job_id']}")
        if job["status"] == "done":
            note = await _request("GET", f"/workspaces/{ws}/notes/{job['result']['note_id']}")
            return f"Report saved as note {note['id']}.\n\n{note['content']}"
        if job["status"] == "failed":
            raise ValueError(job.get("error") or "The research failed.")
    raise ValueError("The research is still running. Check your KnowFlow notes in a few minutes.")


if __name__ == "__main__":
    mcp.run()  # stdio