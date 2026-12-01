from __future__ import annotations

from app.schemas.extraction import ExtractionResult


def extraction_to_markdown(document_name: str, result: ExtractionResult) -> str:
    lines: list[str] = [f"# Extracted from {document_name}", ""]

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

    if len(lines) == 2:
        lines.append("Nothing to extract from this document.")

    return "\n".join(lines).rstrip() + "\n"