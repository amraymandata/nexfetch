# Phase 2: Media Processing, Quality Selection, Audio Conversion & Image Downloading

## Scope Delivered
- **Dedicated Media Processor Abstraction (`app/processors/`):**
  - `BaseMediaProcessor`, `FFmpegMediaProcessor` (`asyncio.create_subprocess_exec` for `ffmpeg` and `ffprobe`), and `ImageProcessor` (`Pillow` via `asyncio.to_thread`).
  - Dynamic startup detection of `ffmpeg`, `ffprobe`, and compiled audio encoders (`libmp3lame`, `aac`, `libopus`, `flac`, `pcm_s16le`).
  - Honest degradation when FFmpeg is absent on the host (never falsely advertising adaptive merging or audio transcoding).
- **Adaptive Video Merging & Quality Selection:**
  - Resolution + container (`MP4`, `WebM`, `MKV`) selection, explicit separate `format_id` + `audio_format_id` pairing, progressive fast-path, and `include_audio=false` video-only support.
  - Lossless `-c copy` remuxing when stream codecs match container requirements, with selective re-encoding fallback when needed.
- **Audio Extraction & Bitrate Rules:**
  - Support for `MP3`, `M4A`, `WAV`, `FLAC`, and `OPUS`.
  - Lossy bitrates (`128`, `192`, `256`, `320 kbps`) filtered against actual source bitrate ceilings; lossless `WAV`/`FLAC` reject lossy kbps parameters; explicit user notice explaining re-encoding cannot improve original source quality.
- **Image & Gallery Downloading:**
  - `DirectImageExtractor` (`Platform.DIRECT`) supporting direct `.jpg`/`.png`/`.webp` links and non-social public galleries (`gallery-dl`), while preserving `501 PLATFORM_NOT_IMPLEMENTED` for Facebook, Instagram, TikTok, Snapchat, and X until Phase 3.
  - `ImageDownloader` with SSRF-safe redirect validation (`app/core/http_safety.py`), `JPG`/`PNG`/`WEBP` conversion, collision-free naming, and cancellation cleanup.

## Dependencies Added
- Runtime: `gallery-dl>=1.28.0`, `httpx>=0.28.0` (moved from dev to runtime), `pillow>=11.0.0`
- System (optional at runtime, required for video merging & audio transcoding): `ffmpeg` and `ffprobe` on `PATH` or configured via `SOCIAL_DX_FFMPEG_PATH` / `SOCIAL_DX_FFPROBE_PATH`.

## Known Limitations
- **FFmpeg Host Binary:** On systems without `ffmpeg`/`ffprobe` installed, `/api/v1/capabilities` reports `ffmpeg_available: false`; direct progressive video, raw single-stream downloads, and image conversions (`Pillow`) continue working, while stream merging and audio transcoding return `503 MEDIA_PROCESSING_UNAVAILABLE`.
- **Social Platforms:** Instagram, Facebook, TikTok, Snapchat, and X remain intentionally unimplemented (`501 PLATFORM_NOT_IMPLEMENTED`) until Phase 3.
- **Persistence:** Download tasks remain in memory (`DownloadManager`) until SQLite + SQLAlchemy persistence in Phase 5.

## Next Phase (Phase 3)
- Platform-specific extractors for Facebook, Instagram (including carousels), TikTok, Snapchat, and X (Twitter) with safe handling of authentication and platform restrictions.
