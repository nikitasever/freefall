"""Google Gemini Decisions API (`gemini-decision-2`) decider backend."""
from __future__ import annotations

import json
import os
from time import perf_counter

import httpx

from ..providers._http import client
from .base import Answer, Question
from .structured import levels, number, validate

DEFAULT_BASE_URL = "https://generativelanguage.googleapis.com/v1beta"
DEFAULT_MODEL = "gemini-decision-2"
_MODEL_ALIASES = {
    "": DEFAULT_MODEL,
    "decision-2": "gemini-decision-2",
    "google-decision-2": "gemini-decision-2",
    "gemini-decision-2": "gemini-decision-2",
    "decision-1": "gemini-decision-1",
    "gemini-decision-1": "gemini-decision-1",
}


def resolve_model(model: str) -> str:
    cleaned = model.strip().removeprefix("models/")
    alias = _MODEL_ALIASES.get(cleaned.lower())
    if alias is not None:
        return alias
    if cleaned.startswith("gemini-decision-"):
        return cleaned
    raise ValueError(
        f"Google Decisions requires gemini-decision-2 (or gemini-decision-1), got {model!r}"
    )


def build_question(q: Question) -> dict:
    if q.kind == "predicate":
        return {"type": "noul", "instructions": q.instructions}
    if q.kind == "choice":
        return {
            "type": "choice",
            "instructions": q.instructions,
            "criteria": {opt: opt for opt in (q.options or [])},
        }
    return {
        "type": "score",
        "instructions": q.instructions,
        "criteria": levels(q),
    }


def build_input(text: str = "", images=(), state=None) -> str | list[dict]:
    if not images and state is None:
        return text or " "
    parts: list[dict] = []
    if text:
        parts.append({"type": "text", "text": text})
    if state is not None:
        parts.append({"type": "text", "text": "Client state: " + json.dumps(state, ensure_ascii=False)})
    for frame in images:
        parts.append({"type": "image", "data": frame.b64(), "mime_type": frame.mime})
    return parts or " "


def parse_answers(questions: list[Question], raw_answers: dict, backend: str, start: float) -> list[Answer]:
    if not isinstance(raw_answers, dict):
        raise ValueError("Google Decisions response 'answers' must be an object")
    elapsed = (perf_counter() - start) * 1000
    out: list[Answer] = []
    for q in questions:
        row = raw_answers.get(q.name)
        if not isinstance(row, dict):
            raise ValueError(f"Missing decision answer for {q.name!r}")
        ans = Answer(q.name, q.kind, backend=backend, latency_ms=elapsed)
        if q.kind == "predicate":
            if "noul" not in row:
                raise ValueError(f"Missing 'noul' probability for {q.name!r}")
            ans.probability = number(row["noul"])
        elif q.kind == "choice":
            choice = row.get("choice")
            if choice not in (q.options or []):
                raise ValueError(f"Unknown choice {choice!r} for {q.name!r}")
            ans.choice = choice
            probs = row.get("probabilities")
            if isinstance(probs, dict):
                if set(probs) != set(q.options or []):
                    raise ValueError(f"Invalid choice probabilities for {q.name!r}")
                ans.probabilities = {str(k): number(v) for k, v in probs.items()}
        else:
            if "score" not in row:
                raise ValueError(f"Missing 'score' for {q.name!r}")
            ans.score = number(row["score"], (q.levels or 5) - 1)
            probs = row.get("probabilities")
            if isinstance(probs, dict):
                ans.probabilities = {str(k): number(v) for k, v in probs.items()}
        if row.get("confidence") is not None:
            ans.confidence = number(row["confidence"])
        out.append(ans)
    return out


class GeminiDecisions:
    def __init__(
        self,
        model: str = DEFAULT_MODEL,
        *,
        api_key: str | None = None,
        base_url: str = DEFAULT_BASE_URL,
    ):
        self.model = resolve_model(model)
        self.name = f"google:{self.model}"
        self.api_key = api_key
        self.base_url = (base_url or DEFAULT_BASE_URL).rstrip("/")

    async def decide(self, questions: list[Question], *, text: str = "", images=(), state=None) -> list[Answer]:
        if not questions:
            return []
        validate(questions)
        key = self.api_key or os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY")
        if not key:
            raise ValueError("no Gemini API key (set GEMINI_API_KEY or GOOGLE_API_KEY)")
        start = perf_counter()
        body = {
            "model": self.model,
            "input": build_input(text=text, images=images, state=state),
            "questions": {q.name: build_question(q) for q in questions},
        }
        for attempt in range(2):
            try:
                response = await client(self.base_url).post(
                    f"{self.base_url}/decisions",
                    json=body,
                    headers={"x-goog-api-key": key, "content-type": "application/json"},
                    timeout=httpx.Timeout(30.0, connect=10.0),
                )
                break
            except httpx.ConnectTimeout:
                if attempt == 1:
                    raise
                import asyncio
                await asyncio.sleep(0.25)
        response.raise_for_status()
        data = response.json()
        return parse_answers(questions, data.get("answers"), self.name, start)


def create(model: str, config) -> GeminiDecisions:
    return GeminiDecisions(
        model=model or DEFAULT_MODEL,
        api_key=config.api_key("gemini"),
        base_url=config.base_url("gemini") or DEFAULT_BASE_URL,
    )
