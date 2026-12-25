from __future__ import annotations

import json
import logging
import threading
import time
import uuid
from typing import Any

from app.services.rate_limit import _get_redis

logger = logging.getLogger(__name__)

JOB_TTL_SECONDS = 3600  # a job (and its result) is forgotten after 1 hour

_lock = threading.Lock()
_memory: dict[str, tuple[dict[str, Any], float]] = {}  # fallback: id -> (job, expires_at)


def _key(job_id: str) -> str:
    return f"job:{job_id}"


def _save(job: dict[str, Any]) -> None:
    client = _get_redis()
    if client is not None:
        try:
            client.setex(_key(job["id"]), JOB_TTL_SECONDS, json.dumps(job))
            return
        except Exception as e:
            logger.warning("Redis job save failed (%s); using memory", e)
    with _lock:
        _memory[job["id"]] = (job, time.time() + JOB_TTL_SECONDS)


def get_job(job_id: str) -> dict[str, Any] | None:
    client = _get_redis()
    if client is not None:
        try:
            raw = client.get(_key(job_id))
            if raw:
                return json.loads(raw)
        except Exception as e:
            logger.warning("Redis job read failed (%s); checking memory", e)
    with _lock:
        entry = _memory.get(job_id)
        if entry and entry[1] > time.time():
            return dict(entry[0])
        _memory.pop(job_id, None)
    return None


def create_job(kind: str, user_id: str) -> str:
    job_id = uuid.uuid4().hex
    _save(
        {
            "id": job_id,
            "kind": kind,            # e.g. "extract"
            "user_id": str(user_id),
            "status": "queued",      # queued -> running -> done | failed
            "done": 0,               # sections finished
            "total": 0,              # sections in total
            "result": None,
            "error": None,
            "message": None,         # e.g. "Searching: payment terms"
        }
    )
    return job_id


def update_job(job_id: str, **fields: Any) -> None:
    job = get_job(job_id)
    if job is None:
        return
    job.update(fields)
    _save(job)