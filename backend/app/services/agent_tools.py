from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.models.collection import Collection
from app.models.document import Document
from app.models.document_chunk import DocumentChunk
from app.models.note import Note
from app.repositories.document_chunk_repository import DocumentChunkRepository
from app.services.rag_pipeline import retrieve

PARTS_PER_READ = 10


class ToolError(Exception):
    """A problem the model can read and recover from (bad id, nothing found...)."""


@dataclass
class ToolContext:
    db: Session
    workspace_id: uuid.UUID
    user_id: uuid.UUID
    chunk_repo: DocumentChunkRepository
    embeddings: Any
    llm: Any
    created_note_id: str | None = None
    created_note_title: str | None = None


TOOLS = [
    {
        "name": "search_documents",
        "description": (
            "Search the user's indexed documents for passages relevant to a query. "
            "Optionally limit the search to one document or one collection. "
            "Returns passages with the document name and id."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "query": {"type": "string"},
                "document_id": {"type": "string", "description": "Optional: search inside this document only"},
                "collection_id": {"type": "string", "description": "Optional: search inside this collection only"},
            },
            "required": ["query"],
        },
    },
    {
        "name": "search_workspace",
        "description": (
            "Search everything in the workspace: all indexed documents and the user's notes. "
            "Use this first when you do not know where information lives."
        ),
        "input_schema": {
            "type": "object",
            "properties": {"query": {"type": "string"}},
            "required": ["query"],
        },
    },
    {
        "name": "get_document",
        "description": (
            "Read a document in order, 10 parts at a time. Use from_part (starting at 0) to "
            "continue. Use this when you need the full content, for example to list everything."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "document_id": {"type": "string"},
                "from_part": {"type": "integer", "minimum": 0},
            },
            "required": ["document_id"],
        },
    },
    {
        "name": "generate_summary",
        "description": "Get a short summary of one document (created if it does not exist yet).",
        "input_schema": {
            "type": "object",
            "properties": {"document_id": {"type": "string"}},
            "required": ["document_id"],
        },
    },
    {
        "name": "create_note",
        "description": (
            "Save the final research report as a note in the workspace. Call this exactly once, "
            "when the research is finished. The content is markdown."
        ),
        "input_schema": {
            "type": "object",
            "properties": {"title": {"type": "string"}, "content": {"type": "string"}},
            "required": ["title", "content"],
        },
    },
]
CREATE_NOTE_TOOL = TOOLS[-1]


def _trim(text: str) -> str:
    limit = settings.agent_tool_result_chars
    return text if len(text) <= limit else text[:limit] + "\n[...truncated]"


def _uuid(value: Any, label: str) -> uuid.UUID:
    try:
        return uuid.UUID(str(value))
    except ValueError:
        raise ToolError(f"{label} is not a valid id")


def _workspace_document(ctx: ToolContext, document_id: Any) -> Document:
    document = ctx.db.get(Document, _uuid(document_id, "document_id"))
    collection = ctx.db.get(Collection, document.collection_id) if document else None
    if document is None or collection is None or collection.workspace_id != ctx.workspace_id:
        raise ToolError("Document not found in this workspace")
    return document


def _search_passages(ctx, query, collection_id=None, document_id=None) -> str:
    cid = did = None
    if collection_id:
        cid = _uuid(collection_id, "collection_id")
        collection = ctx.db.get(Collection, cid)
        if collection is None or collection.workspace_id != ctx.workspace_id:
            raise ToolError("Collection not found in this workspace")
    if document_id:
        did = _workspace_document(ctx, document_id).id

    vector = ctx.embeddings.embed_query(query)
    retrieval = retrieve(
        workspace_id=ctx.workspace_id,
        search_query=query,
        query_vector=vector,
        chunk_repo=ctx.chunk_repo,
        embeddings=ctx.embeddings,
        collection_id=cid,
        document_id=did,
    )
    if retrieval.refused or not retrieval.results:
        return "No relevant passages found."

    parts = []
    for chunk, _distance in retrieval.results:
        document = ctx.db.get(Document, chunk.document_id)
        label = f"{document.name} | document_id={document.id}" if document else "unknown document"
        parts.append(f"[{label} | part {chunk.chunk_index}]\n{chunk.content}")
    return "\n\n---\n\n".join(parts)


def _search_documents(ctx, query, document_id=None, collection_id=None) -> str:
    return _search_passages(ctx, query, collection_id, document_id)


def _search_workspace(ctx, query) -> str:
    docs = _search_passages(ctx, query)
    term = query.replace("%", "").replace("_", " ").strip()
    notes = []
    if term:
        notes = ctx.db.execute(
            select(Note)
            .where(Note.workspace_id == ctx.workspace_id)
            .where(or_(Note.title.ilike(f"%{term}%"), Note.content.ilike(f"%{term}%")))
            .limit(5)
        ).scalars().all()
    out = ["DOCUMENTS:\n" + docs]
    if notes:
        out.append(
            "NOTES:\n"
            + "\n\n".join(f"[note: {n.title or 'Untitled'}]\n{n.content[:400]}" for n in notes)
        )
    return "\n\n=====\n\n".join(out)


def _get_document(ctx, document_id, from_part=0) -> str:
    document = _workspace_document(ctx, document_id)
    start = max(int(from_part or 0), 0)
    total = ctx.db.execute(
        select(func.count()).select_from(DocumentChunk).where(DocumentChunk.document_id == document.id)
    ).scalar_one()
    if total == 0:
        raise ToolError("This document is not indexed, so it cannot be read.")
    chunks = ctx.db.execute(
        select(DocumentChunk)
        .where(DocumentChunk.document_id == document.id)
        .where(DocumentChunk.chunk_index >= start)
        .order_by(DocumentChunk.chunk_index)
        .limit(PARTS_PER_READ)
    ).scalars().all()
    if not chunks:
        return f"{document.name}: no more parts (total {total})."
    last = chunks[-1].chunk_index
    header = f"{document.name} (document_id={document.id}) parts {chunks[0].chunk_index}-{last} of {total - 1}"
    if last < total - 1:
        header += f". To continue, call get_document with from_part={last + 1}."
    return header + "\n\n" + "\n\n".join(c.content for c in chunks)


def _generate_summary(ctx, document_id) -> str:
    document = _workspace_document(ctx, document_id)
    if document.summary:
        return document.summary
    chunks = ctx.db.execute(
        select(DocumentChunk)
        .where(DocumentChunk.document_id == document.id)
        .order_by(DocumentChunk.chunk_index)
        .limit(40)
    ).scalars().all()
    if not chunks:
        raise ToolError("This document is not indexed, so it cannot be summarised.")
    summary = ctx.llm.summarize("\n\n".join(c.content for c in chunks))
    document.summary = summary
    document.summary_generated_at = datetime.now(timezone.utc)
    ctx.db.commit()
    return summary


def _create_note(ctx, title, content) -> str:
    if ctx.created_note_id:
        raise ToolError("The report has already been saved.")
    title = (title or "Research report").strip()[:200]
    note = Note(
        workspace_id=ctx.workspace_id,
        user_id=ctx.user_id,
        title=f"Research: {title}"[:255],
        content=content[:30_000],
        badge=f"Research report: {title}"[:255],
    )
    ctx.db.add(note)
    ctx.db.commit()
    ctx.db.refresh(note)
    ctx.created_note_id = str(note.id)
    ctx.created_note_title = note.title
    return "Report saved as a note."


_HANDLERS = {
    "search_documents": _search_documents,
    "search_workspace": _search_workspace,
    "get_document": _get_document,
    "generate_summary": _generate_summary,
    "create_note": _create_note,
}


def run_tool(name: str, args: dict, ctx: ToolContext) -> str:
    handler = _HANDLERS.get(name)
    if handler is None:
        raise ToolError(f"Unknown tool: {name}")
    return _trim(handler(ctx, **(args or {})))