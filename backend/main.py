import os
import asyncio
import tempfile
import shutil
import logging
from pathlib import Path
from fastapi import FastAPI, HTTPException, Depends, UploadFile, File
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from transcriber import process_url, validate_url, transcribe_audio
from auth import router as auth_router, get_current_user
from database import find_many, find_one, insert_one, update_one, delete_one

AUDIO_EXTS = {".flac", ".m4a", ".mp3", ".mpeg", ".mpga", ".wav", ".webm", ".ogg", ".mp4"}
# Keep uploads within Groq free-tier file limits by default; can be raised deliberately via Render env.
MAX_FILE_SIZE = int(os.getenv("MAX_FILE_SIZE", str(24 * 1024 * 1024)))
TRANSCRIPTION_TIMEOUT = int(os.getenv("TRANSCRIPTION_TIMEOUT", "600"))
TRANSCRIPTION_SEMAPHORE = asyncio.Semaphore(max(1, int(os.getenv("MAX_CONCURRENT_TRANSCRIPTIONS", "1"))))

async def run_transcription(func, *args, on_finished=None):
    """Keep the worker slot and temporary files alive until the thread really exits."""
    await TRANSCRIPTION_SEMAPHORE.acquire()
    loop = asyncio.get_running_loop()
    worker = loop.run_in_executor(None, func, *args)

    def finished(task):
        try:
            task.exception()
        except (asyncio.CancelledError, Exception):
            pass
        finally:
            if on_finished:
                on_finished()
            TRANSCRIPTION_SEMAPHORE.release()

    worker.add_done_callback(finished)
    return await asyncio.wait_for(asyncio.shield(worker), timeout=TRANSCRIPTION_TIMEOUT)
ORIGINS = [origin.strip() for origin in os.getenv("ORIGINS", "http://localhost:5173,http://127.0.0.1:5173,http://localhost:4173").split(",") if origin.strip()]

app = FastAPI(title="Transcribo API")
app.add_middleware(
    CORSMiddleware,
    allow_origins=ORIGINS,
    allow_credentials=True,
    allow_methods=["GET", "POST", "PATCH", "DELETE"],
    allow_headers=["Authorization", "Content-Type"],
)
app.include_router(auth_router)


class TranscribeRequest(BaseModel):
    url: str = Field(min_length=1, max_length=2048)


class TranscribeResponse(BaseModel):
    text: str
    platform: str
    url: str
    segments: list[dict]


class RenameRequest(BaseModel):
    title: str = Field(min_length=1, max_length=120)


@app.post("/api/transcribe", response_model=TranscribeResponse)
async def transcribe(req: TranscribeRequest, user: dict = Depends(get_current_user)):
    validate_url(req.url)
    try:
        result = await run_transcription(process_url, req.url)
        title = result.get("segments", [{}])[0].get("text", req.url)[:80]
        await insert_one("transcriptions", {
            "user_email": user["email"], "title": title, "url": req.url,
            "platform": result["platform"], "text": result["text"], "segments": result["segments"],
        })
        return result
    except asyncio.TimeoutError:
        raise HTTPException(408, "Transcription timed out. The worker may finish in the background; please wait before retrying.")
    except HTTPException:
        raise
    except Exception:
        logging.exception("Unexpected error while transcribing URL")
        raise HTTPException(500, "Transcription failed. Check the server logs for details.")


@app.get("/api/history")
async def list_history(user: dict = Depends(get_current_user)):
    items = await find_many("transcriptions", {"user_email": user["email"]}, sort_by="created_at", reverse=True)
    return [{"id": t["_id"], "title": t.get("title", t["url"]), "url": t["url"], "platform": t["platform"], "created_at": t["created_at"]} for t in items]


@app.patch("/api/history/{item_id}/title")
async def rename_history(item_id: str, req: RenameRequest, user: dict = Depends(get_current_user)):
    item = await find_one("transcriptions", {"_id": item_id, "user_email": user["email"]})
    if not item:
        raise HTTPException(404, "Not found")
    await update_one("transcriptions", {"_id": item_id, "user_email": user["email"]}, {"title": req.title.strip()[:120]})
    return {"ok": True}


@app.delete("/api/history/{item_id}")
async def delete_history(item_id: str, user: dict = Depends(get_current_user)):
    item = await find_one("transcriptions", {"_id": item_id, "user_email": user["email"]})
    if not item:
        raise HTTPException(404, "Not found")
    await delete_one("transcriptions", {"_id": item_id, "user_email": user["email"]})
    return {"ok": True}


@app.get("/api/history/{item_id}")
async def get_history(item_id: str, user: dict = Depends(get_current_user)):
    item = await find_one("transcriptions", {"_id": item_id, "user_email": user["email"]})
    if not item:
        raise HTTPException(404, "Not found")
    return {"id": item["_id"], "title": item.get("title", item["url"]), "url": item["url"], "platform": item["platform"], "text": item["text"], "segments": item["segments"], "created_at": item["created_at"]}


@app.get("/api/health")
def health():
    return {"status": "ok"}


@app.post("/api/transcribe-file")
async def transcribe_file(file: UploadFile = File(...), user: dict = Depends(get_current_user)):
    ext = Path(file.filename or "").suffix.lower()
    if ext not in AUDIO_EXTS:
        raise HTTPException(400, f"Unsupported file type. Supported: {', '.join(sorted(AUDIO_EXTS))}")
    tmpdir = tempfile.mkdtemp(prefix="upload_")
    out_path = os.path.join(tmpdir, f"audio{ext}")
    size = 0
    try:
        with open(out_path, "wb") as output:
            while chunk := await file.read(1024 * 1024):
                size += len(chunk)
                if size > MAX_FILE_SIZE:
                    raise HTTPException(413, f"File too large — maximum {MAX_FILE_SIZE // (1024 * 1024)} MB")
                output.write(chunk)
        result = await run_transcription(
            transcribe_audio, out_path,
            on_finished=lambda: shutil.rmtree(tmpdir, ignore_errors=True),
        )
        title = result.get("segments", [{}])[0].get("text", file.filename or "untitled")[:80]
        file_label = Path(file.filename or "upload").name[:255]
        await insert_one("transcriptions", {
            "user_email": user["email"], "title": title, "url": f"file:{file_label}",
            "platform": "local", "text": result["text"], "segments": result["segments"],
        })
        result["platform"] = "local"
        result["url"] = f"file:{file_label}"
        return result
    except asyncio.TimeoutError:
        raise HTTPException(408, "Transcription timed out. The worker may finish in the background; please wait before retrying.")
    except HTTPException:
        raise
    except Exception:
        logging.exception("Unexpected error while transcribing uploaded file")
        raise HTTPException(500, "File transcription failed. Check the server logs for details.")
    finally:
        await file.close()
        # run_transcription owns cleanup once the worker exits, including after timeout.


FRONTEND_DIR = Path(os.getenv("FRONTEND_DIR", str(Path(__file__).resolve().parent.parent / "video-transcriber-frontend" / "dist")))
if FRONTEND_DIR.exists():
    app.mount("/", StaticFiles(directory=str(FRONTEND_DIR), html=True), name="frontend")
