# Transcribo

[![React](https://img.shields.io/badge/React-20232A?logo=react&logoColor=61DAFB)](https://react.dev/)
[![Vite](https://img.shields.io/badge/Vite-646CFF?logo=vite&logoColor=white)](https://vite.dev/)
[![Python](https://img.shields.io/badge/Python-3.13+-3776AB?logo=python&logoColor=white)](https://www.python.org/)
[![FastAPI](https://img.shields.io/badge/FastAPI-009688?logo=fastapi&logoColor=white)](https://fastapi.tiangolo.com/)
[![Whisper](https://img.shields.io/badge/Whisper-OpenAI-412991)](https://github.com/openai/whisper)
[![yt-dlp](https://img.shields.io/badge/yt--dlp-powered-FF0000?logo=youtube&logoColor=white)](https://github.com/yt-dlp/yt-dlp)
[![Windows](https://img.shields.io/badge/Windows-supported-0078D4?logo=windows&logoColor=white)](https://www.microsoft.com/windows)

Built by **daxler boi**

**Live app:** https://transcribo-g0n0.onrender.com/

Transcribo is an Instagram Reels-first transcription app. Paste a public Instagram Reel link to turn spoken audio into a readable transcript with timestamps. You can also transcribe supported YouTube links or upload an audio/video file. The interface is designed around a simple mobile-friendly workflow, with transcript copying, subtitle exports and a personal history panel.

---

## Features

- **Instagram Reels-first workflow** — The main input is optimized for pasting an Instagram Reel URL. Instagram is the primary platform experience; YouTube remains supported.
- **YouTube transcription** — Attempts to retrieve available captions before using the configured fallback pipeline.
- **Audio/video uploads** — Select or drag and drop a supported media file. The current web interface displays a 24 MB upload limit; server-side limits are configured separately.
- **Full transcript and timestamps** — Read the complete transcript alongside timestamped segments when the transcription engine returns them.
- **Copy and export** — Copy the full transcript or export available transcript data as `.txt`, `.srt` or `.vtt` files.
- **Personal history** — Open the slide-in history sidebar to revisit previous transcriptions, start a fresh session, or remove an entry.
- **Account access** — Register, log in and log out using JWT-based authentication.
- **Theme control** — Switch between light and dark appearance.
- **Responsive interface** — A mobile-first layout with touch-friendly controls, readable transcript cards and layouts that adapt to smaller screens.
- **Security controls** — URL validation, upload limits, temporary-file cleanup, PBKDF2 password hashing and signed JWTs. DNS checks do not replace network-level egress restrictions.

---

## How It Is Built

The project follows a single-service architecture:

1. **React frontend** is built to static files (`dist/`) via Vite.
2. **FastAPI backend** serves both the API routes and the built frontend from one port.
3. No separate dev server needed in production — just run `start.bat` and open `http://localhost:8000`.

The frontend handles three states: loading (token validation), auth page (login/register), and transcribe page (the main interface with URL input, file upload, and history sidebar). The backend handles URL validation, platform detection, language selection, file transcription, and transcription orchestration.

**Auth is pure Python stdlib** — no passlib, no bcrypt, no python-jose. Uses `hashlib.pbkdf2_hmac` for password hashing and `hmac` + `base64` for JWT signing. This means zero C-extension build failures and full Python 3.14 compatibility.

**Database is SQLite** — one local database file, WAL journaling and a one-time import of legacy `backend/data.json` records. Set `DATA_DIR` to a persistent volume in hosted deployments.

---

## Tech Stack

### Frontend
- **React 19** — UI framework
- **Vite 8** — Build tool and dev server
- **CSS** — Custom responsive CSS, without a styling framework
- **Interface** — Instagram-first URL entry, responsive upload area, transcript/result cards, export controls, history sidebar, and light/dark theme toggle
- **Icons** — Lightweight inline SVG icons for the interface

### Backend
- **Python 3.13+** — Runtime
- **FastAPI** — REST API framework (async)
- **stdlib only for auth** — `hashlib.pbkdf2_hmac` (password hashing), `hmac` + `base64` (JWT)
- **youtube-transcript-api** — Fetch existing YouTube captions (instant)
- **yt-dlp** — Download audio from YouTube/Instagram
- **OpenAI Whisper (optional)** — Speech-to-text fallback for videos without captions and local file uploads; install `backend/requirements-whisper.txt` and set `WHISPER_ENABLED=1`
- **Uvicorn** — ASGI server

### Database
- **SQLite** (`transcribo.sqlite3`) — Embedded storage with WAL journaling. Legacy `backend/data.json` data is imported once when the new database is first initialized. Back up the SQLite file and mount `DATA_DIR` on persistent storage for hosted deployments.

---

## Architecture Overview

```
User's Browser
      │
      ▼
FastAPI Backend (localhost:8000)
  Serves: built React frontend + API routes
  SQLite database (DATA_DIR/transcribo.sqlite3)
      │
      ├── Auth System ──► SQLite database
      │      ├─ POST /api/auth/register
      │      ├─ POST /api/auth/login
      │      ├─ POST /api/auth/logout
      │      └─ GET  /api/auth/me
      │
      ├── Transcription (URL)
      │      ├─ YouTube ──► YouTube Transcript API (instant)
      │      │              └─► youtubetranscript.com (fallback)
      │      │              └─► requests.Session with cookies (last resort)
      │      └─ Instagram ──► yt-dlp + Whisper (download + transcribe)
      │
      ├── Transcription (File Upload)
      │      └─ Upload ──► Save to temp dir ──► Whisper transcribe
      │
      └── History
             ├─ GET    /api/history
             ├─ GET    /api/history/{id}
             ├─ PATCH  /api/history/{id}/title
             └─ DELETE /api/history/{id}
```

The frontend is pre-built (`npm run build`) and served as static files by FastAPI. API routes are registered first, then the catch-all static file mount serves the frontend for any non-API path.

---

## Code Walkthrough

### Backend

#### `backend/main.py`
The FastAPI application entry point.

- Creates the FastAPI app with CORS middleware
- Includes the auth router (`/api/auth/*`)
- Defines `/api/transcribe` — accepts `{ "url": "..." }`, validates URL, runs transcription pipeline with 10-minute timeout
- Defines `/api/transcribe-file` — accepts multipart file upload, saves to temp dir, transcribes with Whisper
- Defines history CRUD endpoints (`/api/history/*`)
- Serves built frontend from `../video-transcriber-frontend/dist/`
- `/api/health` — health check

```python
# Heavy transcription runs in a thread pool to not block the event loop
result = await run_transcription(process_url, req.url)  # worker slot remains held until thread exits
```

#### `backend/auth.py`
Authentication system with pure-stdlib JWT.

- **Register** (`POST /api/auth/register`) — Normalizes and validates email + password (min 10 characters), checks duplicates, hashes password with `hashlib.pbkdf2_hmac`, stores user, returns JWT token
- **Login** (`POST /api/auth/login`) — Finds user by email, verifies password hash, returns JWT token
- **Logout** (`POST /api/auth/logout`) — Adds current token to a blacklist stored on the user document
- **Me** (`GET /api/auth/me`) — Returns the authenticated user's info
- **JWT creation** — Tokens contain `sub` (email) and `exp` (7 days), signed with HMAC-SHA256 using `hmac` + `base64`
- **Auth middleware** — `get_current_user()` dependency decodes JWT, looks up user, checks token blacklist

No external auth libraries. Everything uses `hashlib`, `hmac`, `base64`, `json`, `secrets`, and `uuid` from Python's standard library.

#### `backend/transcriber.py`
The core transcription engine.

- **`validate_url(url)`** — Security filter: checks URL is not empty and under 2048 chars, only allows `http`/`https` schemes, rejects private/internal IP addresses (SSRF guard)
- **`process_url(url)`** — Orchestrator: detects platform, for YouTube tries the transcript pipeline, for everything else downloads audio + Whisper
- **YouTube pipeline:**
  1. `_fetch_transcript_with_cookies()` — Uses `requests.Session()` with cookies from `YOUTUBE_COOKIES` env var to scrape `ytInitialPlayerResponse` from YouTube page
  2. `YouTubeTranscriptApi().fetch()` — Tries 12 languages in preference order
  3. `_fetch_transcript_fallback()` — Queries `youtubetranscript.com` API
- **`download_audio(url)`** — Uses yt-dlp to download worst-quality audio, converts to MP3. Creates temp directory, cleans up on both success and failure.
- **`transcribe_audio(audio_path)`** — Loads Whisper `base` model, transcribes audio, returns text + segments
- **Cookie bypass** — If YouTube blocks the server IP, set `YOUTUBE_COOKIES` env var to base64-encoded JSON cookies from your browser

#### `backend/database.py`
SQLite document-store abstraction.

- Stores records in `DATA_DIR/transcribo.sqlite3`
- Enables SQLite WAL journaling and transactional writes
- Imports legacy `backend/data.json` records once when the new database is empty
- Methods: `find_one()`, `insert_one()`, `update_one()`, `delete_one()`, `find_many()`
- All methods are async, called with `await` throughout auth and history routes
- Auto-assigns UUIDs for `_id`, timestamps for `created_at`
- Uses SQLite transactions and indexed collection/id lookups

Methods:
```python
find_one(collection, query)           # Returns first matching doc or None
insert_one(collection, doc)           # Returns doc with auto-assigned _id
update_one(collection, query, update) # Returns True/False
delete_one(collection, query)         # Returns True/False
find_many(collection, query, sort_by, reverse)  # Returns list of docs
```

#### `backend/requirements.txt`
```
fastapi>=0.115
uvicorn>=0.32
yt-dlp>=2024.12
youtube-transcript-api>=0.6
pydantic>=2.0
python-multipart>=0.0.18
python-dotenv>=1.0
```

No C-extension dependencies. Pure Python only. No passlib, no bcrypt, no python-jose, no pymongo, no motor, no cryptography.

---

### Frontend

#### `video-transcriber-frontend/src/main.jsx`
React entry point. Wraps the entire app in `AuthProvider` to make auth state available everywhere.

#### `video-transcriber-frontend/src/App.jsx`
Main application component. The signed-in workspace is Instagram-first: its primary call to action is to paste an Instagram Reel URL, while YouTube links and local media uploads remain secondary supported inputs. Contains three logical views:

1. **Loading screen** — Shown while checking if an existing JWT token is still valid
2. **Auth page** — Login or Register form with error display and mode switching
3. **Transcribe page** — The main interface:
   - Compact header with history toggle, app identity, theme control and account actions
   - Instagram Reel URL field with a platform-aware transcription action
   - Secondary drag-and-drop audio/video upload area
   - Loading and error feedback
   - Results with platform label, full transcript, timestamped segments, copy and export actions
   - Slide-in history sidebar for saved results

Key components:
- `AuthPage` — Login/register form with email + password inputs, submit, error display
- `Sidebar` — History panel with new-chat button, scrollable list of past transcriptions, delete button per item
- `TranscribePage` — Main interface orchestrating URL transcription, file upload, history management

Inline SVG icons are used for the brand mark, YouTube result label, navigation and common actions. Instagram is identified with text rather than a large platform logo.

#### `video-transcriber-frontend/src/AuthContext.jsx`
React context for authentication state management.

- **State**: `user`, `token`, `loading`
- **On mount**: Checks localStorage for token, validates against `/api/auth/me`, clears invalid tokens
- **`login(email, password)`**: POST to `/api/auth/login`, stores token, sets user
- **`register(email, password)`**: POST to `/api/auth/register`, stores token, sets user
- **`logout()`**: POST to `/api/auth/logout`, clears token and user state

#### `video-transcriber-frontend/src/App.css`
Custom styling for the complete application. The latest UI pass adds a clearer typographic hierarchy, a more prominent Instagram-first heading, a refined URL-entry panel, quieter upload treatment, improved transcript cards, timestamp chips, more consistent action buttons, and subtle depth for the history and authentication panels. Mobile layouts use stacked controls, full-width actions, safe-area spacing and touch-friendly targets. Keyboard focus states and reduced-motion preferences are also supported.

#### `video-transcriber-frontend/vite.config.js`
Vite configuration with API proxy for development. Proxies `/api/*` requests to FastAPI on port 8000 with 10-minute timeout.

---

## Authentication Flow

```
Register / Login
      │
      ▼
User submits email + password
      │
      ▼
Backend validates input
      │
      ├── Register: checks duplicates, hashes password (pbkdf2_hmac), stores user
      └── Login: finds user, verifies password hash
      │
      ▼
Backend creates JWT token (HMAC-SHA256, 7-day expiry)
      │
      ▼
Frontend stores token in localStorage
      │
      ▼
User is logged in — sees the Transcribe page
      │
      ▼
On every page load, token is validated via GET /api/auth/me
If invalid/expired → user is logged out automatically

Logout
      │
      ▼
Token is added to server-side blacklist
Token removed from localStorage
User sees the login page again
```

---

## Transcription Pipeline (YouTube)

```
User pastes YouTube URL
      │
      ▼
URL validation — scheme, length, SSRF guard
      │
      ▼
extract_video_id() — regex for v= / youtu.be/ / shorts/
      │
      ▼
1. _fetch_transcript_with_cookies()
   └── requests.Session() with YOUTUBE_COOKIES
       └── Scrapes ytInitialPlayerResponse from YouTube page
           └── Parses caption tracks, fetches in JSON format
      │
      (if fails)
      ▼
2. YouTubeTranscriptApi().fetch()
   └── Tries 12 languages in preference order
      │
      (if fails)
      ▼
3. _fetch_transcript_fallback()
   └── Queries youtubetranscript.com API
      │
      (if all fail)
      ▼
Returns error — explains how to fix (cookies or local)
```

## Transcription Pipeline (File Upload)

```
User selects file + clicks "Transcribe file"
      │
      ▼
File extension validated (.mp3, .mp4, .wav, .webm, .ogg, .mov, .avi, .mkv)
      │
      ▼
File saved to temp directory
      │
      ▼
Whisper base model transcribes audio
      │
      ▼
Returns text + timestamped segments
      │
      ▼
Temp directory cleaned up
Result saved to history
```

---

## API Reference

### Auth Endpoints

#### `POST /api/auth/register`
Create a new account and get a JWT token.

**Request:**
```json
{ "email": "user@example.com", "password": "mypassword" }
```

**Response (201):**
```json
{
  "access_token": "eyJ...",
  "token_type": "bearer",
  "user": { "id": "uuid", "email": "user@example.com" }
}
```

**Errors:** `400` (validation), `409` (duplicate email)

#### `POST /api/auth/login`
Sign in with existing credentials.

**Request:**
```json
{ "email": "user@example.com", "password": "mypassword" }
```

**Response (200):**
```json
{
  "access_token": "eyJ...",
  "token_type": "bearer",
  "user": { "id": "uuid", "email": "user@example.com" }
}
```

**Errors:** `401` (invalid credentials)

#### `POST /api/auth/logout`
Revoke the current JWT token.
- **Auth:** Required (Bearer token)
- **Response (200):** `{ "message": "Logged out" }`

#### `GET /api/auth/me`
Get the currently authenticated user.
- **Auth:** Required (Bearer token)
- **Response (200):** `{ "id": "uuid", "email": "user@example.com" }`

### Transcription Endpoints

#### `POST /api/transcribe`
Transcribe a video URL.

**Request:**
```json
{ "url": "https://youtu.be/dQw4w9WgXcQ" }
```

**Auth:** Required (Bearer token)

**Response (200):**
```json
{
  "text": "We're no strangers to love...",
  "platform": "youtube",
  "url": "https://youtu.be/dQw4w9WgXcQ",
  "segments": [
    { "start": 1.36, "end": 3.04, "text": "[music]" },
    { "start": 3.04, "end": 6.12, "text": "We're no strangers to love..." }
  ]
}
```

**Errors:** `400` (invalid URL), `408` (timeout), `502` (YouTube blocked), `500` (server error)

#### `POST /api/transcribe-file`
Transcribe an uploaded audio/video file.

**Request:** Multipart form with `file` field
- **Auth:** Required (Bearer token)
- **Accepted types:** `.mp3`, `.mp4`, `.m4a`, `.wav`, `.webm`, `.ogg`, `.mov`, `.avi`, `.mkv`
- **Max size:** 250MB (configurable with `MAX_FILE_SIZE`)

**Response (200):** Same format as `POST /api/transcribe` with `"platform": "local"`

### History Endpoints

#### `GET /api/history`
List all transcriptions for the authenticated user.
- **Auth:** Required (Bearer token)
- **Response (200):** Array of `{ id, title, url, platform, created_at }`

#### `GET /api/history/{id}`
Get a full transcription with text and segments.
- **Auth:** Required (Bearer token)
- **Response (200):** `{ id, title, url, platform, text, segments, created_at }`

#### `PATCH /api/history/{id}/title`
Rename a transcription.
- **Auth:** Required (Bearer token)
- **Request:** `{ "title": "New name" }`

#### `DELETE /api/history/{id}`
Delete a transcription.
- **Auth:** Required (Bearer token)

### Health Check

#### `GET /api/health`
- **Response (200):** `{ "status": "ok" }`

---

## Security Implementation

| # | Fix | File:Line |
|---|-----|-----------|
| 1 | **CORS locked down** — pinned to specific origins, not wide-open `["*"]` | `main.py` |
| 2 | **URL scheme validation** — Only `http`/`https` allowed. Blocks `file://`, `ftp://`, `data://` | `transcriber.py` |
| 3 | **URL length limit** — Capped at 2048 characters | `transcriber.py` |
| 4 | **URL network checks** — Resolves hostnames and rejects non-public IP targets; enforce outbound network restrictions too because redirects/DNS changes can bypass application-level checks | `transcriber.py` |
| 5 | **Temp dir cleanup** — Every download/file upload gets an isolated temp dir, cleaned up on both success and error | `transcriber.py` |
| 6 | **Password hashing** — PBKDF2-HMAC-SHA256 with random salt | `auth.py` |
| 7 | **JWT token blacklist** — Logout adds token to server-side blacklist, checked on every authenticated request | `auth.py` |
| 8 | **File type validation** — Only accepted audio/video extensions allowed for upload | `main.py` |
| 9 | **File size limit** — 250MB default, enforced while streaming the upload | `main.py` |
| 10 | **Worker limits** — Bounds concurrent transcriptions and retains worker slots/temp files until timed-out threads actually finish | `main.py` |

---

## Environment Variables

| Variable | Default | Description |
|----------|---------|-------------|
| `JWT_SECRET` | local development fallback | Secret for signing JWT tokens; required when `ENVIRONMENT=production` |
| `YOUTUBE_COOKIES` | — | Base64-encoded JSON cookies from browser (bypass YouTube IP block) |
| `WHISPER_ENABLED` | `0` | Set to `1` after installing `backend/requirements-whisper.txt` to enable Whisper |

---

## Setup & Running

### Prerequisites
- Python 3.13+
- Node.js 24+
- npm 11+

### Install

```bash
# Backend
cd backend
pip install -r requirements.txt

# Frontend
cd ../video-transcriber-frontend
npm install
```

### Run

**Option A — Production (single command):**
```bash
start.bat
```
Builds frontend, starts backend on `http://localhost:8000`. Open in browser.

**Option B — Development (two terminals, hot reload):**

Terminal 1 (Backend):
```bash
cd backend
uvicorn main:app --host 127.0.0.1 --port 8000 --reload
```

Terminal 2 (Frontend):
```bash
cd video-transcriber-frontend
npm run dev
```

Open **http://localhost:5173** — Vite proxies `/api/*` to the backend.

### Production Deploy

```bash
cd video-transcriber-frontend
npm run build
cd ../backend
uvicorn main:app --host 0.0.0.0 --port 8000 --timeout-keep-alive 600
```

Visit **http://localhost:8000** — backend serves both API and built frontend.

---

## Project Structure

```
video-transcriber/
│
├── backend/
│   ├── main.py                # FastAPI server — CORS, routes, transcribe, file upload, history, static files
│   ├── auth.py                # Register, Login, Logout, /me — pure stdlib JWT (no passlib/jose)
│   ├── transcriber.py         # YouTube Transcript API + Whisper + cookie bypass + URL validation
│   ├── database.py            # JSON file database (find_one, insert_one, update_one, delete_one)
│   ├── data.json              # Database file (gitignored, auto-created on first write)
│   ├── data.sample.json       # Database template
│   ├── requirements.txt       # Python dependencies (pure Python, no C extensions)
│   ├── .env.example           # Environment variables template
│   └── serve.bat              # Background server launcher
│
├── video-transcriber-frontend/
│   ├── src/
│   │   ├── main.jsx           # React entry point with AuthProvider wrapper
│   │   ├── App.jsx            # Main app: auth page + transcribe page + sidebar + file upload
│   │   ├── AuthContext.jsx    # Auth state management (JWT in localStorage)
│   │   ├── App.css            # Styles: layout, header, inputs, results, sidebar, auth forms
│   │   └── index.css          # Global base styles (reset, font, background)
│   ├── index.html             # HTML entry point
│   ├── vite.config.js         # Vite config with /api proxy to backend (dev mode)
│   └── package.json           # Node dependencies
│
├── start.bat                  # One-click launcher: builds frontend, starts backend
├── .gitignore
└── README.md
```

---

## Platform & Deployment Notes

- **Instagram-first, not Instagram-only** — The interface prioritizes Instagram Reels. YouTube links and local audio/video files are also supported.
- **Hosted transcription dependencies** — URL transcription and local uploads depend on the backend's configured extraction/transcription tools. Whisper is optional and disabled by default unless installed and enabled with `WHISPER_ENABLED=1`.
- **YouTube availability** — YouTube may restrict requests from hosted server IPs. If caption retrieval is blocked, configure `YOUTUBE_COOKIES` where appropriate or test locally.
- **Upload limits** — The current frontend displays a 24 MB file limit. The backend also enforces its own configurable upload limit; keep the two settings aligned when changing deployment limits.
- **Persistent storage** — Mount `DATA_DIR` to a persistent volume in hosted deployments so the SQLite database and user history survive redeploys.
- **Authentication** — Uses standard-library password hashing and HMAC-signed JWTs.
- **History** — Transcription results are saved to SQLite and can be reopened or deleted from the history sidebar.

---

## Author

Created and maintained by `daxler_boi`.
