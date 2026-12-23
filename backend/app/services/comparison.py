from __future__ import annotations

from app.schemas.comparison import ComparisonResult
import json

_TEXT_LISTS = ("similarities", "only_in_first", "only_in_second")
_OBJECT_LISTS = ("differences", "conflicts")


def normalize_comparison(raw: dict) -> tuple[dict, list[str]]:
    """The model sometimes sends a list as JSON text, or garbles it.
    Repair what we can; return the cleaned data and the names of fields we had to drop."""
    data = dict(raw)
    dropped: list[str] = []
    for key in _TEXT_LISTS + _OBJECT_LISTS:
        value = data.get(key)
        if isinstance(value, list) or value is None:
            continue
        parsed = None
        if isinstance(value, str):
            try:
                parsed = json.loads(value)
            except ValueError:
                parsed = None
        if isinstance(parsed, list):
            data[key] = parsed
        elif isinstance(value, str) and key in _TEXT_LISTS and value.strip():
            data[key] = [value.strip()]      # a plain sentence becomes a one-item list
        else:
            data[key] = []
            dropped.append(key)
    for key in _OBJECT_LISTS:                # keep only well-formed objects
        data[key] = [item for item in data.get(key, []) if isinstance(item, dict)]
    return data, dropped

def comparison_to_markdown(
    first_name: str,
    second_name: str,
    result: ComparisonResult,
    warnings: list[str] | None = None,
) -> str:
    lines: list[str] = [f"# Comparison: {first_name} vs {second_name}", ""]
    for warning in warnings or []:
        lines.append(f"> ⚠️ {warning}")
    if warnings:
        lines.append("")

    if result.overview:
        lines += ["## Overview", result.overview, ""]

    if result.conflicts:
        lines.append("## Conflicts")
        for c in result.conflicts:
            lines.append(f"- **{c.topic}**")
            lines.append(f"  - {first_name}: {c.first_says}")
            lines.append(f"  - {second_name}: {c.second_says}")
        lines.append("")

    if result.differences:
        lines.append("## Differences")
        for d in result.differences:
            lines.append(f"- **{d.topic}**")
            lines.append(f"  - {first_name}: {d.in_first}")
            lines.append(f"  - {second_name}: {d.in_second}")
        lines.append("")

    if result.similarities:
        lines.append("## What they share")
        lines.extend(f"- {item}" for item in result.similarities)
        lines.append("")

    if result.only_in_first:
        lines.append(f"## Only in {first_name}")
        lines.extend(f"- {item}" for item in result.only_in_first)
        lines.append("")

    if result.only_in_second:
        lines.append(f"## Only in {second_name}")
        lines.extend(f"- {item}" for item in result.only_in_second)
        lines.append("")

    return "\n".join(lines).rstrip() + "\n"