from __future__ import annotations

import logging
import re
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass

from pydantic import ValidationError

from app.core.config import settings
from app.schemas.extraction import (
    MAX_ITEMS,
    ExtractedDate,
    ExtractedEntity,
    ExtractedTask,
    ExtractionResult,
)

logger = logging.getLogger(__name__)


def extraction_to_markdown(
    document_name: str,
    result: ExtractionResult,
    warnings: list[str] | None = None,
) -> str:
    lines: list[str] = [f"# Extracted from {document_name}", ""]
    for warning in warnings or []:
        lines.append(f"> ⚠️ {warning}")
    if warnings:
        lines.append("")
    header_len = len(lines)

    if result.tasks:
        lines.append("## Tasks")
        for task in result.tasks:
            details = []
            if task.due_date:
                details.append(f"due {task.due_date}")
            if task.owner:
                details.append(f"owner: {task.owner}")
            suffix = f" ({', '.join(details)})" if details else ""
            lines.append(f"- [ ] {task.title}{suffix}")
        lines.append("")

    if result.requirements:
        lines.append("## Requirements")
        lines.extend(f"- {item}" for item in result.requirements)
        lines.append("")

    if result.key_dates:
        lines.append("## Key dates")
        lines.extend(f"- **{d.date}**: {d.description}" for d in result.key_dates)
        lines.append("")

    if result.entities:
        lines.append("## People, organisations and amounts")
        for e in result.entities:
            context = f" - {e.context}" if e.context else ""
            lines.append(f"- {e.name} ({e.type}){context}")
        lines.append("")

    if len(lines) == header_len:
        lines.append("Nothing to extract from this document.")

    return "\n".join(lines).rstrip() + "\n"

def split_into_windows(text: str, window_chars: int) -> list[str]:
    """Cut text into sections of at most `window_chars`, on line boundaries."""
    windows: list[str] = []
    current: list[str] = []
    size = 0
    for line in text.splitlines():
        # a single enormous line (e.g. a PDF with no line breaks) is cut by length
        pieces = (
            [line[i : i + window_chars] for i in range(0, len(line), window_chars)]
            if len(line) > window_chars
            else [line]
        )
        for piece in pieces:
            if current and size + len(piece) + 1 > window_chars:
                windows.append("\n".join(current))
                current, size = [], 0
            current.append(piece)
            size += len(piece) + 1
    if current:
        windows.append("\n".join(current))
    return [w for w in windows if w.strip()]


def _norm(value: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", value.lower()).strip()


def merge_results(parts: list[ExtractionResult]) -> tuple[ExtractionResult, bool]:
    """Combine per-section results, dropping duplicates. Returns (result, items_truncated)."""
    tasks: dict[str, ExtractedTask] = {}
    requirements: dict[str, str] = {}
    dates: dict[tuple[str, str], ExtractedDate] = {}
    entities: dict[tuple[str, str], ExtractedEntity] = {}

    for part in parts:
        for t in part.tasks:
            key = _norm(t.title)
            if not key:
                continue
            if key not in tasks:
                tasks[key] = t.model_copy()
            else:  # same task seen twice: keep the first, fill in missing details
                kept = tasks[key]
                kept.due_date = kept.due_date or t.due_date
                kept.owner = kept.owner or t.owner
        for r in part.requirements:
            key = _norm(r)
            if key and key not in requirements:
                requirements[key] = r
        for d in part.key_dates:
            key = (_norm(d.date), _norm(d.description))
            if key not in dates:
                dates[key] = d
        for e in part.entities:
            key = (_norm(e.name), e.type)
            if not key[0]:
                continue
            if key not in entities:
                entities[key] = e.model_copy()
            else:
                entities[key].context = entities[key].context or e.context

    items_truncated = any(
        len(group) > MAX_ITEMS for group in (tasks, requirements, dates, entities)
    )
    merged = ExtractionResult(
        tasks=list(tasks.values()),
        requirements=list(requirements.values()),
        key_dates=list(dates.values()),
        entities=list(entities.values()),
    )  # the schema validator applies the 100-item cap
    return merged, items_truncated


@dataclass
class FullExtraction:
    result: ExtractionResult
    sections_total: int
    sections_failed: int
    analysed_chars: int
    truncated: bool
    items_truncated: bool


def extract_full_document(
    text: str,
    llm,
    on_progress: Callable[[int, int], None] | None = None,
) -> FullExtraction:
    all_windows = split_into_windows(text, settings.extract_window_chars)
    windows = all_windows[: settings.extract_max_windows]
    total = len(windows)
    if total == 0:
        raise RuntimeError("This document has no readable text.")

    def work(window: str, depth: int = 0) -> ExtractionResult | None:
        for attempt in (1, 2):  # one retry for ordinary failures
            try:
                return ExtractionResult.model_validate(llm.extract_structured(window))
            except RuntimeError as e:
                if "too much to extract" in str(e) and depth < 2 and len(window) > 2000:
                    # Dense section: the answer didn't fit. Split it and extract each half.
                    mid = window.rfind("\n", 0, len(window) // 2)
                    if mid <= 0:
                        mid = len(window) // 2
                    halves = [work(window[:mid], depth + 1), work(window[mid:], depth + 1)]
                    good = [h for h in halves if h is not None]
                    if not good:
                        return None
                    merged, _ = merge_results(good)
                    return merged
                logger.warning("Extraction section failed (attempt %s): %s", attempt, e)
            except ValidationError as e:
                logger.warning("Extraction section failed (attempt %s): %s", attempt, e)
        return None

    results: dict[int, ExtractionResult | None] = {}
    done = 0
    if on_progress:
        on_progress(0, total)
    with ThreadPoolExecutor(max_workers=settings.extract_workers) as pool:
        futures = {pool.submit(work, w): i for i, w in enumerate(windows)}
        for future in as_completed(futures):
            results[futures[future]] = future.result()
            done += 1
            logger.warning("Extraction progress: %s/%s sections", done, total)
            if on_progress:
                on_progress(done, total)

    parts = [results[i] for i in range(total) if results[i] is not None]
    if not parts:
        raise RuntimeError("The AI could not read this document. Please try again.")

    merged, items_truncated = merge_results(parts)
    return FullExtraction(
        result=merged,
        sections_total=total,
        sections_failed=total - len(parts),
        analysed_chars=sum(len(w) for w in windows),
        truncated=len(all_windows) > total,
        items_truncated=items_truncated,
    )