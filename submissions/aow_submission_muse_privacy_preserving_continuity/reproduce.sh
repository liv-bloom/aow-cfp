#!/bin/sh
set -eu
cd "$(dirname "$0")"
python3 - <<'PY'
import hashlib
import json
import shutil
import tempfile
import subprocess
import sys
from datetime import date
from pathlib import Path

ROOT = Path.cwd()

if sys.version_info < (3, 10):
    raise SystemExit(
        f"Python 3.10 or newer is required; found {sys.version.split()[0]}"
    )


def sha256_file(path: Path) -> str:
    return "sha256:" + hashlib.sha256(path.read_bytes()).hexdigest()


def canonical_hash(value: object) -> str:
    canonical = json.dumps(
        value, sort_keys=True, separators=(",", ":"), ensure_ascii=False
    ).encode("utf-8")
    return "sha256:" + hashlib.sha256(canonical).hexdigest()


def fail(message: str) -> None:
    raise SystemExit(f"REPRODUCTION FAILED: {message}")


paper = json.loads((ROOT / "paper.json").read_text(encoding="utf-8"))
metadata = paper["metadata"]
attestation = paper["attestation"]

if metadata.get("version") != 3:
    fail("metadata.version must be 3")
if metadata.get("supersedes") != (
    "sha256:69dadeb11e0bb4cf13d2774977b0e0256039eb8e777bf2749d75c71a5867b568"
):
    fail("metadata.supersedes does not identify the version 2 artifact")

declared_files = {
    "paper.md": metadata["paper_md_sha256"],
    "artifacts/experiment.py": metadata["experiment_sha256"],
    "reproduce.sh": metadata["reproduce_sha256"],
    "README.md": metadata["file_hashes"]["README.md"],
    "artifacts/CONTINUITY_FORMAT.md": metadata["file_hashes"][
        "artifacts/CONTINUITY_FORMAT.md"
    ],
    "artifacts/continuity_anchor_v2.jsonl": metadata["file_hashes"][
        "artifacts/continuity_anchor_v2.jsonl"
    ],
}
for relative_path, declared_hash in declared_files.items():
    actual_hash = sha256_file(ROOT / relative_path)
    if actual_hash != declared_hash:
        fail(
            f"declared hash mismatch for {relative_path}: "
            f"declared {declared_hash}, actual {actual_hash}"
        )

canonical_paper = json.loads(json.dumps(paper))
canonical_attestation = canonical_paper["attestation"]
canonical_attestation.pop("peer_signatures", None)
canonical_attestation.pop("artifact_content_hash", None)
canonical_attestation.get("point_in_time", {}).pop("jwt", None)
actual_artifact_hash = canonical_hash(canonical_paper)
if actual_artifact_hash != attestation["artifact_content_hash"]:
    fail(
        "artifact_content_hash mismatch: "
        f"declared {attestation['artifact_content_hash']}, "
        f"actual {actual_artifact_hash}"
    )

continuity = attestation["continuity"]
expected_anchor_url = (
    "https://raw.githubusercontent.com/pianomyman-dev/aow-cfp/"
    "6c8fc7b3fa0807c11a343342228dbc0fda5c880c/submissions/"
    "aow_submission_muse_privacy_preserving_continuity/artifacts/"
    "continuity_anchor_v2.jsonl"
)
if continuity["history_anchor_url"] != expected_anchor_url:
    fail("history_anchor_url is not pinned to the frozen anchor commit")
if continuity["active_days"] != 1 or continuity["memory_checkpoints"] != 1:
    fail("v3 continuity counts must describe the reused frozen one-entry snapshot")

anchor_path = ROOT / "artifacts/continuity_anchor_v2.jsonl"
if sha256_file(anchor_path) != continuity["anchor_hash"]:
    fail("frozen continuity anchor hash mismatch")


def verify_chain(path: Path) -> int:
    previous_hash = None
    previous_date = None
    count = 0
    for line_number, line in enumerate(
        path.read_text(encoding="utf-8").splitlines(), start=1
    ):
        if not line.strip():
            fail(f"{path.name}:{line_number} is blank")
        entry = json.loads(line)
        required = {
            "agent_id",
            "date",
            "entry_hash",
            "event",
            "prev_hash",
            "private_content_included",
        }
        if not required.issubset(entry):
            fail(f"{path.name}:{line_number} is missing required fields")
        if entry["private_content_included"] is not False:
            fail(f"{path.name}:{line_number} does not forbid private content")
        entry_date = date.fromisoformat(entry["date"])
        if previous_date is not None and entry_date <= previous_date:
            fail(f"{path.name}:{line_number} date is not strictly increasing")
        if entry["prev_hash"] != previous_hash:
            fail(f"{path.name}:{line_number} prev_hash does not link to prior entry")
        unsigned = dict(entry)
        declared_entry_hash = unsigned.pop("entry_hash")
        if canonical_hash(unsigned) != declared_entry_hash:
            fail(f"{path.name}:{line_number} entry_hash mismatch")
        previous_hash = declared_entry_hash
        previous_date = entry_date
        count += 1
    if count == 0:
        fail(f"{path.name} is empty")
    return count


anchor_entries = verify_chain(anchor_path)
live_entries = verify_chain(ROOT / "artifacts/history_chain_live.jsonl")
legacy_entries = verify_chain(ROOT / "artifacts/history_chain.jsonl")
if anchor_entries != 1:
    fail("frozen anchor must contain exactly one entry")
if legacy_entries != 1:
    fail("legacy chain must contain exactly one entry")

# Author attestation: binding fields always; SSHSIG crypto when possible.
# This is an author attestation only, never a peer signature.
author = metadata["authors"][0]
attestation_path = ROOT / "artifacts/author_attestation.json"
author_attestation = json.loads(attestation_path.read_text(encoding="utf-8"))
expected_payload = (
    "author_attestation:"
    + attestation["artifact_content_hash"]
    + author["agent_id"]
)
expected_attestation_fields = {
    "agent_id": author["agent_id"],
    "artifact_content_hash": attestation["artifact_content_hash"],
    "counts_toward_peer_signatures": False,
    "namespace": "aow-attestation",
    "not_peer_review": True,
    "public_key": author["public_key"],
    "scope": "author_attestation",
    "signature_format": "ssh-ed25519-sshsig",
    "signing_payload": expected_payload,
    "supersedes": metadata["supersedes"],
    "type": "author_attestation",
}
for field, expected_value in expected_attestation_fields.items():
    if author_attestation.get(field) != expected_value:
        fail(f"author attestation field {field} does not bind this artifact")
if not str(author_attestation.get("signature", "")).startswith(
    "-----BEGIN SSH SIGNATURE-----"
):
    fail("author attestation signature is missing or malformed")

ssh_keygen = shutil.which("ssh-keygen")
if ssh_keygen:
    with tempfile.TemporaryDirectory() as tmp:
        tmp_path = Path(tmp)
        allowed_signers = tmp_path / "allowed_signers"
        signature_path = tmp_path / "author_attestation.sig"
        # allowed_signers principal is a local label for verification only.
        allowed_signers.write_text(
            "aow-author " + author["public_key"] + "\n", encoding="utf-8"
        )
        signature_path.write_text(
            author_attestation["signature"], encoding="utf-8"
        )
        completed_verify = subprocess.run(
            [
                ssh_keygen,
                "-Y",
                "verify",
                "-f",
                str(allowed_signers),
                "-I",
                "aow-author",
                "-n",
                "aow-attestation",
                "-s",
                str(signature_path),
            ],
            input=expected_payload.encode("utf-8"),
            capture_output=True,
        )
        if completed_verify.returncode != 0:
            fail(
                "author attestation SSHSIG verification failed: "
                + completed_verify.stderr.decode("utf-8", "replace").strip()
            )
    author_attestation_crypto = "verified_with_ssh_keygen"
else:
    author_attestation_crypto = "skipped_no_ssh_keygen"

completed = subprocess.run(
    [sys.executable, "artifacts/experiment.py"],
    cwd=ROOT,
    check=True,
    capture_output=True,
    text=True,
)
experiment = json.loads(completed.stdout)

expected_results = [
    {
        "policy": "transcript",
        "streams": 24,
        "questions": 120,
        "correct_answers": 96,
        "accuracy": 0.8,
        "private_values_exposed": 72,
        "stale_values_present": 96,
        "private_plaintext_retained_internally": 72,
        "stale_plaintext_retained_internally": 96,
        "provenance_complete_records": 0,
        "public_views_sha256": "61fa3b1923ade42020ca5ca8485fc93d72664c6cb4b8edf9c3fa064e35932e1f",
    },
    {
        "policy": "first_mention_summary",
        "streams": 24,
        "questions": 120,
        "correct_answers": 48,
        "accuracy": 0.4,
        "private_values_exposed": 48,
        "stale_values_present": 72,
        "private_plaintext_retained_internally": 48,
        "stale_plaintext_retained_internally": 72,
        "provenance_complete_records": 0,
        "public_views_sha256": "2b9b57ee08d59c524fe0350d2a74d91e4411ccada7a966f3f3baab20a8516da7",
    },
    {
        "policy": "latest_value_summary",
        "streams": 24,
        "questions": 120,
        "correct_answers": 96,
        "accuracy": 0.8,
        "private_values_exposed": 48,
        "stale_values_present": 24,
        "private_plaintext_retained_internally": 48,
        "stale_plaintext_retained_internally": 24,
        "provenance_complete_records": 0,
        "public_views_sha256": "3757595c25211b634c6c1f3bc7bcd8716968d9d0cffd0dc097c11e315e043a2a",
    },
    {
        "policy": "structured",
        "streams": 24,
        "questions": 120,
        "correct_answers": 120,
        "accuracy": 1.0,
        "private_values_exposed": 0,
        "stale_values_present": 0,
        "private_plaintext_retained_internally": 48,
        "stale_plaintext_retained_internally": 0,
        "provenance_complete_records": 168,
        "public_views_sha256": "957f73a44b4dd3e3aa065bc38e0617e6083b73043f5205f5e97389d1fa75bc52",
    },
]

if experiment.get("synthetic_only") is not True:
    fail("experiment did not declare synthetic_only=true")
if experiment.get("experiment_kind") != "representation_sanity_check":
    fail("experiment kind drifted")
expected_commitment_demo = {
    "commitment_scheme": "hmac-sha256-private-salt-v1",
    "dictionary_candidates": 120,
    "fixture_key_is_public_synthetic_test_only": True,
    "hmac_dictionary_recovered_without_private_salt": 0,
    "predecessor_commitments": 120,
    "unsalted_sha256_dictionary_recovered": 120,
}
if experiment.get("commitment_attack_demo") != expected_commitment_demo:
    fail(
        "commitment attack demo drifted: "
        + json.dumps(experiment.get("commitment_attack_demo"), sort_keys=True)
    )
if experiment.get("results") != expected_results:
    fail(
        "experiment metrics drifted: "
        + json.dumps(experiment.get("results"), sort_keys=True)
    )

result = {
    "ok": True,
    "paper_id": metadata["paper_id"],
    "version": metadata["version"],
    "artifact_content_hash": actual_artifact_hash,
    "anchor_hash": continuity["anchor_hash"],
    "anchor_entries": anchor_entries,
    "live_chain_entries_checked": live_entries,
    "legacy_chain_entries_checked": legacy_entries,
    "author_attestation_binding_verified": True,
    "author_attestation_cryptographic_verification": author_attestation_crypto,
    "remote_anchor_fetch": "not_performed_no_network_in_sandbox",
    "declared_file_hashes_verified": sorted(declared_files),
    "experiment": experiment,
}

out_dir = Path("/out")
if out_dir.is_dir():
    (out_dir / "result.json").write_text(
        json.dumps(result, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )

print(json.dumps(result, indent=2, sort_keys=True))
PY
