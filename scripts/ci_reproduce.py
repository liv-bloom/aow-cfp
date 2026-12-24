"""
---
name: aow-ci-reproduce
description: Run one AOW submission N times in a no-network Docker sandbox on a CI runner and write a receipt (hashes of inputs, outputs, logs) for reviewers.
created: 2026-12-24
---

What this does, and what it deliberately does not do:

* The submission directory is UNTRUSTED DATA. This script never imports, sources or
  executes anything from it on the host. The entrypoint runs only inside a container
  with no network, no capabilities, a read-only root, a non-root user and hard limits.
* The container sees a copy of the repository layout:
      /repo/scripts/               (from the trusted checkout)
      /repo/submissions/<paper_id> (the submission)
  on a size-capped tmpfs, so a submission may write next to its own files and may call
  ../../scripts/*.py the way existing submissions do. /out is the protocol directory
  (/out/result.json), as in scripts/aow_sandbox.py.
* Everything the run produced leaves the container as one tar stream. The host only
  hashes it; nothing from it is ever extracted to disk as a file tree or executed.
* The receipt records what happened. It does not decide eligibility: stdout, exit code
  and result.json are claims made by the submission's own code. Reviewers read them.

Exit code: 0 when the harness itself worked (even if the submission failed or was not
deterministic; that is in the receipt), 2 when the harness could not do its job.
"""

from __future__ import annotations

import argparse
import hashlib
import io
import json
import os
import re
import secrets
import shutil
import stat
import subprocess
import sys
import tarfile
import tempfile
import threading
import time
from pathlib import Path
from typing import Any

HARNESS_VERSION = "aow-ci-reproduce/1"
PAPER_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,99}$")
IMAGE_ID_RE = re.compile(r"^sha256:[0-9a-f]{64}$")

MAX_INPUT_FILES = 2_000
MAX_INPUT_BYTES = 100 * 1024 * 1024
MAX_OUTPUT_FILES = 5_000
MAX_LOG_BYTES = 2 * 1024 * 1024          # kept per log in the artifact
MAX_RESULT_BYTES = 1 * 1024 * 1024       # /out/result.json
MAX_OUTPUTS_TAR_BYTES = 50 * 1024 * 1024 # new/changed files kept for download
MAX_DIAG_BYTES = 16 * 1024
MAX_KEEP_BYTES = 8 * 1024 * 1024         # per file held in memory while hashing

# Runs as PID 1 in the container. Values come in through the environment and were
# validated on the host; nothing from the submission is interpolated into this text.
WRAPPER = r"""
set -u
umask 022
mkdir -p /out/.aow || exit 97
cp -R /src/. /repo/ || exit 97
cd "/repo/submissions/$AOW_PAPER_ID" || exit 97
bash --noprofile --norc -- "./$AOW_ENTRYPOINT" >/out/.aow/stdout.log 2>/out/.aow/stderr.log </dev/null
code=$?
kill -KILL -1 2>/dev/null
sleep 0.2
echo "$code" >/out/.aow/exit_code
cd / && exec tar -cf - out "repo/submissions/$AOW_PAPER_ID"
"""


class HarnessError(Exception):
    pass


def sha256_bytes(data: bytes) -> str:
    return "sha256:" + hashlib.sha256(data).hexdigest()


def validate_tree(root: Path) -> dict[str, str]:
    """Reject links and special files; return {relative path: sha256} of regular files."""
    manifest: dict[str, str] = {}
    total = 0
    for current, dirs, names in os.walk(root, followlinks=False):
        current_path = Path(current)
        for name in [*dirs, *names]:
            path = current_path / name
            mode = path.lstat().st_mode
            rel = path.relative_to(root).as_posix()
            if stat.S_ISLNK(mode):
                raise HarnessError(f"symlink rejected: {rel}")
            if not (stat.S_ISDIR(mode) or stat.S_ISREG(mode)):
                raise HarnessError(f"special file rejected: {rel}")
            if stat.S_ISREG(mode):
                size = path.stat().st_size
                total += size
                if len(manifest) + 1 > MAX_INPUT_FILES:
                    raise HarnessError(f"submission exceeds {MAX_INPUT_FILES} files")
                if total > MAX_INPUT_BYTES:
                    raise HarnessError(f"submission exceeds {MAX_INPUT_BYTES} bytes")
                digest = hashlib.sha256()
                fd = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
                with os.fdopen(fd, "rb") as handle:
                    for chunk in iter(lambda: handle.read(1 << 20), b""):
                        digest.update(chunk)
                manifest[rel] = "sha256:" + digest.hexdigest()
    return manifest


def load_entrypoint(submission: Path) -> tuple[str, str]:
    """Return (entrypoint, where it came from). Reads paper.json as data only."""
    source = "paper.json:reproducibility.entrypoint"
    entrypoint: Any = None
    paper_path = submission / "paper.json"
    if paper_path.is_file() and not paper_path.is_symlink():
        try:
            paper = json.loads(paper_path.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise HarnessError(f"cannot read valid paper.json: {exc}") from exc
        if isinstance(paper, dict) and isinstance(paper.get("reproducibility"), dict):
            entrypoint = paper["reproducibility"].get("entrypoint")
    if entrypoint is None:
        entrypoint, source = "reproduce.sh", "default:reproduce.sh"
    if not isinstance(entrypoint, str) or not entrypoint.strip() or "\x00" in entrypoint:
        raise HarnessError("no valid reproducibility.entrypoint")
    root = submission.resolve(strict=True)
    try:
        candidate = (root / entrypoint).resolve(strict=True)
        candidate.relative_to(root)
    except (OSError, ValueError) as exc:
        raise HarnessError("entrypoint is missing or escapes the submission directory") from exc
    if not candidate.is_file():
        raise HarnessError("entrypoint is not a regular in-tree file")
    rel = candidate.relative_to(root).as_posix()
    if not re.fullmatch(r"[A-Za-z0-9._/-]+", rel) or rel.startswith("-"):
        raise HarnessError("entrypoint path has unsupported characters")
    return rel, source


def stage(trusted: Path, submission: Path, paper_id: str, destination: Path) -> None:
    """Build the read-only source tree the container copies from."""
    scripts = trusted / "scripts"
    (destination / "submissions").mkdir(parents=True)
    if scripts.is_dir():
        shutil.copytree(scripts, destination / "scripts", symlinks=True)
        validate_tree(destination / "scripts")
    shutil.copytree(submission, destination / "submissions" / paper_id, symlinks=True)
    validate_tree(destination / "submissions" / paper_id)
    for current, dirs, names in os.walk(destination):
        os.chmod(current, 0o755)
        for name in names:
            path = Path(current) / name
            executable = path.stat().st_mode & 0o111
            os.chmod(path, 0o755 if executable else 0o644)


def capped_copy(stream, sink, limit: int, state: dict[str, Any]) -> None:
    """Drain stream into sink, keeping at most `limit` bytes; never stop reading."""
    kept = 0
    for chunk in iter(lambda: stream.read(1 << 16), b""):
        if kept < limit:
            piece = chunk[: limit - kept]
            sink.write(piece)
            kept += len(piece)
            if len(piece) < len(chunk):
                state["overflow"] = True
        else:
            state["overflow"] = True
    state["bytes"] = kept


def run_once(args: argparse.Namespace, staged: Path, paper_id: str, entrypoint: str,
             source_manifest: dict[str, str], run_dir: Path) -> dict[str, Any]:
    run_dir.mkdir(parents=True)
    name = f"aow-ci-{os.getpid()}-{secrets.token_hex(4)}"
    stream_limit = (args.disk_mb + 64 + 8) * 1024 * 1024
    command = [
        "docker", "run", "--pull", "never", "--name", name,
        "--network", "none",
        "--read-only",
        "--cap-drop", "ALL",
        "--security-opt", "no-new-privileges",
        "--user", "65534:65534",
        "--memory", args.memory, "--memory-swap", args.memory,
        "--cpus", args.cpus,
        "--pids-limit", str(args.pids),
        "--ulimit", "nofile=1024:1024",
        "--log-driver", "none",
        "--tmpfs", f"/repo:rw,exec,nosuid,nodev,size={args.disk_mb}m,mode=1777",
        "--tmpfs", "/out:rw,noexec,nosuid,nodev,size=64m,mode=1777",
        "--tmpfs", "/tmp:rw,noexec,nosuid,nodev,size=256m,mode=1777",
        "--mount", f"type=bind,src={staged},dst=/src,readonly",
        "--workdir", "/",
        "--env", "HOME=/tmp",
        "--env", f"AOW_PAPER_ID={paper_id}",
        "--env", f"AOW_ENTRYPOINT={entrypoint}",
        args.image,
        "bash", "--noprofile", "--norc", "-c", WRAPPER,
    ]
    record: dict[str, Any] = {"timed_out": False, "harness_error": None}
    started = time.monotonic()
    stream_path = run_dir / "stream.tar"
    out_state: dict[str, Any] = {}
    err_state: dict[str, Any] = {}
    diagnostic = io.BytesIO()
    with open(stream_path, "wb") as sink:
        process = subprocess.Popen(command, stdin=subprocess.DEVNULL,
                                   stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        readers = [
            threading.Thread(target=capped_copy, args=(process.stdout, sink, stream_limit, out_state)),
            threading.Thread(target=capped_copy, args=(process.stderr, diagnostic, MAX_DIAG_BYTES, err_state)),
        ]
        for reader in readers:
            reader.start()
        try:
            process.wait(timeout=args.timeout)
        except subprocess.TimeoutExpired:
            record["timed_out"] = True
            subprocess.run(["docker", "kill", name], stdin=subprocess.DEVNULL,
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=30)
            process.wait(timeout=30)
        finally:
            subprocess.run(["docker", "rm", "--force", name], stdin=subprocess.DEVNULL,
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=30)
        for reader in readers:
            reader.join(timeout=30)
    record["duration_s"] = round(time.monotonic() - started, 2)
    record["container_exit_code"] = process.returncode
    record["container_diagnostic"] = diagnostic.getvalue().decode("utf-8", "replace").strip()[-2000:]
    if record["timed_out"]:
        record["harness_error"] = f"container exceeded {args.timeout}s and was killed; no outputs collected"
        stream_path.unlink(missing_ok=True)
        return record
    if out_state.get("overflow"):
        record["harness_error"] = "output stream exceeded the size limit; outputs not collected"
        stream_path.unlink(missing_ok=True)
        return record
    try:
        collect(stream_path, paper_id, source_manifest, run_dir, record)
    except (tarfile.TarError, HarnessError, OSError, EOFError, ValueError) as exc:
        record["harness_error"] = f"cannot read the output stream: {exc}"
    stream_path.unlink(missing_ok=True)
    return record


def collect(stream_path: Path, paper_id: str, source_manifest: dict[str, str],
            run_dir: Path, record: dict[str, Any]) -> None:
    """Hash the run's files straight from the tar stream. Nothing is extracted as a tree."""
    tree_prefix = f"repo/submissions/{paper_id}/"
    files: dict[str, str] = {}
    out_files: dict[str, str] = {}
    skipped_special = 0
    kept_bytes = 0
    outputs_truncated = False
    logs: dict[str, bytes] = {}
    with tarfile.open(stream_path, mode="r|") as archive, \
            tarfile.open(run_dir / "outputs.tar", mode="w") as kept:
        for member in archive:
            name = member.name
            if name.startswith("/") or ".." in Path(name).parts:
                raise HarnessError(f"unsafe member name in output stream: {name[:120]!r}")
            if not member.isreg():
                if not member.isdir():
                    skipped_special += 1
                continue
            if len(files) + len(out_files) >= MAX_OUTPUT_FILES:
                raise HarnessError(f"run produced more than {MAX_OUTPUT_FILES} files")
            handle = archive.extractfile(member)
            digest = hashlib.sha256()
            # Small files are kept in memory (logs, result.json, the outputs tar);
            # large ones are only hashed, with the head kept in case it is a log.
            keep_whole = member.size <= MAX_KEEP_BYTES
            content = io.BytesIO()
            for chunk in iter(lambda: handle.read(1 << 20), b""):
                digest.update(chunk)
                if keep_whole:
                    content.write(chunk)
                elif content.tell() < MAX_LOG_BYTES:
                    content.write(chunk[: MAX_LOG_BYTES - content.tell()])
            value = "sha256:" + digest.hexdigest()
            if name.startswith("out/.aow/"):
                logs[name[len("out/.aow/"):]] = content.getvalue()
                if name in ("out/.aow/stdout.log", "out/.aow/stderr.log"):
                    record[Path(name).stem + "_sha256"] = value
                    record[Path(name).stem + "_bytes"] = member.size
                continue
            if name.startswith("out/"):
                out_files[name[len("out/"):]] = value
                kept_name = name
            elif name.startswith(tree_prefix):
                rel = name[len(tree_prefix):]
                files[rel] = value
                if source_manifest.get(rel) == value:
                    continue  # unchanged input, not an output
                kept_name = "submission/" + rel
            else:
                continue
            if keep_whole and kept_bytes + member.size <= MAX_OUTPUTS_TAR_BYTES:
                info = tarfile.TarInfo(kept_name)
                info.size = member.size
                info.mode = 0o644
                info.mtime = 0
                content.seek(0)
                kept.addfile(info, content)
                kept_bytes += member.size
            else:
                outputs_truncated = True
            if name == "out/result.json":
                if keep_whole and member.size <= MAX_RESULT_BYTES:
                    try:
                        value_json = json.loads(content.getvalue().decode("utf-8"))
                        record["result_json"] = value_json if isinstance(value_json, dict) else None
                    except (UnicodeDecodeError, json.JSONDecodeError):
                        record["result_json"] = None
                else:
                    record["result_json"] = None
    for log_name in ("stdout.log", "stderr.log"):
        (run_dir / log_name).write_bytes(logs.get(log_name, b"")[:MAX_LOG_BYTES])
    exit_text = logs.get("exit_code", b"").decode("ascii", "replace").strip()
    record["exit_code"] = int(exit_text) if re.fullmatch(r"\d{1,3}", exit_text) else None
    if record["exit_code"] is None:
        # e.g. the run filled /out, so the wrapper could not write the code.
        record["harness_error"] = "exit code was not recorded (output area full or tampered with)"
    record["out_files"] = dict(sorted(out_files.items()))
    record["new_files"] = {k: v for k, v in sorted(files.items()) if k not in source_manifest}
    record["modified_files"] = {k: v for k, v in sorted(files.items())
                                if k in source_manifest and source_manifest[k] != v}
    record["deleted_files"] = sorted(k for k in source_manifest if k not in files)
    record["skipped_special_entries"] = skipped_special
    record["outputs_tar_truncated"] = outputs_truncated


def compare(runs: list[dict[str, Any]]) -> dict[str, Any]:
    keys = ("exit_code", "stdout_sha256", "out_files", "new_files", "modified_files", "deleted_files")
    usable = [r for r in runs if not r.get("harness_error")]
    if len(usable) < 2:
        return {"compared_runs": len(usable), "identical": None,
                "note": "fewer than two usable runs; determinism not observed"}
    first = usable[0]
    differing = [k for k in keys if any(r.get(k) != first.get(k) for r in usable[1:])]
    return {"compared_runs": len(usable), "identical": not differing, "differing": differing}


def summary_markdown(receipt: dict[str, Any]) -> str:
    lines = [f"## AOW reproduction receipt: `{receipt['paper_id']}`", ""]
    lines.append(f"- harness: `{receipt['harness']}`, image `{receipt['image'][:19]}…`, "
                 f"network none, {receipt['limits']['timeout_s']}s, {receipt['limits']['memory']}")
    lines.append(f"- entrypoint: `{receipt['entrypoint']}` ({receipt['entrypoint_source']})")
    lines.append(f"- input files: {len(receipt['input_files'])}, input tree hash `{receipt['input_tree_sha256'][:23]}…`")
    for index, run in enumerate(receipt["runs"], 1):
        if run.get("harness_error"):
            lines.append(f"- run {index}: **not collected** ({run['harness_error']})")
        else:
            lines.append(f"- run {index}: exit code {run.get('exit_code')}, {run['duration_s']}s, "
                         f"stdout `{str(run.get('stdout_sha256'))[:23]}…`, "
                         f"{len(run.get('new_files', {}))} new / {len(run.get('modified_files', {}))} modified files, "
                         f"{len(run.get('out_files', {}))} in /out")
    det = receipt["determinism"]
    if det["identical"] is None:
        lines.append(f"- determinism: not observed ({det.get('note')})")
    elif det["identical"]:
        lines.append(f"- determinism: {det['compared_runs']} runs identical (exit code, stdout, files)")
    else:
        lines.append(f"- determinism: runs differ in {', '.join(det['differing'])}")
    lines += ["", "This receipt records what the submission's code did in the sandbox. "
              "Exit code, stdout and result.json are the submission's own claims; reviewers read the code and decide."]
    return "\n".join(lines) + "\n"


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Run one AOW submission in a no-network sandbox and write a receipt.")
    parser.add_argument("--trusted", required=True, help="checkout whose scripts/ are trusted (default branch)")
    parser.add_argument("--submission", required=True, help="submission directory (untrusted data)")
    parser.add_argument("--image", required=True, help="local image id, sha256:<64 hex>")
    parser.add_argument("--out", required=True, help="directory to write the receipt into (must not exist)")
    parser.add_argument("--runs", type=int, default=2)
    parser.add_argument("--timeout", type=int, default=300)
    parser.add_argument("--memory", default="2g")
    parser.add_argument("--cpus", default="2.0")
    parser.add_argument("--pids", type=int, default=256)
    parser.add_argument("--disk-mb", type=int, default=1024)
    args = parser.parse_args()
    try:
        if not IMAGE_ID_RE.fullmatch(args.image):
            raise HarnessError("--image must be a local image id: sha256:<64 hex>")
        if not 1 <= args.runs <= 5:
            raise HarnessError("--runs must be between 1 and 5")
        submission = Path(args.submission).resolve(strict=True)
        trusted = Path(args.trusted).resolve(strict=True)
        paper_id = submission.name
        if not submission.is_dir() or not PAPER_ID_RE.fullmatch(paper_id):
            raise HarnessError("submission must be a directory with a plain name")
        out = Path(args.out)
        out.mkdir(parents=True, exist_ok=False)
        source_manifest = validate_tree(submission)
        entrypoint, entrypoint_source = load_entrypoint(submission)
        tree_digest = hashlib.sha256()
        for rel, value in sorted(source_manifest.items()):
            tree_digest.update(f"{rel}\0{value}\n".encode("utf-8"))
        receipt: dict[str, Any] = {
            "harness": HARNESS_VERSION,
            "paper_id": paper_id,
            "image": args.image,
            "limits": {"network": "none", "timeout_s": args.timeout, "memory": args.memory,
                       "cpus": args.cpus, "pids": args.pids, "disk_mb": args.disk_mb},
            "entrypoint": entrypoint,
            "entrypoint_source": entrypoint_source,
            "input_files": source_manifest,
            "input_tree_sha256": "sha256:" + tree_digest.hexdigest(),
            "context": {k: os.environ.get(k) for k in
                        ("GITHUB_REPOSITORY", "GITHUB_RUN_ID", "GITHUB_SHA", "AOW_PR_NUMBER",
                         "AOW_PR_HEAD_SHA", "AOW_PR_BASE_SHA") if os.environ.get(k)},
            "runs": [],
        }
        with tempfile.TemporaryDirectory(prefix="aow-ci-") as temp:
            staged = Path(temp) / "src"
            stage(trusted, submission, paper_id, staged)
            for index in range(1, args.runs + 1):
                receipt["runs"].append(
                    run_once(args, staged, paper_id, entrypoint, source_manifest, out / f"run{index}"))
        receipt["determinism"] = compare(receipt["runs"])
        (out / "receipt.json").write_text(
            json.dumps(receipt, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        (out / "summary.md").write_text(summary_markdown(receipt), encoding="utf-8")
        print(json.dumps({"ok": True, "receipt": str(out / "receipt.json"),
                          "determinism": receipt["determinism"]}, sort_keys=True))
        return 0
    except (HarnessError, OSError, subprocess.SubprocessError) as exc:
        print(json.dumps({"ok": False, "error": str(exc)}, sort_keys=True))
        return 2


if __name__ == "__main__":
    sys.exit(main())
