from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.api.access import get_workspace_or_404
from app.api.ai_guard import require_ai_access
from app.api.deps import get_current_user
from app.core.config import settings
from app.db.database import get_db
from app.models.user import User
from app.repositories.document_chunk_repository import get_document_chunk_repository
from app.services.agent_tools import ToolContext, ToolError, run_tool
from app.services.embeddings import EmbeddingProvider, get_embedding_provider
from app.services.llm import LLMProvider, get_llm_provider
from app.services.rate_limit import check_rate_limit

router = APIRouter(prefix="/workspaces/{workspace_id}/knowledge", tags=["knowledge"])


class SearchRequest(BaseModel):
    query: str = Field(min_length=2, max_length=500)
    collection_id: uuid.UUID | None = None
    document_id: uuid.UUID | None = None
    include_notes: bool = False


class TextOut(BaseModel):
    text: str


def _context(workspace_id, current_user, db, embeddings, llm) -> ToolContext:
    return ToolContext(
        db=db,
        workspace_id=workspace_id,
        user_id=current_user.id,
        chunk_repo=get_document_chunk_repository(db),
        embeddings=embeddings,
        llm=llm,
    )


def _run(name: str, args: dict, ctx: ToolContext) -> TextOut:
    try:
        return TextOut(text=run_tool(name, args, ctx))
    except ToolError as e:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(e))
    except RuntimeError as e:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=str(e))


@router.post("/search", response_model=TextOut, dependencies=[Depends(require_ai_access)])
def search_knowledge(
    workspace_id: uuid.UUID,
    payload: SearchRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    embeddings: EmbeddingProvider = Depends(get_embedding_provider),
    llm: LLMProvider = Depends(get_llm_provider),
):
    get_workspace_or_404(workspace_id, current_user, db)
    uid = str(current_user.id)
    check_rate_limit("search-min", uid, settings.ask_limit_per_minute, 60)
    check_rate_limit("search-hour", uid, settings.ask_limit_per_hour, 3600)

    ctx = _context(workspace_id, current_user, db, embeddings, llm)
    if payload.include_notes:
        return _run("search_workspace", {"query": payload.query}, ctx)

    args: dict = {"query": payload.query}
    if payload.document_id:
        args["document_id"] = str(payload.document_id)
    if payload.collection_id:
        args["collection_id"] = str(payload.collection_id)
    return _run("search_documents", args, ctx)


@router.get("/documents/{document_id}", response_model=TextOut)
def read_document(
    workspace_id: uuid.UUID,
    document_id: uuid.UUID,
    from_part: int = Query(default=0, ge=0),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    embeddings: EmbeddingProvider = Depends(get_embedding_provider),
    llm: LLMProvider = Depends(get_llm_provider),
):
    get_workspace_or_404(workspace_id, current_user, db)
    ctx = _context(workspace_id, current_user, db, embeddings, llm)
    return _run("get_document", {"document_id": str(document_id), "from_part": from_part}, ctx)