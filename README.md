# Video Note Agent Skills (`video-notes` + `yt-nlm-notes`)

유튜브 URL이나 로컬 영상을 **클릭 가능한 타임스탬프와 핵심 장면 스크린샷이 포함된 마크다운 학습 노트**로 자동 정리해 주는 AI 에이전트 전역 스킬 모음입니다.

Antigravity, Claude Code, Codex 등 `~/.agents/skills/` 전역 스킬 규격을 지원하는 코딩 에이전트에서 어떤 폴더에서든 바로 사용할 수 있습니다.

---

## 빠른 이동

- [포함된 스킬 구성](#포함된-스킬-구성)
- [macOS 설치 가이드](#macos-설치-가이드)
- [Windows 설치 가이드](#windows-설치-가이드)
- [설치 확인](#설치-확인)
- [사용 방법](#사용-방법)
- [자주 겪는 문제 해결 (Troubleshooting)](#자주-겪는-문제-해결-troubleshooting)
- [출처 및 라이선스 (Credits & License)](#출처-및-라이선스-credits--license)

---

## 포함된 스킬 구성

| 스킬 이름 | 역할 | 출처 (원본 저장소) |
| --- | --- | --- |
| `video-transcribe` | 자막(수동 → 자동 → 로컬 Whisper ASR) 추출 및 품질 검증 | [`Paldom/video-to-skill`](https://github.com/Paldom/video-to-skill) ([`skills/video-transcribe`](https://github.com/Paldom/video-to-skill/tree/main/skills/video-transcribe), MIT) |
| `video-keyframes` | `ffmpeg` 적응형 장면 전환 감지, 키프레임 추출 및 `timeline.json` 생성 | [`Paldom/video-to-skill`](https://github.com/Paldom/video-to-skill) ([`skills/video-keyframes`](https://github.com/Paldom/video-to-skill/tree/main/skills/video-keyframes), MIT) |
| `video-notes` | 에이전트가 전사·슬라이드를 직접 대조 검증해 `note.md` + `frames/` 생성 | [`Paldom/video-to-skill`](https://github.com/Paldom/video-to-skill) ([`skills/video-notes`](https://github.com/Paldom/video-to-skill/tree/main/skills/video-notes), MIT) |
| `yt-nlm-notes` | Google NotebookLM(`nlm` CLI / MCP) 요약 + 본문 스크린샷 자동 삽입 (Notion·Obsidian 호환) | 커스텀 스킬 (`video-transcribe` · `video-keyframes` 연동) |

> **기본 3종 스킬 출처 안내:** `video-transcribe`, `video-keyframes`, `video-notes`는 모두 오픈소스 프로젝트 [**Paldom/video-to-skill**](https://github.com/Paldom/video-to-skill) (MIT License)을 기반으로 합니다. 자세한 원출처 및 변경 사항은 하단 [출처 및 라이선스](#출처-및-라이선스-credits--license)를 참고하세요.

> **경로 호환성:** 모든 전역 스킬은 작업 폴더에 관계없이 macOS(`zsh`/`bash`)와 Windows(PowerShell) 모두에서 동작하는 `"$HOME/.agents/skills/<skill-name>/scripts/..."` 경로를 기준으로 실행됩니다.

### 저장소 구조

```text
video_notes_agent_skills/
├── README.md
├── LICENSE
├── .gitignore
└── skills/
    ├── video-transcribe/   # 자막/Whisper 전사
    ├── video-keyframes/    # 장면 전환 키프레임/OCR
    ├── video-notes/        # 에이전트 직접 검증 노트
    └── yt-nlm-notes/       # NotebookLM + 스크린샷 노트
```

---

## macOS 설치 가이드

### 1. 필수 도구 설치 (Homebrew + uv)

```bash
# 1) 영상 다운로드, 프레임 추출, Python 실행 도구 설치
brew install yt-dlp ffmpeg uv

# 2) 로컬 Whisper ASR 호환용 Python 3.12 설치
uv python install 3.12

# 3) (선택) 키프레임 OCR 텍스트 인식 활성화
brew install tesseract
```

### 2. NotebookLM CLI 설치 및 로그인 (`yt-nlm-notes` 사용 시)

```bash
uv tool install notebooklm-mcp-cli
nlm login
nlm login --check
```

> Antigravity 등에서 NotebookLM MCP 도구를 직접 호출하려면 `~/.gemini/config/mcp_config.json`에 `notebooklm-mcp` 서버 설정도 추가하세요.

### 3. 전역 스킬 설치 (`~/.agents/skills/`)

**방법 1: `npx skills`로 한 번에 전역 설치 (권장)**

```bash
# 기본 3종 (video-transcribe, video-keyframes, video-notes)
npx skills add Paldom/video-to-skill -g

# 커스텀 스킬 (yt-nlm-notes — 저장소 공개 후 본인 GitHub 주소로 교체)
npx skills add fromsik/video_notes_agent_skills -g
```

**방법 2: GitHub 저장소 클론 후 직접 복사 (Private 저장소 / 전체 4종 일괄 복사)**

```bash
git clone https://github.com/fromsik/video_notes_agent_skills.git /tmp/video-note-skills
mkdir -p "$HOME/.agents/skills"
cp -R /tmp/video-note-skills/skills/* "$HOME/.agents/skills/"
rm -rf /tmp/video-note-skills
```

---

## Windows 설치 가이드

모든 명령은 **Windows PowerShell** 기준으로 작성되었습니다.

### 1. 필수 도구 설치 (`winget` + `uv`)

```powershell
# 1) 영상 다운로드, 프레임 추출, Python 실행 도구 설치
winget install yt-dlp.yt-dlp
winget install Gyan.FFmpeg
winget install astral-sh.uv

# 2) 설치 후 터미널을 새로 연 뒤, 로컬 Whisper ASR 호환용 Python 3.12 설치
uv python install 3.12

# 3) (선택) 키프레임 OCR 텍스트 인식 활성화
winget install UB-Mannheim.TesseractOCR
```

### 2. NotebookLM CLI 설치 및 로그인 (`yt-nlm-notes` 사용 시)

```powershell
uv tool install notebooklm-mcp-cli
nlm login
nlm login --check
```

> Antigravity 등에서 NotebookLM MCP 도구를 직접 호출하려면 `%USERPROFILE%\.gemini\config\mcp_config.json`에 `notebooklm-mcp` 서버 설정도 추가하세요.

### 3. 전역 스킬 설치 (`%USERPROFILE%\.agents\skills\`)

**방법 1: `npx skills`로 한 번에 전역 설치 (권장)**

```powershell
# 기본 3종 (video-transcribe, video-keyframes, video-notes)
npx skills add Paldom/video-to-skill -g

# 커스텀 스킬 (yt-nlm-notes — 저장소 공개 후 본인 GitHub 주소로 교체)
npx skills add fromsik/video_notes_agent_skills -g
```

**방법 2: GitHub 저장소 클론 후 직접 복사 (Private 저장소 / 전체 4종 일괄 복사)**

```powershell
git clone https://github.com/fromsik/video_notes_agent_skills.git "$env:TEMP\video-note-skills"
New-Item -ItemType Directory -Force -Path "$HOME\.agents\skills" | Out-Null
Copy-Item -Recurse -Force "$env:TEMP\video-note-skills\skills\*" "$HOME\.agents\skills\"
Remove-Item -Recurse -Force "$env:TEMP\video-note-skills"
```

**방법 3: 여러 PC 간 자동 동기화 (OneDrive 심볼릭 링크, 선택)**

```powershell
# Windows 개발자 모드 활성화 또는 관리자 권한 PowerShell 필요
$cloud = "$HOME\OneDrive\agent-skills"
$dst   = "$HOME\.agents\skills"
New-Item -ItemType Directory -Force -Path $dst | Out-Null

foreach ($name in @("video-transcribe", "video-keyframes", "video-notes", "yt-nlm-notes")) {
    New-Item -ItemType SymbolicLink -Path (Join-Path $dst $name) -Target (Join-Path $cloud $name)
}
```

---

## 설치 확인

설치 후 **아무 폴더에서나** 아래 명령이 모두 오류 없이 도움말을 출력하면 전역 경로가 정상 설정된 것입니다.

### macOS (`zsh` / `bash`)

```bash
python3 "$HOME/.agents/skills/video-transcribe/scripts/fetch_transcript.py" --help
python3 "$HOME/.agents/skills/video-keyframes/scripts/extract_frames.py" --help
python3 "$HOME/.agents/skills/yt-nlm-notes/scripts/run_notebooklm_note.py" --help
python3 "$HOME/.agents/skills/yt-nlm-notes/scripts/prepare_notebooklm_source.py" --help
python3 "$HOME/.agents/skills/yt-nlm-notes/scripts/build_markdown_note.py" --help
```

### Windows (PowerShell)

```powershell
python "$HOME/.agents/skills/video-transcribe/scripts/fetch_transcript.py" --help
python "$HOME/.agents/skills/video-keyframes/scripts/extract_frames.py" --help
python "$HOME/.agents/skills/yt-nlm-notes/scripts/run_notebooklm_note.py" --help
python "$HOME/.agents/skills/yt-nlm-notes/scripts/prepare_notebooklm_source.py" --help
python "$HOME/.agents/skills/yt-nlm-notes/scripts/build_markdown_note.py" --help
```

---

## 사용 방법

새 에이전트 대화를 열고 원하는 폴더에서 아래와 같이 요청하면 전역 스킬이 자동 활성화됩니다.

### 1. 에이전트가 직접 슬라이드·전사를 검증해 정리 (`video-notes`)
```text
https://www.youtube.com/watch?v=<VIDEO_ID> 노트정리해줘
```
생성 결과:
```text
<VIDEO_ID>/
├── note.md            # 타임스탬프 링크 + 인라인 스크린샷 포함 노트
├── frames/*.jpg       # 본문에 인용된 핵심 슬라이드/화면 캡처
├── transcript.json    # 타임스탬프 원본 전사 데이터
└── timeline.json      # 장면 전환 타임라인 메타데이터
```

### 2. NotebookLM 요약 + Notion/Obsidian 호환 스크린샷 노트 (`yt-nlm-notes`)
```text
https://www.youtube.com/watch?v=<VIDEO_ID> NotebookLM으로 요약하고 스크린샷 넣어서 마크다운 노트 만들어줘
```
생성 결과:
```text
<유튜브 영상 제목>.md
assets/
└── <VIDEO_ID>/
    ├── 01_00-16.jpg
    └── ...
```

---

## 자주 겪는 문제 해결 (Troubleshooting)

### 1. YouTube 자막 HTTP 429 오류 + 로컬 Whisper `metadata_errors` 오류
YouTube 자막 요청이 속도 제한(HTTP 429)에 걸려 로컬 `faster-whisper`로 전환될 때, Python 3.13+ 또는 최신 PyAV(`av>=14`) 환경에서는 `av.open() got an unexpected keyword argument 'metadata_errors'` 오류가 발생할 수 있습니다.

`uv`로 Python 3.12와 `av<14`를 고정해 실행하면 즉시 해결됩니다.

```bash
# macOS / Linux
uv run --python 3.12 --with faster-whisper --with "av<14" python "$HOME/.agents/skills/video-transcribe/scripts/fetch_transcript.py" "<youtube-url>" --out ".video-work/<video_id>" --force
```

```powershell
# Windows PowerShell
uv run --python 3.12 --with faster-whisper --with "av<14" python "$HOME/.agents/skills/video-transcribe/scripts/fetch_transcript.py" "<youtube-url>" --out ".video-work/<video_id>" --force
```

### 2. 재생목록 파라미터(`&list=...`)가 붙은 유튜브 URL
단일 영상 URL 뒤에 `&list=...`가 붙어 있으면 `yt-dlp`가 재생목록 전체를 조회할 수 있습니다. `&list=...` 부분을 제거하거나 `yt-dlp --no-playlist` 옵션을 사용하세요.

### 3. Windows PowerShell에서 `~` 경로가 인식되지 않는 문제
Windows PowerShell 5.1에서는 `python ~/.agents/...`처럼 `~`를 외부 실행 파일 인자로 넘길 때 홈 디렉터리로 자동 확장되지 않습니다. 반드시 `"$HOME/.agents/skills/..."` 형태를 사용하세요.

### 4. NotebookLM 인증 만료
`nlm login --check`가 실패하면 터미널에서 `nlm login`을 다시 실행해 브라우저 구글 로그인을 갱신하세요.

---

## 출처 및 라이선스 (Credits & License)

### 기본 3종 스킬 출처
- **원본 프로젝트:** [Paldom/video-to-skill](https://github.com/Paldom/video-to-skill)
- **원작자:** Paldom
- **라이선스:** MIT License
- **원본 스킬 경로:**
  - `video-transcribe`: [github.com/Paldom/video-to-skill/tree/main/skills/video-transcribe](https://github.com/Paldom/video-to-skill/tree/main/skills/video-transcribe)
  - `video-keyframes`: [github.com/Paldom/video-to-skill/tree/main/skills/video-keyframes](https://github.com/Paldom/video-to-skill/tree/main/skills/video-keyframes)
  - `video-notes`: [github.com/Paldom/video-to-skill/tree/main/skills/video-notes](https://github.com/Paldom/video-to-skill/tree/main/skills/video-notes)
- **전역 구성 시 로컬 수정 사항:**
  - macOS(`zsh`/`bash`)와 Windows(PowerShell) 전역 경로 호환을 위해 `SKILL.md` 내 스크립트 호출 경로를 `"$HOME/.agents/skills/..."`로 통일
  - Windows / Python 3.13+ 환경에서 `faster-whisper` 로컬 ASR 폴백 시 `uv run --python 3.12 --with faster-whisper --with "av<14"` 사용 안내 추가

### 커스텀 스킬 (`yt-nlm-notes`)
- **역할:** `Paldom/video-to-skill`의 `video-transcribe` 및 `video-keyframes` 결과물을 바탕으로 Google NotebookLM 요약과 본문 스크린샷 자동 삽입을 결합한 확장 스킬
- **연동 오픈소스 도구:** [`notebooklm-mcp-cli`](https://github.com/jacob-bd/gemini-notebook-mcp-cli) (`nlm` CLI / MCP, MIT License)
- **라이선스:** MIT License
