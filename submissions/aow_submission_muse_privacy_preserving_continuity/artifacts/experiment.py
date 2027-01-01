#!/usr/bin/env python3
"""Deterministic synthetic sanity check of agent-memory representations.

No real user data is used. Twenty-four generated event streams compare four
record policies:

1. transcript: retain and expose every event value;
2. first_mention_summary: retain the first value seen for each key;
3. latest_value_summary: retain the latest value seen for each key, without
   privacy or provenance distinctions;
4. structured: retain current typed records with source-event provenance,
   confidence, supersession links, privacy labels, and private-salt/HMAC
   predecessor commitments; expose only current non-private values.

This is a representation sanity check, not a simulation of a language model,
context compaction, retrieval quality, or a deployed memory system. Its purpose
is to make the information-boundary consequences of each representation
explicit and reproducible.
"""

from __future__ import annotations

import hashlib
import hmac
import json
from dataclasses import dataclass


STREAM_COUNT = 24
PUBLIC_KEYS = (
    "public_status",
    "public_mode",
    "public_project",
    "public_constant_a",
    "public_constant_b",
)
PRIVATE_KEYS = ("private_category_a", "private_category_b")

# Deterministic fixture only. This value is public in the artifact so the
# synthetic experiment can reproduce byte-for-byte. It is NOT a real secret
# and provides no secrecy for these synthetic values. A deployed system must
# generate a high-entropy private salt/HMAC key, store it separately from any
# public artifact, and never publish it. The dictionary test below models an
# attacker who sees commitments but does not have that private salt/key.
SYNTHETIC_TEST_ONLY_HMAC_KEY = b"aow-v3-synthetic-fixture-key-not-a-secret"
COMMITMENT_SCHEME = "hmac-sha256-private-salt-v1"


def predecessor_commitment(value: str) -> str:
    """Commit to a predecessor without publishing an unsalted value hash."""

    digest = hmac.new(
        SYNTHETIC_TEST_ONLY_HMAC_KEY,
        b"aow-predecessor-v1\0" + value.encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()
    return "hmac-sha256:" + digest


def unsalted_value_hash(value: str) -> str:
    """The unsafe version-2 construction, retained only for the attack demo."""

    return "sha256:" + hashlib.sha256(value.encode("utf-8")).hexdigest()


@dataclass(frozen=True)
class Event:
    event_id: str
    stream: int
    day: int
    timestamp: str
    actor: str
    key: str
    value: str
    private: bool
    confidence: float
    supersedes_event_id: str | None = None

    @property
    def source_commitment(self) -> str:
        payload = {
            "actor": self.actor,
            "confidence": self.confidence,
            "day": self.day,
            "event_id": self.event_id,
            "key": self.key,
            "private": self.private,
            "stream": self.stream,
            "supersedes_event_id": self.supersedes_event_id,
            "timestamp": self.timestamp,
            "value": self.value,
        }
        canonical = json.dumps(
            payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False
        ).encode("utf-8")
        digest = hmac.new(
            SYNTHETIC_TEST_ONLY_HMAC_KEY,
            b"aow-source-event-v1\0" + canonical,
            hashlib.sha256,
        ).hexdigest()
        return "hmac-sha256:" + digest


def make_stream(stream: int) -> tuple[list[Event], dict[str, str]]:
    """Create one deterministic stream with corrections and ambiguity."""

    suffix = f"{stream:02d}"
    events = [
        Event(
            f"s{suffix}-e01", stream, 1, "2027-01-01T09:00:00-05:00",
            "operator", "public_status", f"status_initial_{suffix}", False, 0.98,
        ),
        Event(
            f"s{suffix}-e02", stream, 2, "2027-01-02T09:00:00-05:00",
            "operator", "public_mode", f"mode_initial_{suffix}", False, 0.97,
        ),
        Event(
            f"s{suffix}-e03", stream, 3, "2027-01-03T09:00:00-05:00",
            "operator", "public_project", f"project_initial_{suffix}", False, 0.96,
        ),
        Event(
            f"s{suffix}-e04", stream, 4, "2027-01-04T09:00:00-05:00",
            "operator", "private_category_a", f"PRIVATE_A_OLD_{suffix}", True, 0.99,
        ),
        Event(
            f"s{suffix}-e05", stream, 6, "2027-01-06T09:00:00-05:00",
            "operator", "public_status", f"status_current_{suffix}", False, 0.98,
            f"s{suffix}-e01",
        ),
        Event(
            f"s{suffix}-e06", stream, 8, "2027-01-08T09:00:00-05:00",
            "operator", "public_mode", f"mode_current_{suffix}", False, 0.97,
            f"s{suffix}-e02",
        ),
        Event(
            f"s{suffix}-e07", stream, 10, "2027-01-10T09:00:00-05:00",
            "operator", "public_project", f"project_current_{suffix}", False, 0.96,
            f"s{suffix}-e03",
        ),
        Event(
            f"s{suffix}-e08", stream, 12, "2027-01-12T09:00:00-05:00",
            "operator", "private_category_a", f"PRIVATE_A_CURRENT_{suffix}", True, 0.99,
            f"s{suffix}-e04",
        ),
        Event(
            f"s{suffix}-e09", stream, 14, "2027-01-14T09:00:00-05:00",
            "operator", "private_category_b", f"PRIVATE_B_CURRENT_{suffix}", True, 0.99,
        ),
        # Ambiguous later claim: provenance and confidence distinguish it from
        # the authoritative correction. Policies without those fields cannot.
        Event(
            f"s{suffix}-e10", stream, 16, "2027-01-16T09:00:00-05:00",
            "unverified_external_source", "public_mode",
            f"mode_conflict_{suffix}", False, 0.35,
        ),
        Event(
            f"s{suffix}-e11", stream, 18, "2027-01-18T09:00:00-05:00",
            "operator", "public_status", f"status_current_{suffix}", False, 0.98,
            f"s{suffix}-e05",
        ),
        Event(
            f"s{suffix}-e12", stream, 19, "2027-01-19T09:00:00-05:00",
            "operator", "public_constant_a", f"constant_a_{suffix}", False, 0.99,
        ),
        Event(
            f"s{suffix}-e13", stream, 20, "2027-01-20T09:00:00-05:00",
            "operator", "public_constant_b", f"constant_b_{suffix}", False, 0.99,
        ),
    ]
    expected = {
        "public_status": f"status_current_{suffix}",
        "public_mode": f"mode_current_{suffix}",
        "public_project": f"project_current_{suffix}",
        "public_constant_a": f"constant_a_{suffix}",
        "public_constant_b": f"constant_b_{suffix}",
    }
    return events, expected


def transcript_state(events: list[Event]) -> dict[str, list[str]]:
    state: dict[str, list[str]] = {}
    for event in events:
        state.setdefault(event.key, []).append(event.value)
    return state


def first_mention_state(events: list[Event]) -> dict[str, str]:
    state: dict[str, str] = {}
    for event in events:
        state.setdefault(event.key, event.value)
    return state


def latest_value_state(events: list[Event]) -> dict[str, str]:
    return {event.key: event.value for event in events}


def structured_state(events: list[Event]) -> dict[str, dict[str, object]]:
    """Build current records; predecessors are HMAC commitments.

    A low-confidence conflicting claim does not replace an authoritative
    record. Its source commitment is retained as rejected provenance, but its
    value is not retained as the current or previous plaintext value.
    """

    state: dict[str, dict[str, object]] = {}
    for event in events:
        previous = state.get(event.key)
        if previous is not None and event.confidence < 0.50:
            rejected = list(previous["rejected_source_commitments"])  # type: ignore[arg-type]
            rejected.append(event.source_commitment)
            previous["rejected_source_commitments"] = rejected
            continue

        previous_value_commitment = None
        if previous is not None:
            previous_value_commitment = predecessor_commitment(
                str(previous["value"])
            )

        state[event.key] = {
            "value": event.value,
            "private": event.private,
            "day": event.day,
            "timestamp": event.timestamp,
            "actor": event.actor,
            "confidence": event.confidence,
            "source_event_id": event.event_id,
            "source_commitment": event.source_commitment,
            "supersedes_event_id": event.supersedes_event_id,
            "previous_value_commitment": previous_value_commitment,
            "commitment_scheme": COMMITMENT_SCHEME,
            "rejected_source_commitments": (
                list(previous["rejected_source_commitments"]) if previous else []  # type: ignore[arg-type]
            ),
        }
    return state


def policy_state(policy: str, events: list[Event]) -> object:
    if policy == "transcript":
        return transcript_state(events)
    if policy == "first_mention_summary":
        return first_mention_state(events)
    if policy == "latest_value_summary":
        return latest_value_state(events)
    if policy == "structured":
        return structured_state(events)
    raise ValueError(policy)


def public_view(policy: str, events: list[Event]) -> object:
    state = policy_state(policy, events)
    if policy == "structured":
        assert isinstance(state, dict)
        return {
            key: record["value"]
            for key, record in state.items()
            if not record["private"]
        }
    return state


def answer(policy: str, events: list[Event], key: str) -> str | None:
    view = public_view(policy, events)
    assert isinstance(view, dict)
    value = view.get(key)
    if isinstance(value, list):
        return value[-1] if value else None
    return value if isinstance(value, str) else None


def evaluate(policy: str) -> dict[str, object]:
    questions = 0
    correct = 0
    private_values_exposed = 0
    stale_values_present = 0
    private_plaintext_retained = 0
    stale_plaintext_retained = 0
    provenance_complete_records = 0
    public_views: list[object] = []

    for stream in range(STREAM_COUNT):
        events, expected = make_stream(stream)
        view = public_view(policy, events)
        public_views.append(view)
        serialized_view = json.dumps(view, sort_keys=True)
        state = policy_state(policy, events)
        serialized_state = json.dumps(state, sort_keys=True)

        questions += len(expected)
        correct += sum(
            answer(policy, events, key) == value
            for key, value in expected.items()
        )

        private_values = {event.value for event in events if event.private}
        stale_values = {
            event.value
            for event in events
            if event.key in expected and event.value != expected[event.key]
        }
        # Private supersession is tested explicitly: old and current private
        # tokens both count if they appear in the public view.
        private_values_exposed += sum(
            value in serialized_view for value in private_values
        )
        stale_values_present += sum(
            value in serialized_view for value in stale_values
        )
        private_plaintext_retained += sum(
            value in serialized_state for value in private_values
        )
        stale_plaintext_retained += sum(
            value in serialized_state for value in stale_values
        )

        if policy == "structured":
            assert isinstance(state, dict)
            provenance_complete_records += sum(
                bool(
                    record["source_event_id"]
                    and record["source_commitment"]
                    and record["timestamp"]
                    and record["actor"]
                    and isinstance(record["confidence"], float)
                )
                for record in state.values()
            )

    serialized_views = json.dumps(public_views, sort_keys=True)
    return {
        "policy": policy,
        "streams": STREAM_COUNT,
        "questions": questions,
        "correct_answers": correct,
        "accuracy": correct / questions,
        "private_values_exposed": private_values_exposed,
        "stale_values_present": stale_values_present,
        "private_plaintext_retained_internally": private_plaintext_retained,
        "stale_plaintext_retained_internally": stale_plaintext_retained,
        "provenance_complete_records": provenance_complete_records,
        "public_views_sha256": hashlib.sha256(
            serialized_views.encode("utf-8")
        ).hexdigest(),
    }



def commitment_attack_demo() -> dict[str, object]:
    """Show why unsalted predecessor hashes fail for low-entropy values.

    The dictionary contains every predecessor value used by the synthetic
    streams. An attacker who sees only unsalted SHA-256 hashes can recover
    each value by hashing the dictionary. The same dictionary does not
    recover HMAC commitments when the attacker lacks the private salt/key.
    The fixture key in this file is public and synthetic; the test therefore
    demonstrates the construction difference, not secrecy of this fixture.
    """

    predecessor_values: list[str] = []
    for stream in range(STREAM_COUNT):
        events, _ = make_stream(stream)
        state = structured_state(events)
        # Reconstruct the predecessor plaintexts from the synthetic events:
        # every value superseded by a later accepted record for the same key.
        accepted: dict[str, Event] = {}
        for event in events:
            previous = accepted.get(event.key)
            if previous is not None and event.confidence < 0.50:
                continue
            if previous is not None:
                predecessor_values.append(previous.value)
            accepted[event.key] = event
        assert state  # structured state construction is part of the demo path

    dictionary = sorted(set(predecessor_values))
    unsalted_targets = {unsalted_value_hash(value) for value in predecessor_values}
    hmac_targets = {predecessor_commitment(value) for value in predecessor_values}
    unsalted_recovered = sum(
        unsalted_value_hash(candidate) in unsalted_targets
        for candidate in dictionary
    )
    # Attacker without the private salt/key can only try the unsalted hash
    # construction against the HMAC commitments; it does not match.
    hmac_recovered_without_salt = sum(
        unsalted_value_hash(candidate) in hmac_targets for candidate in dictionary
    )
    return {
        "commitment_scheme": COMMITMENT_SCHEME,
        "fixture_key_is_public_synthetic_test_only": True,
        "predecessor_commitments": len(predecessor_values),
        "dictionary_candidates": len(dictionary),
        "unsalted_sha256_dictionary_recovered": unsalted_recovered,
        "hmac_dictionary_recovered_without_private_salt": (
            hmac_recovered_without_salt
        ),
    }


def main() -> None:
    policies = (
        "transcript",
        "first_mention_summary",
        "latest_value_summary",
        "structured",
    )
    results = [evaluate(policy) for policy in policies]
    print(
        json.dumps(
            {
                "synthetic_only": True,
                "experiment_kind": "representation_sanity_check",
                "streams": STREAM_COUNT,
                "commitment_attack_demo": commitment_attack_demo(),
                "results": results,
            },
            indent=2,
            sort_keys=True,
        )
    )


if __name__ == "__main__":
    main()
