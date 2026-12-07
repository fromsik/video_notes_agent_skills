#!/usr/bin/env python3
"""End-to-end NotebookLM summarization + screenshot injection runner.

Orchestrates:
  1. prepare_notebooklm_source.py -> builds timestamped source & prompt
  2. nlm CLI -> creates/uses a NotebookLM notebook, uploads sources, queries NotebookLM
  3. build_markdown_note.py -> injects screenshots into Notion/Obsidian Markdown
     named after the YouTube video title.

Requires `nlm` (from notebooklm-mcp-cli) authenticated via `nlm login`.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent


def die(code: str, message: str, fix: str) -> None:
    print(json.dumps({"error": code, "message": message, "fix": fix}, ensure_ascii=False), file=sys.stderr)
    sys.exit(1)


def find_nlm() -> str:
    p = shutil.which("nlm")
    if p:
        return p
    candidate = Path.home() / ".local" / "bin" / ("nlm.exe" if os.name == "nt" else "nlm")
    if candidate.exists():
        return str(candidate)
    die(
        "missing_nlm",
        "nlm CLI not found on PATH.",
        "Install with `uv tool install notebooklm-mcp-cli` and run `nlm login`.",
    )
    return ""


def run_cmd(cmd: list[str], env: dict[str, str] | None = None) -> subprocess.CompletedProcess:
    full_env = os.environ.copy()
    full_env["PYTHONUTF8"] = "1"
    full_env["PYTHONIOENCODING"] = "utf-8"
    if env:
        full_env.update(env)
    return subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", env=full_env)


def parse_json_loose(text: str) -> dict | list | None:
    text = text.strip()
    if not text:
        return None
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        pass
    # Try extracting the last JSON object from mixed stdout (e.g. rich banners + JSON)
    start = text.find("{")
    end = text.rfind("}")
    if start != -1 and end != -1 and end > start:
        try:
            return json.loads(text[start : end + 1])
        except json.JSONDecodeError:
            pass
    return None


def extract_notebook_id(data: dict | list | None, raw_text: str) -> str | None:
    if isinstance(data, dict):
        for key in ("id", "notebook_id", "notebookId"):
            val = data.get(key)
            if isinstance(val, str) and val.strip():
                return val.strip()
        nb = data.get("notebook")
        if isinstance(nb, dict):
            for key in ("id", "notebook_id"):
                val = nb.get(key)
                if isinstance(val, str) and val.strip():
                    return val.strip()
    m = re.search(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", raw_text, re.IGNORECASE)
    return m.group(0) if m else None


def extract_answer_text(data: dict | list | None, raw_text: str) -> str:
    if isinstance(data, dict):
        for key in ("answer", "response", "text", "content", "message"):
            val = data.get(key)
            if isinstance(val, str) and val.strip():
                return val.strip()
        value = data.get("value")
        if isinstance(value, dict):
            for key in ("answer", "response", "text"):
                val = value.get(key)
                if isinstance(val, str) and val.strip():
                    return val.strip()
    return raw_text.strip()


def main() -> None:
    parser = argparse.ArgumentParser(description="Summarize a prepared video workdir via NotebookLM and inject screenshots.")
    parser.add_argument("--workdir", required=True, help="Directory with metadata.json, transcript.json, and optional timeline.json")
    parser.add_argument("--out-dir", required=True, help="Output directory for <YouTube Title>.md and assets/")
    parser.add_argument("--notebook-id", default="", help="Reuse an existing NotebookLM notebook ID instead of creating one")
    parser.add_argument("--profile", default="", help="Optional nlm auth profile name")
    parser.add_argument("--lang", default="ko", help="Output note language (default: ko)")
    parser.add_argument("--max-screenshots", type=int, default=8, help="Suggested screenshot budget (default: 8)")
    parser.add_argument("--timeout", type=float, default=180.0, help="NotebookLM query timeout in seconds (default: 180)")
    parser.add_argument("--skip-youtube-source", action="store_true", help="Upload only timestamped transcript file (skip --youtube URL)")
    parser.add_argument("--also-create-report", action="store_true", help="Also generate a NotebookLM Studio Briefing Doc")
    parser.add_argument("--tags", default="youtube,video-note,notebooklm", help="Comma-separated YAML tags")
    args = parser.parse_args()

    nlm = find_nlm()
    workdir = Path(args.workdir).resolve()
    out_dir = Path(args.out_dir).resolve()
    profile_args = ["--profile", args.profile] if args.profile else []

    # 1. Verify authentication
    auth_proc = run_cmd([nlm, "login", "--check", *profile_args])
    if auth_proc.returncode != 0:
        die(
            "nlm_auth_required",
            f"NotebookLM CLI is not authenticated: {(auth_proc.stderr or auth_proc.stdout).strip()}",
            "Run `nlm login` in your terminal, complete Google sign-in in the browser, then re-run.",
        )

    # 2. Prepare timestamped source + prompt
    prep_proc = run_cmd(
        [
            sys.executable,
            str(SCRIPT_DIR / "prepare_notebooklm_source.py"),
            "--workdir", str(workdir),
            "--lang", args.lang,
            "--max-screenshots", str(args.max_screenshots),
        ]
    )
    if prep_proc.returncode != 0:
        die("prepare_failed", prep_proc.stderr or prep_proc.stdout, "Check metadata.json and transcript.json in workdir.")

    prep_info = json.loads(prep_proc.stdout)
    meta = json.loads((workdir / "metadata.json").read_text(encoding="utf-8"))
    title = prep_info["title"]
    source_file = Path(prep_info["source_file"])
    prompt_file = Path(prep_info["prompt_file"])
    prompt_text = prompt_file.read_text(encoding="utf-8")

    # 3. Create or reuse NotebookLM notebook
    notebook_id = args.notebook_id.strip()
    if not notebook_id:
        nb_title = f"[YouTube] {title}"[:120]
        create_proc = run_cmd([nlm, "notebook", "create", nb_title, "--json", *profile_args])
        if create_proc.returncode != 0:
            die("notebook_create_failed", create_proc.stderr or create_proc.stdout, "Run `nlm login --check` and retry.")
        notebook_id = extract_notebook_id(parse_json_loose(create_proc.stdout), create_proc.stdout) or ""
        if not notebook_id:
            die("notebook_id_parse_failed", f"Could not parse notebook ID from: {create_proc.stdout}", "Check `nlm notebook list`.")

    warnings: list[str] = []

    # 4. Add sources (YouTube URL if available + verified timestamped transcript/keyframe file)
    yt_url = (meta.get("url") or "").strip()
    if yt_url and not args.skip_youtube_source and ("youtube.com" in yt_url or "youtu.be" in yt_url):
        yt_proc = run_cmd([nlm, "source", "add", notebook_id, "--youtube", yt_url, "--wait", "--json", *profile_args])
        if yt_proc.returncode != 0:
            warnings.append(f"YouTube URL source add warning (continuing with transcript file): {(yt_proc.stderr or yt_proc.stdout).strip()[:200]}")

    file_proc = run_cmd(
        [
            nlm, "source", "add", notebook_id,
            "--file", str(source_file),
            "--title", f"{title[:80]} (Transcript & Keyframes)",
            "--wait",
            "--json",
            *profile_args,
        ]
    )
    if file_proc.returncode != 0:
        # Fallback to --text if --file upload fails for any reason
        text_proc = run_cmd(
            [
                nlm, "source", "add", notebook_id,
                "--text", source_file.read_text(encoding="utf-8"),
                "--title", f"{title[:80]} (Transcript & Keyframes)",
                "--wait",
                "--json",
                *profile_args,
            ]
        )
        if text_proc.returncode != 0:
            die(
                "source_add_failed",
                f"Failed uploading source to NotebookLM: {(file_proc.stderr or text_proc.stderr or text_proc.stdout).strip()}",
                "Verify NotebookLM access and retry.",
            )

    # 5. Query NotebookLM for structured markdown draft with [[SCREENSHOT: ...]] markers
    query_proc = run_cmd(
        [
            nlm, "notebook", "query", notebook_id, prompt_text,
            "--json",
            "--new-conversation",
            "--timeout", str(args.timeout),
            *profile_args,
        ]
    )
    if query_proc.returncode != 0:
        die(
            "notebook_query_failed",
            f"NotebookLM query failed: {(query_proc.stderr or query_proc.stdout).strip()}",
            "Retry with higher --timeout or check `nlm login --check`.",
        )

    draft_text = extract_answer_text(parse_json_loose(query_proc.stdout), query_proc.stdout)
    if not draft_text:
        die("empty_notebooklm_reply", "NotebookLM returned an empty response.", "Retry the query.")

    draft_path = workdir / "notebooklm_draft.md"
    draft_path.write_text(draft_text, encoding="utf-8")

    # Optional: Also trigger a Studio Briefing Doc inside NotebookLM
    if args.also_create_report:
        rep_proc = run_cmd(
            [
                nlm, "report", "create", notebook_id,
                "--format", "Briefing Doc",
                "--language", args.lang,
                "--confirm",
                "--json",
                *profile_args,
            ]
        )
        if rep_proc.returncode != 0:
            warnings.append(f"Optional Studio report creation failed: {(rep_proc.stderr or rep_proc.stdout).strip()[:200]}")

    # 6. Build final Notion/Obsidian Markdown note with screenshots
    build_proc = run_cmd(
        [
            sys.executable,
            str(SCRIPT_DIR / "build_markdown_note.py"),
            "--workdir", str(workdir),
            "--draft", str(draft_path),
            "--out-dir", str(out_dir),
            "--notebook-id", notebook_id,
            "--tags", args.tags,
            "--extract-missing",
            "--fallback-screenshots",
        ]
    )
    if build_proc.returncode != 0:
        die("build_failed", build_proc.stderr or build_proc.stdout, "Check notebooklm_draft.md and timeline.json.")

    result = json.loads(build_proc.stdout)
    result["notebook_id"] = notebook_id
    result["draft_file"] = str(draft_path)
    if warnings:
        result.setdefault("warnings", []).extend(warnings)
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
