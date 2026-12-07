from __future__ import annotations

from typing import Protocol

import anthropic
import logging

from app.core.config import settings

MAX_INPUT_CHARS = 40_000  # keep prompts within a safe context-window budget

logger = logging.getLogger(__name__)

ANSWER_SYSTEM_PROMPT = (
    "You answer questions about the user's documents.\n"
    "- Take every fact ONLY from the sources in the latest message. If they do not "
    "contain enough information, say so clearly instead of guessing.\n"
    "- Cite sources like [Source 1]. Source numbers refer only to the sources in the "
    "latest message, never to earlier messages.\n"
    "- Earlier messages are conversation context. If the user asks you to rewrite, "
    "shorten, expand, translate or reformat your previous answer, do that using the "
    "previous answer itself and keep its facts."
)

EXTRACT_SYSTEM_PROMPT = (
    "You extract structured information from a document.\n"
    "- Record only what the document explicitly states. Never invent or infer tasks, "
    "owners, dates or names.\n"
    "- owner: only a person or team that the document names for that task. Never use "
    "generic roles like 'Student' or 'User'; use null instead.\n"
    "- due_date: only a date attached to that specific task. Publication years, edition "
    "dates and exam years are not due dates.\n"
    "- Copy task wording from the document as closely as possible; do not add verbs.\n"
    "- If a category has nothing, return an empty list for it. Remove duplicates. "
    "Return at most 100 items per list.\n"
    "- Do not extract phone numbers, email addresses or street addresses.\n"
    "- Tasks are actions someone has to do (checklist items, to-dos, assigned work). "
    "Requirements are things that must be true or provided for the project or document's "
    "own purpose, not general subject matter the document teaches.\n"
    "- Entities: people, organisations, places, money amounts, technologies/products, and "
    "named laws or standards. Skip mentions that only thank or acknowledge people."
)

EXTRACT_TOOL = {
    "name": "record_extraction",
    "description": "Record the structured information found in the document.",
    "input_schema": {
        "type": "object",
        "properties": {
            "tasks": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {
                        "title": {"type": "string"},
                        "due_date": {"type": ["string", "null"]},
                        "owner": {"type": ["string", "null"]},
                    },
                    "required": ["title"],
                },
            },
            "requirements": {"type": "array", "items": {"type": "string"}},
            "key_dates": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {
                        "date": {"type": "string"},
                        "description": {"type": "string"},
                    },
                    "required": ["date", "description"],
                },
            },
            "entities": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {
                        "name": {"type": "string"},
                        "type": {
                            "type": "string",
                            "enum": [
                                "person", "organization", "location", "amount",
                                "technology", "regulation", "other",
                            ],
                        },
                        "context": {"type": ["string", "null"]},
                    },
                    "required": ["name", "type"],
                },
            },
        },
        "required": ["tasks", "requirements", "key_dates", "entities"],
    },
}

class LLMProvider(Protocol):
    def summarize(self, text: str) -> str: ...
    def condense_question(self, history: list[dict], question: str) -> str: ...
    def answer_with_context(
            self, question: str, context_chunks: list[dict] | list[str], history: list[dict] | None = None
    ) -> str: ...
    def extract_structured(self, text: str) -> dict: ...

class AnthropicLLMProvider:
    def __init__(self) -> None:
        self._client = (
            anthropic.Anthropic(api_key=settings.anthropic_api_key, timeout=30.0)
            if settings.anthropic_api_key
            else None
        )

    def summarize(self, text: str) -> str:
        if self._client is None:
            raise RuntimeError(
                "Summarization is unavailable: ANTHROPIC_API_KEY is not configured."
            )

        truncated = text[:MAX_INPUT_CHARS]

        try:
            message = self._client.messages.create(
                model=settings.llm_summary_model,
                max_tokens=500,
                messages=[
                    {
                        "role": "user",
                        "content": (
                            "Summarize the following document. Start with one short "
                            "introductory sentence describing what the document is, "
                            "then list 3-6 key points as a bulleted list, one per line, "
                            "each starting with '- '. Write in plain text only — no "
                            "markdown formatting, no bold, no asterisks.\n\n"
                            f"{truncated}"
                        ),
                    }
                ],
            )
        except anthropic.APIError as e:
            logger.error("Anthropic call failed: %s", e)
            raise RuntimeError(
                "The AI service is temporarily unavailable. Please try again later."
            ) from e
        return message.content[0].text

    def condense_question(self, history: list[dict], question: str) -> str:
        if self._client is None:
            raise RuntimeError("This feature is unavailable: ANTHROPIC_API_KEY is not configured.")
        transcript = "\n".join(f"{m['role'].capitalize()}: {m['content']}" for m in history[-4:])
        try:
            message = self._client.messages.create(
                model=settings.llm_answer_model,
                max_tokens=150,
                messages=[{
                    "role": "user",
                    "content": (
                        "Rewrite the follow-up question as a standalone search query that includes "
                        "any context it needs from the conversation. If it is already standalone, "
                        "return it unchanged. Output only the query.\n\n"
                        f"Conversation:\n{transcript}\n\nFollow-up: {question}"
                    ),
                }],
            )
        except anthropic.APIError:
            return question  # fall back to the raw question
        return message.content[0].text.strip() or question

    def answer_with_context(self, question: str, context_chunks: list[str], history: list[dict] | None = None) -> str:
        if self._client is None:
            raise RuntimeError("This feature is unavailable: ANTHROPIC_API_KEY is not configured.")

        context = "\n\n---\n\n".join(
            f"[Source {i + 1}]\n{chunk}" for i, chunk in enumerate(context_chunks)
        )

        try:
            message = self._client.messages.create(
                model=settings.llm_answer_model,
                max_tokens=1500,
                system=ANSWER_SYSTEM_PROMPT,
                messages=[
                    *(history or []),
                    {
                        "role": "user",
                        "content": f"Sources:\n\n{context}\n\nQuestion: {question}",
                    },
                ],
            )
        except anthropic.APIError as e:
            logger.error("Anthropic call failed: %s", e)
            raise RuntimeError(
                "The AI service is temporarily unavailable. Please try again later."
            ) from e

        text = message.content[0].text
        if message.stop_reason == "max_tokens":
            text += (
                "\n\n(The answer was cut off because it reached the length limit. "
                "Ask me to continue or to focus on one part.)"
            )
        return text

    def extract_structured(self, text: str) -> dict:
        if self._client is None:
            raise RuntimeError("This feature is unavailable: ANTHROPIC_API_KEY is not configured.")

        try:
            message = self._client.messages.create(
                model=settings.llm_extract_model,
                max_tokens=6000,
                timeout=180.0,
                system=EXTRACT_SYSTEM_PROMPT,
                tools=[EXTRACT_TOOL],
                tool_choice={"type": "tool", "name": "record_extraction"},
                messages=[
                    {
                        "role": "user",
                        "content": f"Document:\n\n{text[: settings.extract_max_input_chars]}",
                    }
                ],
            )
        except anthropic.APIError as e:
            logger.error("Anthropic extraction call failed: %s", e)
            raise RuntimeError(
                "The AI service is temporarily unavailable. Please try again later."
            ) from e

        if message.stop_reason == "max_tokens":
            raise RuntimeError(
                "This document has too much to extract in one go. Try a shorter document."
            )
        for block in message.content:
            if block.type == "tool_use":
                return block.input
        raise RuntimeError("The AI returned an unexpected response. Please try again.")

_llm_provider: LLMProvider = AnthropicLLMProvider()


def get_llm_provider() -> LLMProvider:
    return _llm_provider