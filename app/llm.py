"""
LLM-powered test case generation.

Design decisions (also explained in APPROACH.md):
  - We ask for JSON explicitly and validate it against the TestCase
    Pydantic schema. If parsing/validation fails, we retry with a
    stricter follow-up instruction, up to settings.llm_max_retries
    extra attempts.
  - If every attempt fails, we do NOT silently return an empty list or
    fabricate placeholder test cases. We return a failed generation
    record with status="failed" and the last raw output attached, so
    the failure is visible and queryable rather than swallowed.
  - "It usually works" is explicitly called out in the assignment as
    not good enough -- this module's whole job is to make failure a
    first-class, visible state.
"""
from __future__ import annotations

import json
import re

from groq import Groq
from pydantic import ValidationError

from app.config import settings
from app.schemas import TestCase

SYSTEM_PROMPT = """You are a QA engineer generating test case ideas for a \
medical device manual (a home blood pressure monitor). Given a section of \
the manual, produce 3-5 concrete, executable test cases that verify the \
device behaves as the section specifies.

Respond with ONLY a JSON array, no prose, no markdown fences. Each element \
must have exactly these fields:
  "title": short string
  "description": one sentence describing what is being tested
  "steps": array of strings, each a concrete action
  "expected_result": string describing the pass condition
  "priority": one of "high", "medium", "low"

Do not include any text before or after the JSON array."""


def _build_user_prompt(section_texts: list[tuple[str, str]]) -> str:
    parts = []
    for heading, body in section_texts:
        parts.append(f"## {heading}\n{body}")
    return "Manual section(s):\n\n" + "\n\n".join(parts)


def _extract_json_array(text: str) -> str:
    """Strip markdown fences / stray prose the model might add anyway."""
    text = text.strip()
    text = re.sub(r"^```(json)?", "", text).strip()
    text = re.sub(r"```$", "", text).strip()
    start = text.find("[")
    end = text.rfind("]")
    if start == -1 or end == -1 or end < start:
        return text
    return text[start:end + 1]


def generate_test_cases(
    section_texts: list[tuple[str, str]],
) -> tuple[str, list[TestCase], str | None]:
    """
    Returns (status, test_cases, raw_output_if_failed).
    status is "ok" or "failed".
    """
    if not settings.groq_api_key:
        return (
            "failed",
            [],
            "GROQ_API_KEY not configured. Set it in .env to enable generation.",
        )

    client = Groq(api_key=settings.groq_api_key)
    user_prompt = _build_user_prompt(section_texts)

    last_raw = None
    attempts = 1 + settings.llm_max_retries

    for attempt in range(attempts):
        messages = [
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": user_prompt},
        ]
        if attempt > 0:
            messages.append({
                "role": "user",
                "content": (
                    "Your previous response was not valid JSON matching the "
                    "required schema. Respond again with ONLY a valid JSON "
                    "array, nothing else."
                ),
            })

        try:
            resp = client.chat.completions.create(
                model=settings.groq_model,
                messages=messages,
                temperature=0.4,
            )
            raw = resp.choices[0].message.content
            last_raw = raw
        except Exception as e:  # network / API errors
            last_raw = f"<LLM call raised an exception: {e}>"
            continue

        candidate = _extract_json_array(raw)
        try:
            parsed = json.loads(candidate)
            if not isinstance(parsed, list) or not (3 <= len(parsed) <= 5):
                raise ValueError("expected a JSON array of 3-5 test cases")
            test_cases = [TestCase(**item) for item in parsed]
            return "ok", test_cases, None
        except (json.JSONDecodeError, ValidationError, ValueError):
            continue  # try again, or fall through to failure below

    return "failed", [], last_raw
