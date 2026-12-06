# YouTube to WAV Render Worker

A Docker-based FastAPI worker using yt-dlp and FFmpeg. Use only for videos you own or are explicitly authorized to download and convert. Public visibility alone does not grant download permission. This worker does not use account cookies, bypass private access, DRM, or other access controls.

## Render setup
Create a **Web Service**, connect this GitHub repository, and choose **Docker** as the runtime/environment if prompted. Render detects the `Dockerfile`.

Environment variables:
- `WORKER_API_KEY`: generate a long random secret; required for API access.
- `MAX_VIDEO_MINUTES`: `30`
- `FILE_TTL_MINUTES`: `30`

After deploy, test `https://YOUR-RENDER-SERVICE/health`. It should report `ffmpeg_available: true`.

## API
All `/api/*` requests require header `X-Worker-Key: YOUR_WORKER_API_KEY`.

- `POST /api/convert` JSON: `{"sourceUrl":"https://www.youtube.com/watch?v=VIDEO_ID"}`. Returns `202` and a `jobId`.
- `GET /api/status/JOB_ID` returns processing/completed.
- `GET /api/download/JOB_ID` streams the WAV.

## Important free-tier limitations
This in-memory job queue and `/tmp` storage are for a low-volume prototype only. Free instances may sleep, restart, or lose temporary files; long conversions may be interrupted. Do not use as a production service without durable job storage, persistent object storage, concurrency limits, and an appropriate paid worker/hosting plan.
