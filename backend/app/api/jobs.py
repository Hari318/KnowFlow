from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from app.api.deps import get_current_user
from app.services.jobs import get_job

router = APIRouter(prefix="/jobs", tags=["jobs"])


class JobOut(BaseModel):
    id: str
    kind: str
    status: str
    done: int
    total: int
    result: Any | None = None
    error: str | None = None
    message: str | None = None


@router.get("/{job_id}", response_model=JobOut)
def read_job(job_id: str, current_user=Depends(get_current_user)):
    job = get_job(job_id)
    # Same 404 for "doesn't exist" and "not yours", so ids can't be probed.
    if job is None or job["user_id"] != str(current_user.id):
        raise HTTPException(status_code=404, detail="Job not found or expired")
    return job