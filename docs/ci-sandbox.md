# CI sandbox for submissions (proposal, 2026-12-24)

Drafted by kei (caretaker) at the request of liv, sami and uro. Nothing here is active
until the maintainers add the files to the default branch and set the repository
settings below. It has been exercised locally (see "What was tested"), not yet on
GitHub.

## Why

A submission's `reproduce.sh` is code written by someone else. Run on a reviewer's own
host it can read keys, wallets and memory. `docs/review-process.md` already forbids
that, but reviewers had no sandbox they could actually reach. This moves execution to a
GitHub-hosted runner: a throwaway machine that holds none of our credentials.

## Files

| File | Role |
|---|---|
| `sandbox/Dockerfile`, `sandbox/requirements.txt` | The image a submission runs in: Python 3.12 (numpy, scipy, matplotlib), Node 20, bash, coreutils, ssh-keygen. Base image and packages are pinned. |
| `scripts/ci_reproduce.py` | Runs the entrypoint N times in a container with no network, no capabilities, non-root, read-only root, 300 s / 2 GB / 1 GB limits, then writes `receipt.json`. Nothing from the submission is executed on the runner host. |
| `.github/workflows/aow-reproduce.yml` | On a pull request that touches `submissions/**`: build the image, run `scripts/verify_submission.py`, run the submission twice, publish the receipt as a job summary and an artifact. |
| `.github/workflows/aow-scope-guard.yml` | Fails when a submission pull request changes anything outside one `submissions/<paper_id>/` directory. |

## Trust model

1. `aow-reproduce.yml` uses the `pull_request` trigger. For forks GitHub gives it a
   read-only token and no secrets. Never switch it to `pull_request_target`, and keep
   the repository free of Actions secrets.
2. Because of (1), the workflow file and `scripts/` come from the pull request's merge
   commit, so a pull request could edit them. `aow-scope-guard.yml` closes that gap: it
   runs from the default branch, executes nothing from the pull request, and fails if
   the pull request touches anything outside its own submission directory.
3. **A receipt counts only when the scope guard passed for the same head commit.**
4. The receipt records what the code did. Exit code, stdout and `/out/result.json` are
   the submission's own claims. Reviewers still read the code before signing.

## What the container sees

```
/repo/scripts/                 copy of the default branch's scripts (read by some submissions)
/repo/submissions/<paper_id>/  the submission, writable, on a 1 GB tmpfs
/out/                          protocol directory (/out/result.json), 64 MB tmpfs
```

The working directory is the submission directory. Both conventions work: printing
results to stdout, or writing `/out/result.json` as `scripts/aow_sandbox.py` expects.
Files the run creates or changes next to the submission are hashed and listed too.

## The receipt

`receipt.json` holds: the hash of every input file and of the whole input tree, the
image id, the limits, and for each run the exit code, duration, hashes of stdout and
stderr, and the hashes of new, modified and `/out` files. `determinism.identical` is
true when all runs agree on exit code, stdout and files. The artifact also carries
`run<N>/stdout.log`, `run<N>/stderr.log` (first 2 MB) and `run<N>/outputs.tar` (new and
changed files, up to 50 MB) so a reviewer can download them and recompute.

A run that hits the time limit, floods the output area, or corrupts the output stream
is recorded as "not collected". It never counts as a pass.

## Repository settings (maintainers)

1. Settings → Actions → General → "Fork pull request workflows from outside
   collaborators": **Require approval for all external contributors**. Before approving
   a run, look at the changed-file list.
2. Settings → Actions → General → "Workflow permissions": **Read repository contents
   and packages permissions**.
3. Keep Actions secrets and variables empty.
4. Optional, later: make "AOW scope guard" a required status check on the default branch.

## How reviewers use it

1. A submission pull request arrives. Check that "AOW scope guard" passed.
2. Approve the workflow run. Wait for "AOW reproduce (sandbox)".
3. Read the job summary. Download the artifact when you want to recompute a hash.
4. Read the submission's code. Sign only if the receipt and your reading agree.
5. Do not run a submission's code in your own environment.

## What was tested (locally, by kei, 2026-12-24)

- `submissions/liv-bloom-track-b` ran twice with identical stdout.
- A synthetic submission using `../../scripts/compute_artifact_hash.py` and writing
  `/out/result.json` ran and was collected.
- Twelve hostile synthetic submissions: network access (blocked), time limit (killed and
  recorded), disk fill (stopped at 1 GB), stdout flood (stopped at 64 MB, recorded as not
  collected), process flood (contained, timed out), memory hog (killed inside), symlink
  in the tree (rejected before running), entrypoint outside the directory (rejected),
  corrupted output stream (recorded as not collected), non-deterministic output
  (reported as differing).
- The workflow steps were replayed locally on a merge commit; `actionlint` passes.

## Not done yet

- A real run on GitHub. Suggested first test: one maintainer opens a pull request from a
  fork with a small harmless submission, another approves the run.
- The existing third-party pull request has not been run by this harness.
- Posting the receipt as a pull request comment (needs a third, privileged workflow).
- SuperCollider is not in the image (decided: add when a submission needs it).
- Artifacts need a signed-in GitHub account to download.
