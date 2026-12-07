#!/usr/bin/env python3
"""Build a Notion- and Obsidian-compatible Markdown note from a NotebookLM draft.

Reads:
  - <workdir>/metadata.json
  - <workdir>/timeline.json (optional, for screenshot matching)
  - NotebookLM markdown draft (--draft FILE or stdin)

Produces:
  - <out-dir>/<Sanitized YouTube Title>.md
  - <out-dir>/assets/<video_id>/<NN>_<MM-SS>.jpg  (only referenced frames)

Key features:
  - Filename derived cleanly from the YouTube title (safe on Windows/macOS)
  - Resolves [[SCREENSHOT: MM:SS | caption]] markers into relative Markdown images
    with clickable YouTube timestamp captions
  - Optionally extracts an exact frame via ffmpeg if no timeline shot is close
  - Fallback mode: if NotebookLM omitted [[SCREENSHOT:...]] markers, inserts
    relevant keyframes at H3 headings that contain timestamps
  - Converts bare [MM:SS] / [HH:MM:SS] citations into clickable YouTube links
  - Emits YAML frontmatter (Obsidian Properties) + readable header block (Notion)

Uses Python standard library only (optional ffmpeg if --extract-missing is used).
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import re
import shutil
import subprocess
import sys
import unicodedata
from pathlib import Path

WINDOWS_INVALID_CHARS = re.compile(r'[<>:"/\\|?*\x00-\x1f]')
WINDOWS_RESERVED_NAMES = {
    "CON", "PRN", "AUX", "NUL",
    *(f"COM{i}" for i in range(1, 10)),
    *(f"LPT{i}" for i in range(1, 10)),
}

SCREENSHOT_MARKER_RE = re.compile(
    r"^\s*\[\[\s*SCREENSHOT\s*:\s*(\d{1,2}:\d{2}(?::\d{2})?)\s*(?:\|\s*(.*?))?\s*\]\]\s*$",
    re.IGNORECASE,
)
# Matches [MM:SS] or [HH:MM:SS] NOT immediately followed by '(' (already a markdown link)
BARE_TS_RE = re.compile(r"(?<!\!)\[(\d{1,2}:\d{2}(?::\d{2})?)\](?!\()")
# Matches NotebookLM raw inline numeric citations like [1], [2, 3], [1-3] when not links
NLM_CITATION_RE = re.compile(r"(?<=\S)\s*\[\d+(?:\s*[-,]\s*\d+)*\](?!\()")
H3_TS_RE = re.compile(r"^(###\s+.*?)(\[(\d{1,2}:\d{2}(?::\d{2})?)\])(.*)$")


def sanitize_filename(title: str, fallback: str = "video-note", max_len: int = 100) -> str:
    text = unicodedata.normalize("NFKC", (title or "").strip())
    text = text.replace(":", " - ").replace("/", " ").replace("\\", " ").replace("|", "-")
    text = WINDOWS_INVALID_CHARS.sub("", text)
    text = re.sub(r"\s+", " ", text).strip(" .")
    if not text:
        text = fallback
    if text.upper() in WINDOWS_RESERVED_NAMES:
        text = f"{text}_note"
    if len(text) > max_len:
        text = text[:max_len].rstrip(" .-")
    return text or fallback


def parse_ts_to_seconds(ts: str) -> int:
    parts = [int(p) for p in ts.strip().split(":")]
    if len(parts) == 2:
        return parts[0] * 60 + parts[1]
    if len(parts) == 3:
        return parts[0] * 3600 + parts[1] * 60 + parts[2]
    raise ValueError(f"Invalid timestamp: {ts}")


def fmt_ts(seconds: int, force_hours: bool = False) -> str:
    s = max(0, int(seconds))
    h, rem = divmod(s, 3600)
    m, sec = divmod(rem, 60)
    if h > 0 or force_hours:
        return f"{h:02d}:{m:02d}:{sec:02d}"
    return f"{m:02d}:{sec:02d}"


def fmt_ts_filename(seconds: int) -> str:
    s = max(0, int(seconds))
    h, rem = divmod(s, 3600)
    m, sec = divmod(rem, 60)
    if h > 0:
        return f"{h:02d}-{m:02d}-{sec:02d}"
    return f"{m:02d}-{sec:02d}"


def fmt_upload_date(raw: str | None) -> str:
    if not raw:
        return ""
    s = str(raw).strip()
    if len(s) == 8 and s.isdigit():
        return f"{s[:4]}-{s[4:6]}-{s[6:8]}"
    return s


def yt_link(video_id: str | None, seconds: int, label: str) -> str:
    if video_id:
        return f"[{label}](https://www.youtube.com/watch?v={video_id}&t={max(0, seconds)}s)"
    return f"`{label}`"


def yaml_quote(val: str) -> str:
    escaped = str(val).replace("\\", "\\\\").replace('"', '\\"').replace("\n", " ")
    return f'"{escaped}"'


def resolve_shot_frame(
    target_ms: int,
    shots: list[dict],
    workdir: Path,
    tolerance_ms: int = 12000,
) -> tuple[Path | None, int, dict | None]:
    """Find best matching keyframe from timeline.json.

    Preference:
      1. Shot whose [start_ms, end_ms] span covers target_ms (if start_ms is within tolerance)
      2. Nearest shot by start_ms within tolerance_ms
    """
    if not shots:
        return None, -1, None

    best_shot = None
    best_dist = 10**12

    for shot in shots:
        start_ms = int(shot.get("start_ms") or 0)
        end_ms = int(shot.get("end_ms") or start_ms)
        if start_ms <= target_ms <= end_ms:
            dist = abs(target_ms - start_ms)
            # Slight bonus for covering shots
            weighted = dist * 0.8
        else:
            dist = abs(target_ms - start_ms)
            weighted = float(dist)
        if weighted < best_dist:
            best_dist = weighted
            best_shot = shot

    if best_shot is None:
        return None, -1, None

    raw_dist = abs(target_ms - int(best_shot.get("start_ms") or 0))
    frame_rel = (best_shot.get("frame") or "").replace("\\", "/")
    frame_path = workdir / frame_rel
    if not frame_path.exists():
        return None, raw_dist, best_shot

    # If the shot covers target_ms or is within tolerance, accept it
    start_ms = int(best_shot.get("start_ms") or 0)
    end_ms = int(best_shot.get("end_ms") or start_ms)
    if raw_dist <= tolerance_ms or (start_ms <= target_ms <= end_ms and raw_dist <= tolerance_ms * 2):
        return frame_path, raw_dist, best_shot

    return frame_path, raw_dist, best_shot


def extract_exact_frame(video_path: Path, seconds: int, dest_path: Path) -> bool:
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg or not video_path.exists():
        return False
    dest_path.parent.mkdir(parents=True, exist_ok=True)
    cmd = [
        ffmpeg,
        "-hide_banner",
        "-loglevel", "error",
        "-ss", str(max(0, seconds)),
        "-i", str(video_path),
        "-frames:v", "1",
        "-q:v", "3",
        "-y",
        str(dest_path),
    ]
    proc = subprocess.run(cmd, capture_output=True)
    return proc.returncode == 0 and dest_path.exists() and dest_path.stat().st_size > 0


def clean_draft_text(text: str, strip_nlm_citations: bool = True) -> str:
    """Normalize NotebookLM response text before injecting screenshots."""
    text = text.lstrip("\ufeff").replace("\r\n", "\n").strip()

    # Strip wrapping ```markdown ... ``` if NotebookLM wrapped the entire reply
    if text.startswith("```"):
        lines = text.splitlines()
        if len(lines) >= 3 and lines[0].startswith("```") and lines[-1].strip() == "```":
            text = "\n".join(lines[1:-1]).strip()

    # Strip leading YAML frontmatter if NotebookLM generated one anyway
    if text.startswith("---\n"):
        end_idx = text.find("\n---\n", 4)
        if end_idx != -1:
            text = text[end_idx + 5 :].lstrip()

    # Strip leading H1 heading (we insert canonical YouTube title as H1)
    lines = text.splitlines()
    while lines and not lines[0].strip():
        lines.pop(0)
    if lines and lines[0].startswith("# ") and not lines[0].startswith("## "):
        lines.pop(0)
        while lines and not lines[0].strip():
            lines.pop(0)
    text = "\n".join(lines)

    # Optionally strip NotebookLM's raw citation brackets like [1], [2, 5] outside code fences
    if strip_nlm_citations:
        out_lines: list[str] = []
        in_code = False
        for line in text.splitlines():
            if line.strip().startswith("```"):
                in_code = not in_code
                out_lines.append(line)
                continue
            if not in_code and not SCREENSHOT_MARKER_RE.match(line):
                line = NLM_CITATION_RE.sub("", line)
            out_lines.append(line)
        text = "\n".join(out_lines)

    return text.strip()


def inject_fallback_markers(text: str, max_fallback: int = 6) -> str:
    """If NotebookLM omitted [[SCREENSHOT:...]] markers, inject them after H3 headings with timestamps."""
    lines = text.splitlines()
    out: list[str] = []
    added = 0
    in_code = False
    for line in lines:
        if line.strip().startswith("```"):
            in_code = not in_code
        out.append(line)
        if not in_code and added < max_fallback:
            m = H3_TS_RE.match(line)
            if m:
                heading_clean = re.sub(r"^###\s+", "", m.group(1)).strip(" -–—:(")
                ts_str = m.group(3)
                caption = heading_clean or f"{ts_str} 구간 화면"
                out.append("")
                out.append(f"[[SCREENSHOT: {ts_str} | {caption}]]")
                added += 1
    return "\n".join(out)


def convert_bare_timestamps(text: str, video_id: str | None) -> str:
    """Convert [MM:SS] / [HH:MM:SS] outside code blocks into clickable YouTube deep links."""
    if not video_id:
        return text

    out_lines: list[str] = []
    in_code = False
    for line in text.splitlines():
        if line.strip().startswith("```"):
            in_code = not in_code
            out_lines.append(line)
            continue
        if in_code:
            out_lines.append(line)
            continue

        def repl(m: re.Match[str]) -> str:
            ts = m.group(1)
            try:
                sec = parse_ts_to_seconds(ts)
            except ValueError:
                return m.group(0)
            return yt_link(video_id, sec, ts)

        out_lines.append(BARE_TS_RE.sub(repl, line))
    return "\n".join(out_lines)


def main() -> None:
    parser = argparse.ArgumentParser(description="Build final Notion/Obsidian Markdown note with screenshots.")
    parser.add_argument("--workdir", required=True, help="Video workdir containing metadata.json and timeline.json")
    parser.add_argument("--draft", help="Path to NotebookLM draft markdown file (omit to read stdin)")
    parser.add_argument("--out-dir", required=True, help="Output directory for <Title>.md and assets/<video_id>/")
    parser.add_argument("--notebook-id", default="", help="Optional NotebookLM notebook ID for frontmatter")
    parser.add_argument("--tags", default="youtube,video-note,notebooklm", help="Comma-separated YAML tags")
    parser.add_argument("--tolerance-sec", type=int, default=12, help="Max gap (s) before extracting exact frame")
    parser.add_argument("--extract-missing", action="store_true", help="Extract exact frame via ffmpeg if outside tolerance")
    parser.add_argument("--fallback-screenshots", action="store_true", help="Auto-place screenshots at timestamped H3s if no markers found")
    parser.add_argument("--keep-nlm-citations", action="store_true", help="Keep NotebookLM raw [1] citation numbers")
    parser.add_argument("--filename", default="", help="Override output filename stem (default: sanitized YouTube title)")
    args = parser.parse_args()

    workdir = Path(args.workdir).resolve()
    out_dir = Path(args.out_dir).resolve()
    out_dir.mkdir(parents=True, exist_ok=True)

    meta_path = workdir / "metadata.json"
    timeline_path = workdir / "timeline.json"
    if not meta_path.exists():
        print(json.dumps({"error": "missing_metadata", "message": f"Not found: {meta_path}"}), file=sys.stderr)
        sys.exit(1)

    meta = json.loads(meta_path.read_text(encoding="utf-8"))
    timeline = json.loads(timeline_path.read_text(encoding="utf-8")) if timeline_path.exists() else {}
    shots: list[dict] = timeline.get("shots") or []

    if args.draft:
        draft_raw = Path(args.draft).read_text(encoding="utf-8-sig")
    else:
        draft_raw = sys.stdin.read()

    if not draft_raw.strip():
        print(json.dumps({"error": "empty_draft", "message": "Draft content is empty."}), file=sys.stderr)
        sys.exit(1)

    title = (meta.get("title") or meta.get("video_id") or "Untitled Video").strip()
    channel = (meta.get("channel") or "").strip()
    url = (meta.get("url") or "").strip()
    video_id = (meta.get("video_id") or "").strip() or None
    duration_s = int(meta.get("duration_s") or 0)
    force_hours = duration_s >= 3600
    published = fmt_upload_date(meta.get("upload_date"))
    today = dt.date.today().isoformat()

    asset_slug = sanitize_filename(video_id or title, fallback="video", max_len=40).replace(" ", "_")
    asset_rel_dir = f"assets/{asset_slug}"
    asset_abs_dir = out_dir / "assets" / asset_slug

    body = clean_draft_text(draft_raw, strip_nlm_citations=not args.keep_nlm_citations)

    has_markers = any(SCREENSHOT_MARKER_RE.match(line) for line in body.splitlines())
    fallback_used = False
    if not has_markers and args.fallback_screenshots and shots:
        body = inject_fallback_markers(body)
        fallback_used = True

    video_file = workdir / "video.mp4"
    copied_images: list[dict] = []
    warnings: list[str] = []
    last_src_frame: Path | None = None
    img_idx = 0

    rendered_lines: list[str] = []
    in_code = False
    for line in body.splitlines():
        if line.strip().startswith("```"):
            in_code = not in_code
            rendered_lines.append(line)
            continue

        if not in_code:
            m = SCREENSHOT_MARKER_RE.match(line)
            if m:
                ts_raw = m.group(1)
                caption = (m.group(2) or "").strip()
                try:
                    sec = parse_ts_to_seconds(ts_raw)
                except ValueError:
                    warnings.append(f"Skipped invalid screenshot timestamp: {ts_raw}")
                    continue

                if duration_s > 0 and sec > duration_s:
                    sec = max(0, duration_s - 1)

                target_ms = sec * 1000
                ts_label = fmt_ts(sec, force_hours=force_hours)

                src_path, dist_ms, matched_shot = resolve_shot_frame(
                    target_ms, shots, workdir, tolerance_ms=args.tolerance_sec * 1000
                )

                # Decide whether to extract exact frame or use matched shot
                need_exact = (
                    src_path is None
                    or dist_ms > args.tolerance_sec * 1000
                    or (src_path == last_src_frame and dist_ms > 2000)
                )

                img_idx += 1
                dest_name = f"{img_idx:02d}_{fmt_ts_filename(sec)}.jpg"
                dest_abs = asset_abs_dir / dest_name
                dest_rel = f"{asset_rel_dir}/{dest_name}"
                extracted_exact = False

                if need_exact and args.extract_missing and video_file.exists():
                    if extract_exact_frame(video_file, sec, dest_abs):
                        extracted_exact = True
                        last_src_frame = None

                if not extracted_exact:
                    if src_path is None:
                        img_idx -= 1
                        warnings.append(f"No frame available for screenshot at {ts_label}")
                        continue
                    if src_path == last_src_frame:
                        img_idx -= 1
                        warnings.append(f"Skipped duplicate consecutive frame at {ts_label} ({src_path.name})")
                        continue
                    asset_abs_dir.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(src_path, dest_abs)
                    last_src_frame = src_path

                if not caption:
                    speech = (matched_shot or {}).get("speech") or ""
                    caption = (speech[:90].rstrip() + "...") if len(speech) > 90 else (speech or f"{ts_label} 화면")

                safe_alt = caption.replace("[", "(").replace("]", ")")
                link = yt_link(video_id, sec, ts_label)
                rendered_lines.append("")
                rendered_lines.append(f"![{safe_alt}]({dest_rel})")
                rendered_lines.append(f"*{caption} — {link}*")
                rendered_lines.append("")

                copied_images.append(
                    {
                        "index": img_idx,
                        "timestamp": ts_label,
                        "seconds": sec,
                        "file": dest_rel,
                        "source": "ffmpeg-exact" if extracted_exact else (src_path.name if src_path else ""),
                        "caption": caption,
                    }
                )
                continue

        rendered_lines.append(line)

    body_with_links = convert_bare_timestamps("\n".join(rendered_lines), video_id)
    # Collapse 3+ blank lines cleanly
    body_with_links = re.sub(r"\n{3,}", "\n\n", body_with_links).strip()

    tags_list = [t.strip() for t in args.tags.split(",") if t.strip()]
    tags_yaml = "[" + ", ".join(tags_list) + "]"

    # YAML frontmatter (Obsidian Properties compatible)
    fm_lines = [
        "---",
        f"title: {yaml_quote(title)}",
        f"channel: {yaml_quote(channel)}" if channel else 'channel: ""',
        f"url: {yaml_quote(url)}" if url else 'url: ""',
        f"video_id: {yaml_quote(video_id or '')}",
        f"published: {published}" if published else 'published: ""',
        f"duration: {yaml_quote(fmt_ts(duration_s, force_hours=force_hours))}" if duration_s else 'duration: ""',
        f"created: {today}",
        "source: youtube",
        "summarizer: notebooklm",
    ]
    if args.notebook_id:
        fm_lines.append(f"notebooklm_id: {yaml_quote(args.notebook_id)}")
    fm_lines.append(f"tags: {tags_yaml}")
    fm_lines.append("---")

    # Notion-friendly visible metadata header block
    info_parts: list[str] = []
    if channel:
        info_parts.append(f"**채널:** {channel}")
    if url:
        info_parts.append(f"**원본 영상:** [{title}]({url})")
    if duration_s:
        info_parts.append(f"**길이:** {fmt_ts(duration_s, force_hours=force_hours)}")
    if published:
        info_parts.append(f"**게시일:** {published}")
    info_parts.append(f"**정리 방식:** NotebookLM + 핵심 스크린샷 {len(copied_images)}장")

    header_block = "\n".join(f"> - {p}" for p in info_parts)

    final_md = "\n".join(
        [
            "\n".join(fm_lines),
            "",
            f"# {title}",
            "",
            header_block,
            "",
            body_with_links,
            "",
        ]
    )

    stem = sanitize_filename(args.filename or title, fallback=video_id or "video-note")
    out_md = out_dir / f"{stem}.md"
    out_md.write_text(final_md, encoding="utf-8")

    summary = {
        "markdown_file": str(out_md),
        "filename": out_md.name,
        "assets_dir": str(asset_abs_dir) if copied_images else None,
        "screenshots_embedded": len(copied_images),
        "fallback_used": fallback_used,
        "images": copied_images,
        "warnings": warnings,
    }
    print(json.dumps(summary, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
