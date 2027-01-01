# Social DX REST API v1 (Phase 3)

Base prefix: `/api/v1`

All domain errors return a uniform JSON envelope:

```json
{
  "error": {
    "code": "ERROR_CODE",
    "message": "Human-readable explanation",
    "details": {}
  }
}
```

## Endpoints

### `GET /api/v1/health`
Returns service readiness status (`"ok"` or `"degraded"`), name, version, environment, `history_persistence` (`"sqlite"`), `database_ok`, `download_dir_writable`, and runtime `capabilities` (`ffmpeg_available`, `ffprobe_available`, `ffmpeg_version`, `supported_video_containers`, `supported_audio_formats`, `supported_image_formats`). All API responses include security headers (`X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`, `Referrer-Policy: no-referrer`, `Cache-Control: no-store`).

### `GET /api/v1/capabilities`
Returns runtime FFmpeg, FFprobe, container, audio, and image processing capabilities directly.

### `GET /api/v1/platforms`
Returns `supported_platforms` and per-platform capability entries:
- `platform`: `youtube | facebook | instagram | tiktok | snapchat | x | direct`
- `display_name`: human-readable platform title
- `supported`: boolean
- `implemented`: boolean
- `status`: `"active" | "partial" | "planned"` (Snapchat is reported truthfully as `"partial"`)
- `media_types`: supported `MediaType` values (`video`, `audio`, `image`, `collection`)
- `limitations`: list of documented platform limitations
- `notes`: extraction notes

### `POST /api/v1/analyze`
Validates a URL, resolves the matching extractor (`YouTube`, `Facebook`, `Instagram`, `TikTok`, `Snapchat`, `X`, or `DirectImage`), and returns normalized metadata, streams/resolutions, ordered `gallery_items`, and truthful conversion options.

**Request:**
```json
{
  "url": "https://www.instagram.com/p/C9carousel/"
}
```

**Normalized `MediaMetadata` Fields:**
- `media_id`, `title`, `description`, `thumbnail`, `duration_seconds`, `author`, `author_username`, `upload_date`, `platform`, `media_type`, `webpage_url`, `is_live`, `is_animated_gif`, `filesize_estimate`

**Collection & Stream Fields on `AnalysisResult`:**
- `available_resolutions`, `available_containers`, `video_download_modes`, `supported_video_containers`
- `video_formats`, `audio_formats`, `audio_conversion_options`, `audio_quality_notice`
- `image_formats`: ordered image options (`jpg`, `png`, `webp` targets)
- `gallery_items`: ordered collection/carousel items (`item_id`, `index`, `media_type`, `ext`, `title`, `url`, `thumbnail`, `width`, `height`, `duration_seconds`, `filesize`)

**Error Responses:**
- `400 SECURITY_VIOLATION` — local/private/SSRF host, DNS-rebinding target, unsafe redirect target, or embedded URL credentials.
- `400 FORMAT_NOT_AVAILABLE` — invalid `format_id`, resolution, container, or non-producible bitrate.
- `403 RESTRICTED_CONTENT` / `DRM_PROTECTED` — private, login-required, Stories/protected accounts, geo-blocked, or DRM-protected content.
- `404 MEDIA_NOT_FOUND` — deleted, removed, or unavailable content.
- `422 INVALID_URL` / `UNSUPPORTED_PLATFORM` — malformed URL or unsupported website.
- `429 RATE_LIMITED` — upstream platform rate limit (retryable).
- `501 PLATFORM_NOT_IMPLEMENTED` — recognized platform without an active extractor.
- `502 EXTRACTION_ERROR` / `504 EXTRACTION_TIMEOUT` — upstream extraction error or timeout.
- `503 NETWORK_ERROR` / `MEDIA_PROCESSING_UNAVAILABLE` — upstream DNS/network failure or missing FFmpeg/FFprobe binary.

### `POST /api/v1/downloads` (`202 Accepted`)
Analyzes the target URL, validates requested options against real source formats and runtime capabilities, and queues an async download task.

Supports Phase 1 `{url, format_id, filename}` as well as Phase 2/3 options: `mode`, `resolution_height`, `video_container`, `include_audio`, `audio_format_id`, `audio_output_format`, `audio_bitrate_kbps`, `image_format`, and `image_ids`.

### `GET /api/v1/downloads`
Lists tracked downloads ordered newest first. Supports optional `?status=queued|downloading|completed|failed|cancelled`, `?platform=...`, `?q=...` (search across title, URL, filename, format), `?limit=`, and `?offset=`.

### `GET /api/v1/downloads/{download_id}`
Returns live task progress, status, `mode`, `output_format`, `filename`, `relative_path`, `file_count`, `failed_count`, `warnings`, and per-item `items` (`index`, `filename`, `relative_path`, `file_size`, `format`, `media_type`, `status`, `error`).

### `POST /api/v1/downloads/{download_id}/cancel`
Requests cooperative cancellation of a queued or downloading task.

### `POST /api/v1/downloads/{download_id}/retry`
Re-queues a `failed` or `cancelled` download task (including historical tasks persisted across backend restarts).

### `POST /api/v1/downloads/{download_id}/rename`
Safely renames a completed single-file download inside `resolved_download_dir` (`{"filename": "new_stem"}`), preserving its extension cleanly without overwrites or path traversal.

### `POST /api/v1/downloads/clear-history`
Deletes finished (`completed`, `failed`, or `cancelled`) history records matching an optional `{"status": ...}` filter while preserving active/queued tasks; returns `{"deleted_count": int}`.

### `GET /api/v1/downloads/{download_id}/file`
Safely streams a completed output file as an HTTP attachment (`Content-Disposition: attachment`) scoped strictly by tracked `download_id` inside `resolved_download_dir`. Accepts optional `?item_index=<n>` for completed multi-item collections; rejects incomplete/failed tasks (`409 DOWNLOAD_INVALID_STATE`) and never accepts raw filesystem paths.

### `DELETE /api/v1/downloads/{download_id}` (`204 No Content`)
Removes a finished (`completed`, `failed`, or `cancelled`) download record from history and SQLite.

### `GET /api/v1/settings` & `PUT /api/v1/settings`
Reads and persists user preferences (`theme_mode`, `locale`, `default_video_container`, `default_video_quality`, `default_audio_format`, `default_audio_bitrate_kbps`, `default_image_format`, `max_concurrent_downloads`, `organize_by_platform`, `organize_by_media_type`, `instagram_auth_mode`, `instagram_cookies_file`, `instagram_browser`, and masked `instagram_has_session_id`) in SQLite. `PUT` accepts optional `instagram_session_id` (write-only, never echoed in responses) and `clear_instagram_session_id: bool`; updating settings flushes the short-lived URL analysis cache.

## Flutter Frontend Integration Notes

- **Envelope mapping:** `ApiException.fromDioException` parses `{ "error": { "code", "message" } }` payloads and maps connection/timeout/cancellation transport errors into structured UI messages without exposing tracebacks.
- **Configurable host defaults:** Desktop and Web default to `http://127.0.0.1:8000`; Android emulators default to `http://10.0.2.2:8000`. Users can update and test the active base URL at runtime from Settings (`SharedPreferences`).
- **CORS requirement (Web):** The backend allows `^https?://(localhost|127\.0\.0\.1)(:\d+)?$` across `GET`, `POST`, `PUT`, `DELETE`, and `OPTIONS`, and exposes `Content-Disposition` for Web browser file downloads. Serving Flutter Web from another origin requires updating `SOCIAL_DX_CORS_ORIGIN_REGEX` in backend settings.
- **Persistent SQLite history & settings sync (Phase 5):** Backend `DownloadManager` and `SettingsService` persist tasks and user preferences in SQLite (`data/social_dx.db` by default, isolated into `tmp_path` during tests), and `/api/v1/health` reports `history_persistence: "sqlite"`.
