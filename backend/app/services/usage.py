from __future__ import annotations

import logging
import time

from app.db.database import SessionLocal
from app.models.ai_usage import AIUsage

logger = logging.getLogger(__name__)

# USD per million tokens: (input, output).
# Check the pricing page and add a line for every model you use.
# A model that is not listed is still tracked (tokens, time), with cost left empty.
PRICES_PER_MILLION: dict[str, tuple[float, float]] = {
    "claude-haiku-4-5-20251001": (1.0, 5.0),
    "claude-sonnet-5-5": (2.0, 10.0),    # checked 2026-12-25
}


def estimate_cost(model: str, input_tokens: int, output_tokens: int) -> float | None:
    price = PRICES_PER_MILLION.get(model)
    if price is None:
        return None
    return (input_tokens * price[0] + output_tokens * price[1]) / 1_000_000


def record_usage(feature: str, model: str, response, started: float, success: bool = True) -> None:
    """Log and store one AI call. Never raises: tracking must not break a feature."""
    latency_ms = int((time.perf_counter() - started) * 1000)
    usage = getattr(response, "usage", None)
    input_tokens = getattr(usage, "input_tokens", 0) or 0
    output_tokens = getattr(usage, "output_tokens", 0) or 0
    cost = estimate_cost(model, input_tokens, output_tokens) if success else None

    logger.info(
        "AI call feature=%s model=%s ok=%s in=%s out=%s ms=%s cost=%s",
        feature, model, success, input_tokens, output_tokens, latency_ms,
        f"{cost:.4f}" if cost is not None else "unknown",
    )

    try:
        db = SessionLocal()
        try:
            db.add(
                AIUsage(
                    feature=feature,
                    model=model,
                    input_tokens=input_tokens,
                    output_tokens=output_tokens,
                    latency_ms=latency_ms,
                    cost_usd=cost,
                    success=success,
                )
            )
            db.commit()
        finally:
            db.close()
    except Exception:
        logger.warning("Could not record AI usage", exc_info=True)