from __future__ import annotations

import uuid
import logging

from fastapi import APIRouter, Depends, HTTPException, Query, UploadFile, status, BackgroundTasks
from sqlalchemy.orm import Session

from app.api.deps import get_current_user
from app.db.database import get_db
from app.models.document import Document
from app.models.user import User
from app.repositories.document_repository import DocumentRepository, get_document_repository
from app.schemas.document import DocumentDownloadOut, DocumentOut
from app.services.storage import ALLOWED_EXTENSIONS, StorageBackend, build_storage_key, get_storage_backend
from app.models.document_version import DocumentVersion
from app.repositories.document_version_repository import (
    DocumentVersionRepository,
    get_document_version_repository,
)
from app.schemas.document import DocumentVersionOut

from datetime import datetime, timezone

from app.services.llm import LLMProvider, get_llm_provider
from app.services.text_extraction import extract_text
from app.api.access import get_owned_collection
from app.models.document_chunk import DocumentChunk
from app.repositories.document_chunk_repository import (
    DocumentChunkRepository,
    get_document_chunk_repository,
)
from app.services.chunking import chunk_text
from app.services.embeddings import EmbeddingProvider, get_embedding_provider
from app.core.config import settings
from app.services.rate_limit import check_rate_limit
from app.api.ai_guard import (require_ai_access, ai_block_reason)

from app.schemas.extraction import ExtractionOut, JobStarted
from app.services.extraction import extraction_to_markdown, extract_full_document
from app.db.database import SessionLocal
from app.services.jobs import create_job, update_job
from app.models.note import Note
from app.models.collection import Collection
from collections.abc import Callable
from app.schemas.comparison import CompareRequest, ComparisonResult
from app.services.comparison import comparison_to_markdown, normalize_comparison
from pydantic import ValidationError

router = APIRouter(
    prefix="/workspaces/{workspace_id}/collections/{collection_id}/documents",
    tags=["documents"],
)

logger = logging.getLogger(__name__)

def _get_repo(db: Session = Depends(get_db)) -> DocumentRepository:
    return get_document_repository(db)

def _get_version_repo(db: Session = Depends(get_db)) -> DocumentVersionRepository:
    return get_document_version_repository(db)

def _get_chunk_repo(db: Session = Depends(get_db)) -> DocumentChunkRepository:
    return get_document_chunk_repository(db)

def _index_document(
    document: Document,
    file_bytes: bytes,
    chunk_repo: DocumentChunkRepository,
    embeddings: EmbeddingProvider,
    on_progress: Callable[[int, int], None] | None = None,
) -> int:
    """Extract text, chunk, embed and store chunks. Replaces existing chunks.
    Raises ValueError (nothing readable) or RuntimeError (embedding provider)."""
    try:
        text = extract_text(file_bytes, document.file_type)
    except ValueError:
        raise
    except Exception as e:
        raise ValueError(f"Could not read this file: {e}") from e

    if not text.strip():
        raise ValueError("No extractable text found")

    if len(text) > settings.max_index_chars:
        raise ValueError(
            f"Document is too large to index ({len(text):,} characters; "
            f"limit is {settings.max_index_chars:,})"
        )

    chunks_text = chunk_text(text)
    if not chunks_text:
        raise ValueError("Document produced no chunks")

    total = len(chunks_text)
    vectors: list = []
    if on_progress:
        on_progress(0, total)
    for start in range(0, total, settings.index_batch_size):
        batch = chunks_text[start : start + settings.index_batch_size]
        vectors.extend(embeddings.embed_documents(batch))
        if on_progress:
            on_progress(len(vectors), total)

    chunk_repo.delete_for_document(document.id)
    chunk_repo.create_many(
        [
            DocumentChunk(document_id=document.id, chunk_index=i, content=c, embedding=vec)
            for i, (c, vec) in enumerate(zip(chunks_text, vectors))
        ]
    )
    return total

def _read_document_text(document: Document, storage: StorageBackend) -> str:
    import httpx

    response = httpx.get(storage.download_url(document.storage_key), timeout=30)
    response.raise_for_status()
    try:
        text = extract_text(response.content, document.file_type)
    except ValueError as e:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e))
    if not text.strip():
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="No extractable text found in this document",
        )
    return text

def run_extraction_job(
    job_id: str,
    document_id,
    document_name: str,
    collection_id,
    workspace_id,
    user_id,
    llm,
    storage,
) -> None:
    db = SessionLocal()
    try:
        update_job(job_id, status="running")
        document = db.get(Document, document_id)
        if document is None:
            raise RuntimeError("The document no longer exists.")
        text = _read_document_text(document, storage)

        full = extract_full_document(
            text,
            llm,
            on_progress=lambda done, total: update_job(job_id, done=done, total=total),
        )

        warnings: list[str] = []
        if full.truncated:
            pct = round(full.analysed_chars / max(len(text), 1) * 100)
            warnings.append(f"Only the first {pct}% of this document was analysed.")
        if full.sections_failed:
            warnings.append(
                f"{full.sections_failed} of {full.sections_total} sections could not be read, "
                "so some items may be missing."
            )
        if full.items_truncated:
            warnings.append(
                "More than 100 items were found in at least one list; "
                "only the first 100 of each are shown."
            )

        collection = db.get(Collection, collection_id)
        collection_name = collection.name if collection else "a collection"

        note = Note(
            workspace_id=workspace_id,
            user_id=user_id,
            title=f"Extracted: {document_name}"[:255],
            content=extraction_to_markdown(document_name, full.result, warnings),
            badge=f"Extract of {document_name} from {collection_name}"[:255],
        )
        db.add(note)
        db.commit()
        db.refresh(note)

        update_job(job_id, status="done", result={"note_id": str(note.id), "title": note.title})
    except HTTPException as e:
        update_job(job_id, status="failed", error=str(e.detail))
    except RuntimeError as e:
        update_job(job_id, status="failed", error=str(e))
    except Exception:
        logger.exception("Extraction job %s crashed", job_id)
        update_job(job_id, status="failed", error="Extraction failed unexpectedly. Please try again.")
    finally:
        db.close()

def run_index_job(job_id: str, document_id, storage, embeddings) -> None:
    db = SessionLocal()
    try:
        update_job(job_id, status="running")
        document = db.get(Document, document_id)
        if document is None:
            raise RuntimeError("The document no longer exists.")

        import httpx

        response = httpx.get(storage.download_url(document.storage_key), timeout=120)
        response.raise_for_status()

        chunks_created = _index_document(
            document,
            response.content,
            get_document_chunk_repository(db),
            embeddings,
            on_progress=lambda done, total: update_job(job_id, done=done, total=total),
        )
        update_job(job_id, status="done", result={"chunks_created": chunks_created})
    except (ValueError, RuntimeError) as e:
        update_job(job_id, status="failed", error=str(e))
    except Exception:
        logger.exception("Index job %s crashed", job_id)
        update_job(job_id, status="failed", error="Indexing failed unexpectedly. Please try again.")
    finally:
        db.close()

def run_compare_job(
    job_id: str,
    first_id,
    second_id,
    collection_id,
    workspace_id,
    user_id,
    llm,
    storage,
) -> None:
    db = SessionLocal()
    try:
        update_job(job_id, status="running", done=0, total=3)
        first = db.get(Document, first_id)
        second = db.get(Document, second_id)
        if first is None or second is None:
            raise RuntimeError("One of the documents no longer exists.")

        first_text = _read_document_text(first, storage)
        update_job(job_id, done=1)
        second_text = _read_document_text(second, storage)
        update_job(job_id, done=2)

        limit = settings.compare_max_chars_per_doc
        warnings: list[str] = []
        for name, text in ((first.name, first_text), (second.name, second_text)):
            if len(text) > limit:
                warnings.append(
                    f'Only the first {limit:,} of {len(text):,} characters of "{name}" were compared.'
                )

        raw = llm.compare_documents(first.name, first_text[:limit], second.name, second_text[:limit])
        data, dropped = normalize_comparison(raw)
        if dropped:
            warnings.append(
                "Some parts of this comparison could not be read, so it may be incomplete."
            )
        result = ComparisonResult.model_validate(data)

        collection = db.get(Collection, collection_id)
        collection_name = collection.name if collection else "a collection"

        note = Note(
            workspace_id=workspace_id,
            user_id=user_id,
            title=f"Comparison: {first.name} vs {second.name}"[:255],
            content=comparison_to_markdown(first.name, second.name, result, warnings),
            badge=f"Comparison of {first.name} and {second.name} from {collection_name}"[:255],
        )
        db.add(note)
        db.commit()
        db.refresh(note)

        update_job(job_id, status="done", done=3, result={"note_id": str(note.id), "title": note.title})
    except HTTPException as e:
        update_job(job_id, status="failed", error=str(e.detail))
    except ValidationError as e:
        logger.warning(
            "Comparison result failed validation (job %s): %s",
            job_id,
            [(err["loc"], err["type"]) for err in e.errors()[:5]],
        )
        update_job(job_id, status="failed", error="The AI returned an unreadable result. Please try again.")
    except RuntimeError as e:
        update_job(job_id, status="failed", error=str(e))
    except Exception:
        logger.exception("Compare job %s crashed", job_id)
        update_job(job_id, status="failed", error="Comparison failed unexpectedly. Please try again.")
    finally:
        db.close()

@router.post("", response_model=DocumentOut, status_code=status.HTTP_201_CREATED)
async def upload_document(
    workspace_id: uuid.UUID,
    collection_id: uuid.UUID,
    file: UploadFile,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    storage: StorageBackend = Depends(get_storage_backend),
    repo: DocumentRepository = Depends(_get_repo),
    chunk_repo: DocumentChunkRepository = Depends(_get_chunk_repo),
    embeddings: EmbeddingProvider = Depends(get_embedding_provider)
):
    get_owned_collection(workspace_id, collection_id, current_user, db)

    if not file.filename or "." not in file.filename:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="File must have a valid extension",
        )

    file_extension = file.filename.rsplit(".", 1)[-1].lower()

    if file_extension not in ALLOWED_EXTENSIONS:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"File type '.{file_extension}' is not allowed. "
            f"Allowed types: {', '.join(sorted(ALLOWED_EXTENSIONS))}",
        )

    file_bytes = await file.read()

    from app.core.config import settings
    max_bytes = settings.max_upload_size_mb * 1024 * 1024

    if len(file_bytes) > max_bytes:
        raise HTTPException(
            status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
            detail=f"File exceeds the {settings.max_upload_size_mb}MB size limit",
        )

    if len(file_bytes) == 0:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="File is empty")

    storage_key = build_storage_key(workspace_id, collection_id, file.filename)
    storage.upload(storage_key, file_bytes, file.content_type or "application/octet-stream")

    document = Document(
        collection_id=collection_id,
        uploaded_by=current_user.id,
        name=file.filename,
        original_filename=file.filename,
        file_type=file_extension,
        mime_type=file.content_type or "application/octet-stream",
        file_size=len(file_bytes),
        storage_key=storage_key,
    )

    created = repo.create(document)

    if ai_block_reason(current_user) is None and len(file_bytes) <= settings.auto_index_max_bytes:
        try:
            _index_document(created, file_bytes, chunk_repo, embeddings)
        except (ValueError, RuntimeError) as e:
            # The upload succeeded; the Index button can retry this.
            logger.warning("Auto-indexing failed for document %s: %s", created.id, e)

    return created


@router.get("", response_model=list[DocumentOut])
def list_documents(
    workspace_id: uuid.UUID,
    collection_id: uuid.UUID,
    search: str | None = Query(default=None, min_length=1, max_length=200),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    repo: DocumentRepository = Depends(_get_repo),
    chunk_repo: DocumentChunkRepository = Depends(_get_chunk_repo)
):
    get_owned_collection(workspace_id, collection_id, current_user, db)
    documents = repo.list_for_collection(collection_id, search=search)
    indexed = chunk_repo.indexed_document_ids([d.id for d in documents])
    return [
        DocumentOut.model_validate(d).model_copy(update={"is_indexed": d.id in indexed})
        for d in documents
    ]


@router.get("/{document_id}", response_model=DocumentOut)
def get_document(
    workspace_id: uuid.UUID,
    collection_id: uuid.UUID,
    document_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    repo: DocumentRepository = Depends(_get_repo),
):
    get_owned_collection(workspace_id, collection_id, current_user, db)
    document = repo.get_by_id(document_id)
    if document is None or document.collection_id != collection_id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Document not found")
    return document


@router.get("/{document_id}/download", response_model=DocumentDownloadOut)
def download_document(
    workspace_id: uuid.UUID,
    collection_id: uuid.UUID,
    document_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    storage: StorageBackend = Depends(get_storage_backend),
    repo: DocumentRepository = Depends(_get_repo),
):
    get_owned_collection(workspace_id, collection_id, current_user, db)
    document = repo.get_by_id(document_id)
    if document is None or document.collection_id != collection_id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Document not found")

    url = storage.download_url(document.storage_key)
    return DocumentDownloadOut(download_url=url)


@router.delete("/{document_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_document(
    workspace_id: uuid.UUID,
    collection_id: uuid.UUID,
    document_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    storage: StorageBackend = Depends(get_storage_backend),
    repo: DocumentRepository = Depends(_get_repo),
    version_repo: DocumentVersionRepository = Depends(_get_version_repo),
    chunk_repo: DocumentChunkRepository = Depends(_get_chunk_repo),
):
    get_owned_collection(workspace_id, collection_id, current_user, db)
    document = repo.get_by_id(document_id)
    if document is None or document.collection_id != collection_id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Document not found")

    # Collect every file for this document before its rows disappear
    storage_keys = [document.storage_key] + [
        v.storage_key for v in version_repo.list_for_document(document.id)
    ]

    chunk_repo.delete_for_document(document.id)
    repo.delete(document)

    # Rows are gone; now remove the files. A storage hiccup must not undo the delete.
    for key in storage_keys:
        try:
            storage.delete(key)
        except Exception:
            logger.warning("Could not delete storage object %s", key)

@router.put("/{document_id}", response_model=DocumentOut)
async def replace_document(
    workspace_id: uuid.UUID,
    collection_id: uuid.UUID,
    document_id: uuid.UUID,
    file: UploadFile,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    storage: StorageBackend = Depends(get_storage_backend),
    repo: DocumentRepository = Depends(_get_repo),
    version_repo: DocumentVersionRepository = Depends(_get_version_repo),
    chunk_repo: DocumentChunkRepository = Depends(_get_chunk_repo),
    embeddings: EmbeddingProvider = Depends(get_embedding_provider)
):
    get_owned_collection(workspace_id, collection_id, current_user, db)

    document = repo.get_by_id(document_id)
    if document is None or document.collection_id != collection_id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Document not found")

    if not file.filename or "." not in file.filename:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="File must have a valid extension")

    file_extension = file.filename.rsplit(".", 1)[-1].lower()
    if file_extension not in ALLOWED_EXTENSIONS:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"File type '.{file_extension}' is not allowed.",
        )

    file_bytes = await file.read()

    from app.core.config import settings
    max_bytes = settings.max_upload_size_mb * 1024 * 1024
    if len(file_bytes) > max_bytes:
        raise HTTPException(
            status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
            detail=f"File exceeds the {settings.max_upload_size_mb}MB size limit",
        )
    if len(file_bytes) == 0:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="File is empty")

    # Archive the current file as a version before overwriting it
    old_version = DocumentVersion(
        document_id=document.id,
        version_number=document.version_number,
        storage_key=document.storage_key,
        file_size=document.file_size,
        mime_type=document.mime_type,
        uploaded_by=document.uploaded_by,
    )
    version_repo.create(old_version)

    # Upload the new file under a fresh storage key (old one stays intact in the version record)
    new_storage_key = build_storage_key(workspace_id, collection_id, file.filename)
    storage.upload(new_storage_key, file_bytes, file.content_type or "application/octet-stream")

    document.name = file.filename
    document.original_filename = file.filename
    document.file_type = file_extension
    document.mime_type = file.content_type or "application/octet-stream"
    document.file_size = len(file_bytes)
    document.storage_key = new_storage_key
    document.version_number += 1
    document.uploaded_by = current_user.id
    document.summary = None
    document.summary_generated_at = None

    db.commit()
    db.refresh(document)

    if ai_block_reason(current_user) is None and len(file_bytes) <= settings.auto_index_max_bytes:
        try:
            _index_document(document, file_bytes, chunk_repo, embeddings)
        except (ValueError, RuntimeError) as e:
            chunk_repo.delete_for_document(document.id)
            db.commit()
            logger.warning("Re-indexing failed for document %s: %s", document.id, e)
    else:
        # Not auto-indexed (large file or AI unavailable): drop stale chunks so answers aren't outdated.
        chunk_repo.delete_for_document(document.id)
        db.commit()

    return document


@router.get("/{document_id}/versions", response_model=list[DocumentVersionOut])
def list_document_versions(
    workspace_id: uuid.UUID,
    collection_id: uuid.UUID,
    document_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    repo: DocumentRepository = Depends(_get_repo),
    version_repo: DocumentVersionRepository = Depends(_get_version_repo),
):
    get_owned_collection(workspace_id, collection_id, current_user, db)
    document = repo.get_by_id(document_id)
    if document is None or document.collection_id != collection_id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Document not found")

    return version_repo.list_for_document(document_id)


@router.get("/{document_id}/versions/{version_id}/download", response_model=DocumentDownloadOut)
def download_document_version(
    workspace_id: uuid.UUID,
    collection_id: uuid.UUID,
    document_id: uuid.UUID,
    version_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    storage: StorageBackend = Depends(get_storage_backend),
    repo: DocumentRepository = Depends(_get_repo),
    version_repo: DocumentVersionRepository = Depends(_get_version_repo),
):
    get_owned_collection(workspace_id, collection_id, current_user, db)
    document = repo.get_by_id(document_id)
    if document is None or document.collection_id != collection_id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Document not found")

    version = version_repo.get_by_id(version_id)
    if version is None or version.document_id != document_id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Version not found")

    url = storage.download_url(version.storage_key)
    return DocumentDownloadOut(download_url=url)

@router.post("/{document_id}/summarize", response_model=DocumentOut, dependencies=[Depends(require_ai_access)])
def summarize_document(
    workspace_id: uuid.UUID,
    collection_id: uuid.UUID,
    document_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    storage: StorageBackend = Depends(get_storage_backend),
    repo: DocumentRepository = Depends(_get_repo),
    llm: LLMProvider = Depends(get_llm_provider),
):
    get_owned_collection(workspace_id, collection_id, current_user, db)
    check_rate_limit("summarize", str(current_user.id), 20, 3600)

    document = repo.get_by_id(document_id)
    if document is None or document.collection_id != collection_id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Document not found")

    download_url = storage.download_url(document.storage_key)

    import httpx
    response = httpx.get(download_url, timeout=30)
    response.raise_for_status()
    file_bytes = response.content

    try:
        text = extract_text(file_bytes, document.file_type)
    except ValueError as e:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e))

    if not text.strip():
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="No extractable text found in this document",
        )

    try:
        summary = llm.summarize(text)
    except RuntimeError as e:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=str(e))

    document.summary = summary
    document.summary_generated_at = datetime.now(timezone.utc)
    db.commit()
    db.refresh(document)

    return document

@router.post(
    "/{document_id}/ingest",
    response_model=JobStarted,
    status_code=status.HTTP_202_ACCEPTED,
    dependencies=[Depends(require_ai_access)],
)
def ingest_document(
    workspace_id: uuid.UUID,
    collection_id: uuid.UUID,
    document_id: uuid.UUID,
    background_tasks: BackgroundTasks,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    storage: StorageBackend = Depends(get_storage_backend),
    repo: DocumentRepository = Depends(_get_repo),
    embeddings: EmbeddingProvider = Depends(get_embedding_provider),
):
    get_owned_collection(workspace_id, collection_id, current_user, db)
    check_rate_limit("ingest", str(current_user.id), 20, 3600)
    document = repo.get_by_id(document_id)
    if document is None or document.collection_id != collection_id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Document not found")

    job_id = create_job("index", str(current_user.id))
    background_tasks.add_task(run_index_job, job_id, document.id, storage, embeddings)
    return JobStarted(job_id=job_id)

@router.post(
    "/{document_id}/extract",
    response_model=JobStarted,
    status_code=status.HTTP_202_ACCEPTED,
    dependencies=[Depends(require_ai_access)],
)
def extract_document(
    workspace_id: uuid.UUID,
    collection_id: uuid.UUID,
    document_id: uuid.UUID,
    background_tasks: BackgroundTasks,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    storage: StorageBackend = Depends(get_storage_backend),
    repo: DocumentRepository = Depends(_get_repo),
    llm: LLMProvider = Depends(get_llm_provider),
):
    get_owned_collection(workspace_id, collection_id, current_user, db)
    check_rate_limit("extract", str(current_user.id), 5, 3600)

    document = repo.get_by_id(document_id)
    if document is None or document.collection_id != collection_id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Document not found")

    job_id = create_job("extract", str(current_user.id))
    background_tasks.add_task(
        run_extraction_job,
        job_id,
        document.id,
        document.name,
        collection_id,
        workspace_id,
        current_user.id,
        llm,
        storage,
    )
    return JobStarted(job_id=job_id)

@router.post(
    "/compare",
    response_model=JobStarted,
    status_code=status.HTTP_202_ACCEPTED,
    dependencies=[Depends(require_ai_access)],
)
def compare_documents(
    workspace_id: uuid.UUID,
    collection_id: uuid.UUID,
    payload: CompareRequest,
    background_tasks: BackgroundTasks,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    storage: StorageBackend = Depends(get_storage_backend),
    repo: DocumentRepository = Depends(_get_repo),
    llm: LLMProvider = Depends(get_llm_provider),
):
    get_owned_collection(workspace_id, collection_id, current_user, db)
    check_rate_limit("compare", str(current_user.id), 5, 3600)

    first_id, second_id = payload.document_ids
    if first_id == second_id:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Pick two different documents")

    for doc_id in (first_id, second_id):
        doc = repo.get_by_id(doc_id)
        if doc is None or doc.collection_id != collection_id:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Document not found")

    job_id = create_job("compare", str(current_user.id))
    background_tasks.add_task(
        run_compare_job,
        job_id,
        first_id,
        second_id,
        collection_id,
        workspace_id,
        current_user.id,
        llm,
        storage,
    )
    return JobStarted(job_id=job_id)