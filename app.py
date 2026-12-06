import os
import re
import uuid
import time
import shutil
import threading
import subprocess
from pathlib import Path
from typing import Optional
from urllib.parse import urlparse

from fastapi import FastAPI, Header, HTTPException, BackgroundTasks
from fastapi.responses import FileResponse
from pydantic import BaseModel, HttpUrl
import yt_dlp

app = FastAPI(title="YouTube to WAV Worker", version="1.0.0")

PORT = int(os.getenv("PORT", "10000"))
WORKER_API_KEY = os.getenv("WORKER_API_KEY", "")
MAX_VIDEO_MINUTES = int(os.getenv("MAX_VIDEO_MINUTES", "30"))
FILE_TTL_MINUTES = int(os.getenv("FILE_TTL_MINUTES", "30"))
OUTPUT_DIR = Path("/tmp/ytwav")
OUTPUT_DIR.mkdir(parents=True, exist_ok=True)

jobs = {}
jobs_lock = threading.Lock()
YOUTUBE_HOSTS = {"youtube.com", "www.youtube.com", "m.youtube.com", "music.youtube.com", "youtu.be", "www.youtu.be"}

class ConvertRequest(BaseModel):
    sourceUrl: HttpUrl

def check_key(x_worker_key: Optional[str]):
    if not WORKER_API_KEY:
        raise HTTPException(status_code=503, detail="Worker API key is not configured.")
    if not x_worker_key or x_worker_key != WORKER_API_KEY:
        raise HTTPException(status_code=401, detail="Unauthorized.")

def validate_youtube_url(raw: str) -> str:
    parsed = urlparse(raw)
    host = (parsed.hostname or "").lower()
    if parsed.scheme != "https" or host not in YOUTUBE_HOSTS:
        raise HTTPException(status_code=400, detail="Enter a standard HTTPS YouTube video URL.")
    if host.endswith("youtu.be"):
        if not parsed.path.strip("/"):
            raise HTTPException(status_code=400, detail="Enter a YouTube video URL, not the homepage.")
    elif parsed.path != "/watch" or not parsed.query or not re.search(r"(?:^|&)v=[A-Za-z0-9_-]{6,}(?:&|$)", parsed.query):
        raise HTTPException(status_code=400, detail="Enter one YouTube watch URL, not a channel or playlist.")
    return raw

def cleanup_old_files():
    cutoff = time.time() - FILE_TTL_MINUTES * 60
    for p in OUTPUT_DIR.glob("*"):
        try:
            if p.is_file() and p.stat().st_mtime < cutoff:
                p.unlink(missing_ok=True)
        except OSError:
            pass

def run_conversion(job_id: str, video_url: str):
    cleanup_old_files()
    job_dir = OUTPUT_DIR / job_id
    job_dir.mkdir(parents=True, exist_ok=True)
    output_template = str(job_dir / "audio.%(ext)s")
    try:
        opts = {
            "format": "bestaudio/best",
            "outtmpl": output_template,
            "noplaylist": True,
            "quiet": True,
            "no_warnings": True,
            "ignoreerrors": False,
            "socket_timeout": 20,
            "retries": 1,
            "fragment_retries": 1,
            "match_filter": yt_dlp.utils.match_filter_func(
                f"duration <= {MAX_VIDEO_MINUTES * 60}"
            ),
            "postprocessors": [{
                "key": "FFmpegExtractAudio",
                "preferredcodec": "wav",
            }],
        }
        with yt_dlp.YoutubeDL(opts) as ydl:
            ydl.download([video_url])

        wav_path = job_dir / "audio.wav"
        if not wav_path.exists() or wav_path.stat().st_size == 0:
            raise RuntimeError("WAV output was not created.")
        with jobs_lock:
            jobs[job_id] = {"status": "completed", "file": str(wav_path), "created": time.time()}
    except Exception as exc:
        shutil.rmtree(job_dir, ignore_errors=True)
        # Do not expose raw extractor internals to the public API.
        with jobs_lock:
            jobs[job_id] = {
                "status": "failed",
                "error": "Conversion failed. The video may be unavailable, restricted, too long, or not eligible for download.",
                "created": time.time()
            }
        print(f"Conversion {job_id} failed: {type(exc).__name__}: {exc}")

@app.get("/")
def root():
    return {"ok": True, "service": "youtube-to-wav-worker", "health": "/health"}

@app.get("/health")
def health():
    ffmpeg = shutil.which("ffmpeg")
    return {"ok": True, "service": "youtube-to-wav-worker", "ffmpeg_available": bool(ffmpeg)}

@app.post("/api/convert", status_code=202)
def convert(payload: ConvertRequest, background: BackgroundTasks, x_worker_key: Optional[str] = Header(default=None)):
    check_key(x_worker_key)
    video_url = validate_youtube_url(str(payload.sourceUrl))
    job_id = uuid.uuid4().hex
    with jobs_lock:
        jobs[job_id] = {"status": "processing", "created": time.time()}
    background.add_task(run_conversion, job_id, video_url)
    return {"ok": True, "jobId": job_id, "status": "processing"}

@app.get("/api/status/{job_id}")
def status(job_id: str, x_worker_key: Optional[str] = Header(default=None)):
    check_key(x_worker_key)
    with jobs_lock:
        job = jobs.get(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Job not found or expired.")
    if job["status"] == "failed":
        raise HTTPException(status_code=422, detail=job["error"])
    if job["status"] == "processing":
        return {"status": "processing"}
    return {"status": "completed", "downloadUrl": f"/api/download/{job_id}"}

@app.get("/api/download/{job_id}")
def download(job_id: str, x_worker_key: Optional[str] = Header(default=None)):
    check_key(x_worker_key)
    with jobs_lock:
        job = jobs.get(job_id)
    if not job or job.get("status") != "completed":
        raise HTTPException(status_code=404, detail="WAV file not found or expired.")
    file_path = Path(job["file"])
    if not file_path.exists():
        raise HTTPException(status_code=404, detail="WAV file expired. Convert again.")
    return FileResponse(str(file_path), media_type="audio/wav", filename="converted-audio.wav")
