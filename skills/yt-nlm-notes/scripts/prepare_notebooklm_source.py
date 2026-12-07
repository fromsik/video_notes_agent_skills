#!/usr/bin/env python3
"""Prepare a timestamped source document and prompt for NotebookLM.

Reads metadata.json, transcript.json, and (optionally) timeline.json from a
video workdir produced by video-transcribe and video-keyframes, then emits:
  - <workdir>/notebooklm_source.txt  (timestamped transcript + visual keyframe map)
  - <workdir>/notebooklm_prompt.txt  (ready-to-use prompt instructing NotebookLM
                                      to emit [[SCREENSHOT: MM:SS | caption]] tags)

Prints a JSON summary to stdout. Uses Python standard library only.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import unicodedata
from pathlib import Path

WINDOWS_INVALID_CHARS = re.compile(r'[<>:"/\\|?*\x00-\x1f]')
WINDOWS_RESERVED_NAMES = {
    "CON", "PRN", "AUX", "NUL",
    *(f"COM{i}" for i in range(1, 10)),
    *(f"LPT{i}" for i in range(1, 10)),
}


def sanitize_filename(title: str, fallback: str = "video-note", max_len: int = 100) -> str:
    """Turn a YouTube video title into a clean, cross-platform filename stem."""
    text = unicodedata.normalize("NFKC", (title or "").strip())
    # Replace path separators and Windows-forbidden characters with clean spaces or dashes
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


def fmt_ts(ms: int, force_hours: bool = False) -> str:
    total_s = max(0, int(ms) // 1000)
    h, rem = divmod(total_s, 3600)
    m, s = divmod(rem, 60)
    if h > 0 or force_hours:
        return f"{h:02d}:{m:02d}:{s:02d}"
    return f"{m:02d}:{s:02d}"


def build_source_text(
    meta: dict,
    transcript: dict,
    timeline: dict | None,
    chunk_seconds: int = 25,
) -> str:
    duration_s = int(meta.get("duration_s") or 0)
    force_hours = duration_s >= 3600

    lines: list[str] = []
    lines.append("# VIDEO METADATA")
    lines.append(f"Title: {meta.get('title', 'Untitled Video')}")
    if meta.get("channel"):
        lines.append(f"Channel: {meta['channel']}")
    if meta.get("url"):
        lines.append(f"URL: {meta['url']}")
    if meta.get("video_id"):
        lines.append(f"Video ID: {meta['video_id']}")
    if duration_s:
        lines.append(f"Duration: {fmt_ts(duration_s * 1000, force_hours=force_hours)}")
    if meta.get("upload_date"):
        lines.append(f"Published: {meta['upload_date']}")

    chapters = meta.get("chapters") or []
    if chapters:
        lines.append("")
        lines.append("## CHAPTERS")
        for ch in chapters:
            start_s = ch.get("start_time")
            title = (ch.get("title") or "").strip()
            if start_s is not None and title:
                lines.append(f"- [{fmt_ts(int(float(start_s) * 1000), force_hours)}] {title}")

    lines.append("")
    lines.append("## TIMESTAMPED TRANSCRIPT")
    segments = transcript.get("segments") or []
    bucket_start_ms: int | None = None
    bucket_texts: list[str] = []

    def flush_bucket() -> None:
        nonlocal bucket_start_ms, bucket_texts
        if bucket_start_ms is not None and bucket_texts:
            ts = fmt_ts(bucket_start_ms, force_hours)
            joined = re.sub(r"\s+", " ", " ".join(bucket_texts)).strip()
            if joined:
                lines.append(f"[{ts}] {joined}")
        bucket_start_ms = None
        bucket_texts = []

    for seg in segments:
        start_ms = int(seg.get("start_ms") or 0)
        text = (seg.get("text") or "").strip()
        if not text:
            continue
        if bucket_start_ms is None:
            bucket_start_ms = start_ms
            bucket_texts = [text]
        elif (start_ms - bucket_start_ms) >= chunk_seconds * 1000:
            flush_bucket()
            bucket_start_ms = start_ms
            bucket_texts = [text]
        else:
            bucket_texts.append(text)
    flush_bucket()

    if timeline and (timeline.get("shots") or []):
        lines.append("")
        lines.append("## AVAILABLE VISUAL KEYFRAMES (SCREENSHOT CANDIDATES)")
        lines.append(
            "Below are timestamps where distinct screen changes were captured. "
            "Prefer picking screenshot timestamps from this list when placing "
            "[[SCREENSHOT: MM:SS | caption]] markers."
        )
        for shot in timeline["shots"]:
            start_ms = int(shot.get("start_ms") or 0)
            ts = fmt_ts(start_ms, force_hours)
            speech = re.sub(r"\s+", " ", (shot.get("speech") or "")).strip()
            if len(speech) > 160:
                speech = speech[:157].rstrip() + "..."
            ocr = re.sub(r"\s+", " ", (shot.get("ocr") or "")).strip()
            if len(ocr) > 120:
                ocr = ocr[:117].rstrip() + "..."
            entry = f"- [{ts}]"
            if speech:
                entry += f" Speech: {speech}"
            if ocr:
                entry += f" | On-screen text: {ocr}"
            lines.append(entry)

    return "\n".join(lines).strip() + "\n"


def build_prompt(meta: dict, timeline: dict | None, language: str = "ko", max_screenshots: int = 8) -> str:
    title = meta.get("title") or "Untitled Video"
    has_frames = bool(timeline and (timeline.get("shots") or []))
    shot_count = len(timeline.get("shots") or []) if timeline else 0
    target_min = min(3, max(1, shot_count)) if has_frames else 0
    target_max = min(max_screenshots, max(target_min, shot_count)) if has_frames else 0

    if language.lower().startswith("ko"):
        screenshot_block = ""
        if has_frames:
            screenshot_block = f"""
### 스크린샷 삽입 규칙 (매우 중요)
- 소스의 `AVAILABLE VISUAL KEYFRAMES` 목록과 타임스탬프를 참고하여, 시각적 화면(UI, 코드, 슬라이드, 도표, 데모 결과 등)이 글 이해에 꼭 필요한 위치에 **정확히 아래 형식의 마커**를 단독 줄로 삽입하세요:
  `[[SCREENSHOT: MM:SS | 화면이 보여주는 핵심 내용 한 줄 설명]]`
  (1시간 이상 영상이면 `HH:MM:SS` 사용)
- 글 전체에서 중복되지 않게 핵심 장면 **{target_min}~{target_max}개**를 본문 섹션 중간중간에 자연스럽게 배치하세요.
- 마커 안의 타임스탬프는 가능한 `AVAILABLE VISUAL KEYFRAMES`에 있는 타임스탬프를 사용하고, 설명은 한국어로 간결하고 구체적으로 작성하세요.
"""
        return f"""업로드된 영상 소스("{title}")를 바탕으로 Notion과 Obsidian에서 읽기 좋은 고품질 마크다운 정리 노트를 **한국어**로 작성해 주세요.

### 작성 규칙
1. **최상위 제목(`# ...`)과 YAML frontmatter는 쓰지 마세요.** (후처리 스크립트가 자동으로 추가합니다.) `## 한눈에 보기`부터 시작하세요.
2. 아래 구조를 따르되, 영상 내용에 맞게 본문 섹션을 논리적으로 나누어 풍성하고 명확하게 정리하세요:
   - `## 한눈에 보기` : 영상의 핵심 주제와 결론을 3~4문장으로 요약
   - `## 핵심 요약 (Key Takeaways)` : 불릿 4~7개, 각 항목 끝에 근거 타임스탬프 `[MM:SS]` 표기
   - `## 상세 내용 정리` : 주제별 `### 소제목 ([MM:SS])`으로 나누어 흐름 있게 설명. 명령어·코드·단계별 절차·비교표가 있다면 코드 블록이나 마크다운 표로 깔끔하게 정리
   - `## 인상 깊은 발언 / 핵심 인용` : 원문 의미를 살린 핵심 발언 2~4개와 `[MM:SS]` 표기
   - `## 정리 및 인사이트` : 실무/학습 적용 포인트나 시사점 2~4개
3. **타임스탬프 표기**: 영상의 시점을 언급할 때는 반드시 `[MM:SS]`(또는 `[HH:MM:SS]`) 대괄호 형식을 사용하세요. (링크 URL은 직접 만들지 마세요. 후처리로 자동 변환됩니다.)
4. **노션·옵시디언 호환성**: 표준 마크다운(제목, 불릿, 번호 목록, 인용문 `>`, 코드 블록, 표)만 사용하세요. HTML 태그나 옵시디언 전용 문법(`![[...]]`, `>[!info]` 등)은 쓰지 마세요.
5. **정확성**: 소스에 없는 내용을 추측하거나 지어내지 말고, 소스에서 확인된 내용만 기반으로 작성하세요. 화면에 나온 API 키·비밀번호 같은 민감 정보는 절대 적지 마세요.
{screenshot_block}""".strip() + "\n"

    screenshot_block = ""
    if has_frames:
        screenshot_block = f"""
### Screenshot Placement Rules (Critical)
- Using `AVAILABLE VISUAL KEYFRAMES` and transcript timestamps, insert **exact standalone marker lines** wherever showing the screen (UI, code, slides, diagrams, demo output) clarifies the text:
  `[[SCREENSHOT: MM:SS | One-sentence description of what the screen shows]]`
- Place **{target_min} to {target_max}** non-duplicate screenshots naturally throughout the body sections.
- Prefer timestamps from `AVAILABLE VISUAL KEYFRAMES`.
"""
    return f"""Using the uploaded video source ("{title}"), write a clean, well-structured Markdown knowledge note that renders cleanly in both Notion and Obsidian.

### Formatting Rules
1. **Do NOT include an H1 (`# ...`) title or YAML frontmatter** (post-processing adds them). Start directly with `## Overview`.
2. Structure:
   - `## Overview` (3-4 sentence synthesis)
   - `## Key Takeaways` (4-7 bullets, each ending with `[MM:SS]`)
   - `## Detailed Notes` (logical `### Section ([MM:SS])` subsections with lists, tables, or code blocks where useful)
   - `## Notable Quotes` (2-4 grounded quotes with `[MM:SS]`)
   - `## Takeaways & Next Steps`
3. Cite timestamps strictly as `[MM:SS]` (or `[HH:MM:SS]`). Do not hand-write YouTube URLs.
4. Use standard Markdown only (no HTML tags, no wikilinks).
5. Stay strictly grounded in the source; redact any credentials or secrets.
{screenshot_block}""".strip() + "\n"


def main() -> None:
    parser = argparse.ArgumentParser(description="Prepare NotebookLM source text and prompt from video workdir.")
    parser.add_argument("--workdir", required=True, help="Directory containing metadata.json and transcript.json")
    parser.add_argument("--lang", default="ko", help="Output note language (default: ko)")
    parser.add_argument("--max-screenshots", type=int, default=8, help="Suggested maximum screenshots (default: 8)")
    parser.add_argument("--chunk-seconds", type=int, default=25, help="Transcript grouping window in seconds")
    args = parser.parse_args()

    workdir = Path(args.workdir).resolve()
    meta_path = workdir / "metadata.json"
    transcript_path = workdir / "transcript.json"
    timeline_path = workdir / "timeline.json"

    if not meta_path.exists():
        print(json.dumps({"error": "missing_metadata", "message": f"Not found: {meta_path}"}), file=sys.stderr)
        sys.exit(1)
    if not transcript_path.exists():
        print(json.dumps({"error": "missing_transcript", "message": f"Not found: {transcript_path}"}), file=sys.stderr)
        sys.exit(1)

    meta = json.loads(meta_path.read_text(encoding="utf-8"))
    transcript = json.loads(transcript_path.read_text(encoding="utf-8"))
    timeline = json.loads(timeline_path.read_text(encoding="utf-8")) if timeline_path.exists() else None

    source_text = build_source_text(meta, transcript, timeline, chunk_seconds=args.chunk_seconds)
    prompt_text = build_prompt(meta, timeline, language=args.lang, max_screenshots=args.max_screenshots)

    source_out = workdir / "notebooklm_source.txt"
    prompt_out = workdir / "notebooklm_prompt.txt"
    source_out.write_text(source_text, encoding="utf-8")
    prompt_out.write_text(prompt_text, encoding="utf-8")

    title = meta.get("title") or meta.get("video_id") or "video-note"
    safe_stem = sanitize_filename(title, fallback=meta.get("video_id") or "video-note")

    result = {
        "title": title,
        "video_id": meta.get("video_id"),
        "safe_filename": f"{safe_stem}.md",
        "source_file": str(source_out),
        "prompt_file": str(prompt_out),
        "source_chars": len(source_text),
        "keyframes_available": len((timeline or {}).get("shots") or []),
    }
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
