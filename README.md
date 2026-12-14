# Claude Creative Studio

A video production platform: a client describes a video (or uploads footage, photos and a logo), the
Claude Creative Orchestrator writes a plan with a cost estimate, the client approves it (Professional
mode) or lets it run (Automatic mode), and a 13-stage job edits, voices, subtitles, mixes, checks and
exports the video for each platform.

```
backend/          FastAPI modular monolith (Python 3.13), SQLAlchemy, Alembic, Celery
  app/modules/    one folder per domain: authentication, tenants, projects, media, jobs, timeline,
                  video_processing, creative_orchestrator, agents, skills, model_router, providers,
                  quality_control, branding, billing, analytics, admin, ...
  tests/          22 end-to-end and unit tests (real FFmpeg renders, S3 via moto)
creative-skills/  40 skills (SKILL.md + YAML front matter), loaded and validated at start-up
renderers/        remotion/ and hyperframes/ projects driven by the motion-graphics adapters
mobile/           Flutter app (Android + web), Arabic/English, right-to-left
docker-compose.yml, Dockerfile, .github/workflows/ci.yml, .env.example
```

## Run it locally (no Docker)

Needs Python 3.13, FFmpeg 6+, a font with Arabic glyphs (DejaVu Sans or Noto), and Node 22 for the
motion-graphics renderers.

```bash
cd backend
python3.13 -m venv .venv && source .venv/bin/activate
pip install -r requirements-dev.txt
alembic upgrade head                      # SQLite at backend/data/ccs.db by default
uvicorn app.main:app --reload             # http://localhost:8000/docs
pytest -q                                 # 22 tests, about 2 minutes
```

Defaults for development: SQLite, local disk storage under `backend/data/`, jobs run in a background
thread (`CCS_JOB_EXECUTOR=inline`). Everything is configured with `CCS_*` environment variables; see
`.env.example` and `backend/app/core/config.py`.

### Claude and ElevenLabs

No keys are stored in the code. Without them the platform still works end to end: plans come from the
built-in rule planner, English voice-over from the local speech engine, and Arabic jobs are subtitled
instead of voiced (the job result says so).

- **Claude** (planning, scripts, frame review): `ant auth login   # or set ANTHROPIC_API_KEY`.
  If Claude Code warns that its own `/login` is expiring or has ended, run `/login` there first.
  Model `claude-opus-5-5`, effort `medium`, structured output for the plan. When Claude declines a
  request, that step stops with a clear error (`code: "declined"`, HTTP 422, message "Claude declined this
  request") that the app shows; it is not retried on another model. Set `CCS_CLAUDE_REFUSAL_FALLBACKS=true`
  only if you want Claude's server-side fallbacks (`server-side-fallback-2026-07-01`, `fallbacks: "default"`)
  to answer declined requests with another model instead.
- **ElevenLabs** (Arabic and multilingual voice): set `ELEVENLABS_API_KEY` and optionally
  `CCS_ELEVENLABS_DEFAULT_VOICE_ID`. Model `eleven_multilingual_v2`.
- Runway and Google Veo appear in the provider list as "not connected"; the router never picks them.

### Everything free

With no keys at all the platform still produces finished videos, using only free engines:

| Step | Free engine | Paid option (off unless you add a key) |
|---|---|---|
| Plan and script | built-in rule planner, or **Ollama** (`qwen2.5:7b`, Apache-2.0) on your own machine: `CCS_OLLAMA_URL` | Claude |
| Voice-over (Arabic + English) | **Piper** (`ar_JO-kareem-medium`, `en_US-lessac-medium`; program GPL-3.0, run as a separate program; voices MIT) | ElevenLabs |
| Music | procedural music bed | none |
| Motion graphics | FFmpeg engine, HyperFrames (Apache-2.0) | Remotion needs a licence above 3 people |
| Editing, subtitles, export, quality checks | FFmpeg | none |

Piper voices are built into the Docker image. Outside Docker:
`pip install piper-tts && python -m piper.download_voices --download-dir backend/data/voices ar_JO-kareem-medium en_US-lessac-medium`.
For Ollama: `docker compose --profile llm up -d`, then `docker compose exec ollama ollama pull qwen2.5:7b`, and set
`CCS_OLLAMA_URL=http://ollama:11434`. On a CPU-only server a plan takes a few minutes instead of seconds.

### Motion graphics: Remotion and HyperFrames

Both sit behind the same adapter interface (`backend/app/modules/providers/motion_renderers.py`) and
receive the same composition spec (title cards, lower thirds, call-to-action, kinetic text, Arabic
right-to-left). The model router picks one per scene; when neither is available it falls back to the
built-in FFmpeg motion engine, so jobs never stop for lack of a browser.

| Engine | Licence | How it is used | To turn it on |
|---|---|---|---|
| HyperFrames (HeyGen) | Apache-2.0; uses GSAP under GSAP's standard licence | writes an HTML composition, runs `npx hyperframes lint` then `npx hyperframes render` | `cd renderers/hyperframes && npm ci`, a Chrome/Chromium the CLI can find (or `CCS_CHROME_PATH`), `CCS_HYPERFRAMES_ENABLED=true` |
| Remotion | free for individuals, for-profit companies with up to 3 people, non-profits and evaluation; otherwise a Remotion Company License | renders the `MotionScene` composition in `renderers/remotion/src` with `npx remotion render` and props from the spec | `cd renderers/remotion && npm ci && npx remotion browser ensure`, then set `CCS_REMOTION_LICENSE` to the licence that applies (`individual`, `small_company`, `nonprofit`, `evaluation` or `company`) |

Remotion stays off until `CCS_REMOTION_LICENSE` is set, so nobody uses it by accident under the wrong
terms. Telemetry for both is switched off in the Docker image.

## Run it with Docker

```bash
cp .env.example .env        # set CCS_JWT_SECRET at least
docker compose up --build   # api :8000, MinIO console :9001
```

Services: PostgreSQL 16, Redis 7, MinIO (S3) with the `ccs-media` bucket, the API (runs
`alembic upgrade head` on start), a Celery worker for the 13-stage jobs and Celery beat for stalled-job
recovery. The image includes FFmpeg, Arabic fonts, Node 22 and both renderers. In production the API
refuses to start without `CCS_JWT_SECRET` and `CCS_DATABASE_URL`. If phones reach MinIO through another
address, set `CCS_S3_PUBLIC_ENDPOINT_URL` so signed upload and download links are made for that address.

## The mobile app

```bash
cd mobile
flutter pub get
flutter run --dart-define=CCS_API=http://10.0.2.2:8000     # Android emulator → your machine
flutter build apk --dart-define=CCS_API=https://api.example.com
flutter build web
flutter test                                               # unit and widget tests
CCS_TEST_API=http://127.0.0.1:8000 CCS_TEST_MEDIA=/path/clip.mp4 flutter test test/live_server_test.dart
```

**On the phone, no server (the default).** The app carries its own small server (`mobile/lib/local/`) that
answers the same API paths the screens use, so nothing has to be running anywhere and no account is needed:

- projects, settings, versions and jobs are kept in one JSON file in the app's own folder;
- picked videos and pictures are copied into that folder and read with FFprobe;
- the plan is written by rules on the phone (the same rules the server falls back to without Claude);
- narration is spoken by the phone's own text-to-speech voices (when the language's voice is installed);
- titles, captions and backgrounds are drawn by Flutter, so Arabic is joined and right to left;
- FFmpeg on the phone (ffmpeg-kit) cuts and scales the clips, lays the text over them, adds the voice and a
  generated music bed, and checks the finished MP4 (length, size, audio);
- the finished video plays in the app and can be saved to the gallery or shared.

What needs the internet or a server, and so is not done on the phone: AI-generated video and pictures, plans
written by Claude, ElevenLabs voices, and 4K output (the phone makes 1080p). A server can still be used: Settings >
Where the app works > Server (advanced).

The server address can also be changed in the app (sign-in page and Settings). The release build allows plain
`http`, so a server on your Wi-Fi works: run the backend on your computer and enter `http://<computer's LAN IP>:8000`
on the phone. CI builds the release APK, installs and opens it on an Android emulator, runs
`integration_test/app_test.dart` there against a real server, and publishes the APK as a GitHub release. Set the
repository secrets `CCS_KEYSTORE_B64`, `CCS_KEYSTORE_PASSWORD`, `CCS_KEY_ALIAS` and `CCS_KEY_PASSWORD` to sign it
with your own key; otherwise it is signed with a debug key. On a phone, the APK built this way finds the free
server below by itself; any other server's address goes in the server button at the top of the sign-in page.

**Continue without an account:** the sign-in page has a guest button (`POST /api/v1/auth/guest`). A guest can be
saved later with an email and password from Settings (`POST /api/v1/auth/guest/upgrade`), keeping its projects.

### Running the server for free

- **One tap, no setup (GitHub Codespaces):** in the app, Server connection > "Start the free server" opens
  `https://codespaces.new/<owner>/<repo>/tree/<branch>?quickstart=1`. The codespace (`.devcontainer/`) installs the
  server, Piper voices and FFmpeg, starts the server, gives it a public address through a Cloudflare quick tunnel
  (no account), and writes that address to `server.json` on the branch `ccs-server`, where the app reads it
  ("Find my server"). Free within GitHub's monthly Codespaces allowance; it stops after 30 minutes without use and
  the address changes on each start. Anyone who has the address can make a guest account on it.
- **Your own computer:** `docker compose up`, phone on the same Wi-Fi, server address `http://<LAN IP>:8000`, and set
  `CCS_S3_PUBLIC_ENDPOINT_URL=http://<LAN IP>:9000`.
- **Oracle Cloud Always Free:** an Arm VM with 2 OCPUs and 12 GB of memory (Oracle's current limit) runs the whole
  Docker stack. Open ports 8000 and 9000. Oracle may reclaim a VM that stays almost idle for 7 days.

Screens: splash, onboarding, sign-in / sign-up / forgot password / email confirmation, dashboard (credits, cost, minutes,
storage, projects in progress and completed, recent projects, shortcuts), new project (10 types,
Automatic or Professional), creative workspace (request, attachments with resumable upload, duration,
aspect, quality, fps, language, style, cost tier, credit limit, voice-over, subtitles, music, platforms,
plan preview with scenes, agents and cost, approve and produce), project detail (overview and running
job, script, storyboard, timeline, media, versions with restore, quality report, deliverables with
download links, change only the music or only the subtitles), media library, rendering center with live
stages, cancel and resume, settings (language, server, signed-in devices, credits, providers, sign out
everywhere).

Uploads are split into parts, each part is retried, and an interrupted upload resumes with only the
missing parts, also after the app restarts. Tokens live in the Android keystore; an expired access token
is refreshed once for all waiting calls, and a reused refresh token signs every device out.

## API

REST under `/api/v1`, OpenAPI at `/docs`. Errors always look like
`{"error": {"code", "message", "details", "request_id"}}`. `POST /projects/{id}/produce` takes an
`Idempotency-Key` so a retried tap never starts or pays for a second job. Every request can carry
`X-Org-Id`; data from another organisation answers 404 or 403.

## What is not done yet

- Section 20 of the specification (cost tiers) was cut off after "Balanced". Economy, Balanced and
  Premium exist as multipliers and model preferences; the rest of that section needs the full text.
- Blender scenes: the adapter interface exists, no Blender renderer is wired.
- Runway, Veo and other generative video providers are listed but not connected.
- Payments: credits are granted at sign-up and spent per job; there is no checkout.
- Speech-to-text (Whisper) for subtitling uploaded footage is not wired yet; subtitles come from the script.
- Remotion and HyperFrames renders were checked with lint and adapter tests here; full renders need a
  Chrome binary, which this build machine could not download.
- PostgreSQL and the Docker stack were checked with Alembic's offline SQL and YAML validation, not by
  running containers.
