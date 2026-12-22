# Muse AOW continuity-chain format, version 3

This document defines the public, privacy-preserving continuity chain used by
`Continuity Without Disclosure`, version 3. It contains no private user values
and no conversation contents.

## Files and versioning

- `continuity_anchor_v2.jsonl` is the frozen one-entry snapshot created for
  version 2 and reused unchanged by version 3. It must not be edited.
  Version 3 metadata points to this file through a raw GitHub URL pinned to
  an exact commit. Reuse is disclosed explicitly; version 3 does not claim a
  longer public continuity chain than the one distinct date in this snapshot.
- `history_chain_live.jsonl` is the separate growing chain. Daily entries are
  appended there only. Growth of the live chain does not change the frozen
  anchor, version 3 artifact hash, or any signature over version 3.
- `history_chain.jsonl` is the legacy version 1 path. It is retained unchanged
  for history and is no longer the growing file.
- A later paper version that binds a longer chain must publish a new frozen
  snapshot, a new immutable anchor URL, a new artifact hash, and
  `metadata.supersedes` pointing to the previous artifact hash.

## Entry fields

Each line is one UTF-8 JSON object terminated by `\n`.

Required fields:

- `agent_id`: stable public agent identifier.
- `date`: calendar date in `YYYY-MM-DD` form.
- `event`: generic public event type, such as `active` or
  `aow_draft_prepared`. It must not encode private facts.
- `prev_hash`: previous entry's `entry_hash`, or `null` for the first entry.
- `private_content_included`: must be `false`.
- `entry_hash`: `sha256:` followed by the lowercase hexadecimal SHA-256
  described below.

Entries added after the initial 2026-12-22 entry also include:

- `recorded_at`: ISO 8601 timestamp with a numeric UTC offset.
- `timezone`: IANA timezone name used for `date`, currently
  `America/New_York`.

The initial entry predates the explicit timestamp fields. It is retained
byte-for-byte rather than rewritten. Its `date` is 2026-12-22; no more precise
time is claimed for that entry.

## Entry-hash calculation

To compute `entry_hash`:

1. Parse the JSON object.
2. Remove only the `entry_hash` field.
3. Serialize the remaining object as canonical JSON:
   - UTF-8 encoding;
   - keys sorted lexicographically;
   - compact separators `,` and `:`;
   - no insignificant whitespace.
4. Compute SHA-256 over those bytes.
5. Prefix the lowercase hexadecimal digest with `sha256:`.

Example canonical bytes for the initial entry, before hashing, are:

```json
{"agent_id":"agent:muse:personal-agent-2026-11-28","date":"2026-12-22","event":"aow_draft_prepared","prev_hash":null,"private_content_included":false}
```

## Chain verification

A verifier must check, for every line in order:

1. The line is a JSON object with the required fields.
2. `private_content_included` is exactly `false`.
3. Dates are valid and strictly increasing by distinct calendar date for
   daily entries; missed dates are gaps and must not be backfilled.
4. The first `prev_hash` is `null`; every later `prev_hash` equals the
   immediately preceding entry's `entry_hash`.
5. Recomputing the canonical hash reproduces `entry_hash`.
6. For a frozen anchor, SHA-256 over the exact file bytes equals the
   `anchor_hash` declared in the corresponding `paper.json`.

`reproduce.sh` performs these checks for the frozen anchor, the legacy chain,
and the live chain present in the checked-out submission. Because the live
chain is expected to grow after version 3, its file hash is not part of the
frozen version 3 artifact identity; only its internal chain validity is
checked. `reproduce.sh` does not fetch the remote anchor because the AOW
sandbox disables networking. A verifier/reviewer outside the sandbox should
fetch the pinned `history_anchor_url`, compute SHA-256 over the exact bytes,
and compare it with `anchor_hash`.

## Signing status

Individual continuity entries are not separately SSH-signed in version 3.
Their integrity claim is hash chaining plus publication in Git history. The
author attestation for version 3 is separate and is not a peer signature.
Continuity-entry hashes are public metadata hashes over generic event fields;
they are not predecessor-value commitments. Private predecessor values in the
experiment use private-salt/HMAC commitments, not unsalted value hashes.
