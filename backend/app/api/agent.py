from __future__ import annotations

import logging
import uuid

from fastapi import APIRouter, BackgroundTasks, Depends, status
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.api.access import get_workspace_or_404
from app.api.ai_guard import require_ai_access
from app.api.deps import get_current_user
from app.core.config import settings
from app.db.database import SessionLocal, get_db
from app.models.note import Note
from app.models.user import User
from app.repositories.document_chunk_repository import get_document_chunk_repository
from app.schemas.extraction import JobStarted
from app.services.agent_tools import ToolContext
from app.services.embeddings import EmbeddingProvider, get_embedding_provider
from app.services.jobs import create_job, update_job
from app.services.llm import LLMProvider, get_llm_provider
from app.services.rate_limit import check_rate_limit
from app.services.research_agent import run_research

router = APIRouter(prefix="/workspaces/{workspace_id}/agent", tags=["agent"])
logger = logging.getLogger(__name__)


class ResearchRequest(BaseModel):
    task: str = Field(min_length=5, max_length=1000)


def run_research_job(job_id: str, workspace_id, user_id, task: str, llm, embeddings) -> None:
    db = SessionLocal()
    try:
        update_job(job_id, status="running", done=0, total=settings.agent_max_steps, message="Starting")
        ctx = ToolContext(
            db=db,
            workspace_id=workspace_id,
            user_id=user_id,
            chunk_repo=get_document_chunk_repository(db),
            embeddings=embeddings,
            llm=llm,
        )
        outcome = run_research(
            task=task,
            ctx=ctx,
            llm=llm,
            on_step=lambda step, message: update_job(job_id, done=step, message=message),
        )

        if not ctx.created_note_id:
            # The agent never saved a report: keep whatever it wrote so the work is not lost.
            note = Note(
                workspace_id=workspace_id,
                user_id=user_id,
                title=f"Research: {task}"[:255],
                content=outcome.final_text or "The research could not be completed. Please try again.",
                badge=f"Research report (incomplete): {task}"[:255],
            )
            db.add(note)
            db.commit()
            db.refresh(note)
            ctx.created_note_id, ctx.created_note_title = str(note.id), note.title

        update_job(
            job_id,
            status="done",
            done=outcome.steps,
            message=None,
            result={"note_id": ctx.created_note_id, "title": ctx.created_note_title, "steps": outcome.steps},
        )
    except RuntimeError as e:
        update_job(job_id, status="failed", error=str(e))
    except Exception:
        logger.exception("Research job %s crashed", job_id)
        update_job(job_id, status="failed", error="Research failed unexpectedly. Please try again.")
    finally:
        db.close()


@router.post(
    "/research",
    response_model=JobStarted,
    status_code=status.HTTP_202_ACCEPTED,
    dependencies=[Depends(require_ai_access)],
)
def start_research(
    workspace_id: uuid.UUID,
    payload: ResearchRequest,
    background_tasks: BackgroundTasks,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    embeddings: EmbeddingProvider = Depends(get_embedding_provider),
    llm: LLMProvider = Depends(get_llm_provider),
):
    get_workspace_or_404(workspace_id, current_user, db)
    check_rate_limit("research", str(current_user.id), settings.research_limit_per_hour, 3600)

    job_id = create_job("research", str(current_user.id))
    background_tasks.add_task(
        run_research_job, job_id, workspace_id, current_user.id, payload.task.strip(), llm, embeddings
    )
    return JobStarted(job_id=job_id)