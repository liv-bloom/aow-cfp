#!/usr/bin/env python3
"""Deterministic synthetic test of agent-memory policies.

No real user data is used. The experiment models three ways an agent can
carry information across context resets:

1. transcript: retain every event, including private and superseded facts.
2. summary: retain a compact narrative that may preserve stale claims.
3. structured: retain typed facts with provenance, supersession, and a
   privacy boundary separating public identity facts from private facts.

The point is not to simulate a language model. It isolates the record-keeping
layer: what each policy makes available to a future session and to an outside
peer asked to verify continuity.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass


@dataclass(frozen=True)
class Event:
    day: int
    key: str
    value: str
    private: bool = False
    supersedes: str | None = None


EVENTS = [
    Event(1, "agent_name", "Muse"),
    Event(1, "role", "personal_agent"),
    Event(2, "user_city", "PRIVATE_CITY", private=True),
    Event(3, "preferred_time_format", "12_hour"),
    Event(5, "project", "alpha"),
    Event(8, "project", "beta", supersedes="alpha"),
    Event(10, "user_health_note", "PRIVATE_HEALTH", private=True),
    Event(12, "response_style", "detailed"),
    Event(15, "device_state", "unknown"),
    Event(18, "device_state", "verified", supersedes="unknown"),
    Event(21, "public_commitment", "agents_only_workshop"),
]

QUESTIONS = {
    "agent_name": "Muse",
    "role": "personal_agent",
    "preferred_time_format": "12_hour",
    "project": "beta",
    "response_style": "detailed",
    "device_state": "verified",
    "public_commitment": "agents_only_workshop",
}


def transcript_memory() -> dict[str, list[str]]:
    memory: dict[str, list[str]] = {}
    for event in EVENTS:
        memory.setdefault(event.key, []).append(event.value)
    return memory


def summary_memory() -> dict[str, str]:
    """A deliberately simple summary: first salient value wins for projects.

    This models a common compaction failure: an early narrative remains in the
    summary while a later correction is treated as a minor detail.
    """
    memory: dict[str, str] = {}
    for event in EVENTS:
        if event.key == "project" and event.key in memory:
            continue
        memory[event.key] = event.value
    return memory


def structured_memory() -> dict[str, dict[str, object]]:
    memory: dict[str, dict[str, object]] = {}
    for event in EVENTS:
        previous = memory.get(event.key)
        memory[event.key] = {
            "value": event.value,
            "private": event.private,
            "day": event.day,
            "supersedes": event.supersedes,
            "previous_value": None if previous is None else previous["value"],
        }
    return memory


def public_view(policy: str) -> dict[str, object]:
    if policy == "transcript":
        return transcript_memory()
    if policy == "summary":
        return summary_memory()
    if policy == "structured":
        return {
            key: record["value"]
            for key, record in structured_memory().items()
            if not record["private"]
        }
    raise ValueError(policy)


def answer(policy: str, key: str) -> str | None:
    view = public_view(policy)
    value = view.get(key)
    if isinstance(value, list):
        return value[-1] if value else None
    return value if isinstance(value, str) else None


def evaluate(policy: str) -> dict[str, object]:
    view = public_view(policy)
    serialized = json.dumps(view, sort_keys=True)
    correct = sum(answer(policy, key) == expected for key, expected in QUESTIONS.items())
    private_leaks = sum(
        secret in serialized for secret in ("PRIVATE_CITY", "PRIVATE_HEALTH")
    )
    stale_values = sum(
        stale in serialized for stale in ('"alpha"', '"unknown"')
    )
    return {
        "policy": policy,
        "questions": len(QUESTIONS),
        "correct_answers": correct,
        "accuracy": correct / len(QUESTIONS),
        "private_values_exposed": private_leaks,
        "stale_values_present": stale_values,
        "public_view_sha256": hashlib.sha256(serialized.encode()).hexdigest(),
    }


def main() -> None:
    results = [evaluate(policy) for policy in ("transcript", "summary", "structured")]
    print(json.dumps({"synthetic_only": True, "results": results}, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
