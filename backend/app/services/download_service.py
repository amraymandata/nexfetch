"""Download service bridging URL analysis, capability validation, and DownloadManager."""

from pathlib import Path

from app.core.exceptions import FormatNotAvailableError, MediaProcessingUnavailableError
from app.downloaders.base import ImageDownloadItem
from app.downloaders.manager import DownloadManager
from app.models.analysis import AnalysisResult, AudioFormatOption, VideoFormatOption
from app.models.download import DownloadListResponse, DownloadRequest, DownloadTaskResponse
from app.models.enums import (
    DownloadMode,
    DownloadStatus,
    MediaType,
    Platform,
    VideoContainer,
)
from app.processors.base import BaseMediaProcessor, ProcessorCapabilities
from app.processors.capabilities import build_audio_conversion_options
from app.services.url_analyzer import URLAnalyzerService


def _select_phase1_format_id(
    analysis: AnalysisResult, requested_format_id: str | None
) -> str:
    """Validate an explicit format_id or choose the best directly downloadable format."""
    all_video_ids = {fmt.format_id: fmt for fmt in analysis.video_formats}
    all_audio_ids = {fmt.format_id: fmt for fmt in analysis.audio_formats}

    if requested_format_id is not None:
        if requested_format_id in all_video_ids or requested_format_id in all_audio_ids:
            return requested_format_id
        raise FormatNotAvailableError(
            f"Format '{requested_format_id}' is not available for this media source.",
            details={"requested_format_id": requested_format_id},
        )

    progressive = [fmt for fmt in analysis.video_formats if fmt.has_audio]
    if progressive:
        return progressive[0].format_id

    if analysis.audio_formats:
        return analysis.audio_formats[0].format_id

    raise FormatNotAvailableError(
        "No downloadable video or audio format is available for this link."
    )


def _pick_compatible_video(
    candidates: list[VideoFormatOption], container: VideoContainer
) -> VideoFormatOption:
    """Prefer a video stream whose codec matches the target container for lossless remux."""
    if container == VideoContainer.MP4:
        preferred = [
            f for f in candidates if f.ext == "mp4" or (f.vcodec or "").lower().startswith("avc")
        ]
        if preferred:
            return preferred[0]
    elif container == VideoContainer.WEBM:
        preferred = [
            f
            for f in candidates
            if f.ext == "webm"
            or (f.vcodec or "").lower().startswith(("vp9", "vp09", "vp8", "av01"))
        ]
        if preferred:
            return preferred[0]
    return candidates[0]


def _pick_compatible_audio(
    audio_formats: list[AudioFormatOption], container: VideoContainer
) -> AudioFormatOption:
    """Prefer an audio stream whose codec matches the target container for lossless remux."""
    if container == VideoContainer.MP4:
        preferred = [
            a
            for a in audio_formats
            if a.ext == "m4a" or (a.acodec or "").lower().startswith("mp4a")
        ]
        if preferred:
            return preferred[0]
    elif container == VideoContainer.WEBM:
        preferred = [
            a
            for a in audio_formats
            if a.ext == "webm" or (a.acodec or "").lower().startswith(("opus", "vorbis"))
        ]
        if preferred:
            return preferred[0]
    return audio_formats[0]


class DownloadService:
    """High-level service for creating, inspecting, and controlling downloads."""

    def __init__(
        self,
        analyzer: URLAnalyzerService,
        manager: DownloadManager,
        media_processor: BaseMediaProcessor | None = None,
    ) -> None:
        self._analyzer = analyzer
        self._manager = manager
        self._media_processor = media_processor

    def _processor_caps(self) -> ProcessorCapabilities:
        if self._media_processor is None:
            return ProcessorCapabilities()
        return self._media_processor.get_capabilities()

    async def start_download(self, request: DownloadRequest) -> DownloadTaskResponse:
        """Analyze target URL, validate chosen quality/format options, and enqueue download."""
        analysis = await self._analyzer.analyze(request.url)

        is_image_source = analysis.metadata.media_type == MediaType.IMAGE
        is_collection_source = analysis.metadata.media_type == MediaType.COLLECTION
        wants_image_mode = request.mode in (DownloadMode.IMAGE, DownloadMode.GALLERY)
        if (
            is_image_source
            or is_collection_source
            or wants_image_mode
            or request.image_format
            or request.image_ids
        ):
            return self._enqueue_collection_or_image_download(analysis, request)

        wants_audio_mode = (
            request.mode == DownloadMode.AUDIO
            or request.audio_output_format is not None
            or request.audio_bitrate_kbps is not None
        )
        if wants_audio_mode:
            return self._enqueue_audio_download(analysis, request)

        return self._enqueue_video_download(analysis, request)

    def _enqueue_collection_or_image_download(
        self, analysis: AnalysisResult, request: DownloadRequest
    ) -> DownloadTaskResponse:
        if request.resolution_height or request.video_container or request.audio_output_format:
            raise FormatNotAvailableError(
                "Video or audio transcoding options cannot be applied to image or "
                "collection downloads."
            )

        # Build unified ordered collection list from gallery_items (if present) or image_formats
        if analysis.gallery_items:
            available_items = [
                ImageDownloadItem(
                    format_id=item.item_id,
                    url=item.url or "",
                    ext=item.ext,
                    title=item.title,
                    media_type=item.media_type,
                )
                for item in sorted(analysis.gallery_items, key=lambda x: x.index)
            ]
        else:
            available_items = [
                ImageDownloadItem(
                    format_id=img.format_id,
                    url=img.url or "",
                    ext=img.ext,
                    title=img.title,
                    media_type=MediaType.IMAGE,
                )
                for img in sorted(analysis.image_formats, key=lambda x: x.index)
            ]

        if not available_items:
            raise FormatNotAvailableError("No downloadable images or collection items were found.")

        by_id = {item.format_id: item for item in available_items}
        if request.image_ids:
            selected = []
            for img_id in request.image_ids:
                if img_id not in by_id:
                    raise FormatNotAvailableError(
                        f"Collection item '{img_id}' is not available.",
                        details={"requested_image_id": img_id},
                    )
                selected.append(by_id[img_id])
        elif request.format_id:
            if request.format_id not in by_id:
                raise FormatNotAvailableError(
                    f"Collection item '{request.format_id}' is not available.",
                    details={"requested_format_id": request.format_id},
                )
            selected = [by_id[request.format_id]]
        elif (
            analysis.metadata.media_type == MediaType.COLLECTION
            or request.mode == DownloadMode.GALLERY
        ):
            selected = available_items
        else:
            selected = [available_items[0]]

        for item in selected:
            if not item.url:
                raise FormatNotAvailableError(
                    f"Item '{item.format_id}' does not expose a downloadable source URL."
                )

        mode = DownloadMode.GALLERY if len(selected) > 1 else DownloadMode.IMAGE
        return self._manager.enqueue(
            url=analysis.metadata.webpage_url,
            platform=analysis.metadata.platform,
            format_id=selected[0].format_id,
            title=analysis.metadata.title,
            preferred_stem=request.filename,
            mode=mode,
            target_image_format=request.image_format,
            image_items=tuple(selected),
        )

    def _enqueue_audio_download(
        self, analysis: AnalysisResult, request: DownloadRequest
    ) -> DownloadTaskResponse:
        if request.resolution_height is not None or request.video_container is not None:
            raise FormatNotAvailableError(
                "Video resolution or container options cannot be combined with audio mode."
            )

        audio_by_id = {fmt.format_id: fmt for fmt in analysis.audio_formats}
        prog_by_id = {fmt.format_id: fmt for fmt in analysis.video_formats if fmt.has_audio}

        if request.format_id is not None:
            if request.format_id not in audio_by_id and request.format_id not in prog_by_id:
                raise FormatNotAvailableError(
                    f"Audio stream '{request.format_id}' is not available on this source."
                )
            source_format_id = request.format_id
        elif analysis.audio_formats:
            source_format_id = analysis.audio_formats[0].format_id
        elif prog_by_id:
            source_format_id = next(iter(prog_by_id))
        else:
            raise FormatNotAvailableError("No audio stream is available on this media source.")

        if request.audio_output_format is None:
            if request.audio_bitrate_kbps is not None:
                raise FormatNotAvailableError(
                    "Please choose an audio format when selecting a quality level."
                )
            source_video = prog_by_id.get(source_format_id)
            return self._manager.enqueue(
                url=analysis.metadata.webpage_url,
                platform=analysis.metadata.platform,
                format_id=source_format_id,
                title=analysis.metadata.title,
                preferred_stem=request.filename,
                mode=DownloadMode.AUDIO,
                duration_seconds=analysis.metadata.duration_seconds,
                direct_stream_url=source_video.direct_url if source_video else None,
            )

        caps = self._processor_caps()
        if not caps.ffmpeg_available:
            raise MediaProcessingUnavailableError(
                "Audio conversion is currently unavailable on this device."
            )

        conversion_options = analysis.audio_conversion_options or build_audio_conversion_options(
            analysis.audio_formats,
            caps,
            has_audio_source=True,
        )
        option_map = {opt.format: opt for opt in conversion_options}
        chosen_option = option_map.get(request.audio_output_format)
        if chosen_option is None:
            raise FormatNotAvailableError(
                f"Audio output format '{request.audio_output_format.value}' cannot be "
                "produced for this source."
            )

        target_bitrate = request.audio_bitrate_kbps
        if chosen_option.lossless:
            if target_bitrate is not None:
                raise FormatNotAvailableError(
                    f"Format '{request.audio_output_format.value}' is lossless and does not "
                    "support a kbps bitrate."
                )
        else:
            if target_bitrate is not None:
                if target_bitrate not in chosen_option.available_bitrates_kbps:
                    raise FormatNotAvailableError(
                        f"Requested bitrate '{target_bitrate} kbps' is not producible for this "
                        f"source (available: {chosen_option.available_bitrates_kbps})."
                    )
            else:
                target_bitrate = chosen_option.recommended_bitrate_kbps

        source_video = prog_by_id.get(source_format_id)
        return self._manager.enqueue(
            url=analysis.metadata.webpage_url,
            platform=analysis.metadata.platform,
            format_id=source_format_id,
            title=analysis.metadata.title,
            preferred_stem=request.filename,
            mode=DownloadMode.AUDIO,
            target_audio_format=request.audio_output_format,
            target_audio_bitrate_kbps=target_bitrate,
            duration_seconds=analysis.metadata.duration_seconds,
            direct_stream_url=source_video.direct_url if source_video else None,
        )

    def _enqueue_video_download(
        self, analysis: AnalysisResult, request: DownloadRequest
    ) -> DownloadTaskResponse:
        video_by_id = {fmt.format_id: fmt for fmt in analysis.video_formats}
        audio_by_id = {fmt.format_id: fmt for fmt in analysis.audio_formats}
        caps = self._processor_caps()

        # Explicit separate video + audio merge request
        if request.audio_format_id is not None:
            if not request.format_id or request.format_id not in video_by_id:
                raise FormatNotAvailableError(
                    "Specify a valid video 'format_id' when providing 'audio_format_id'."
                )
            if request.audio_format_id not in audio_by_id:
                raise FormatNotAvailableError(
                    f"Audio stream '{request.audio_format_id}' is not available."
                )
            if not caps.ffmpeg_available:
                raise MediaProcessingUnavailableError(
                    "High-resolution video merging is currently unavailable on this device."
                )
            target_container = request.video_container or VideoContainer.MP4
            if target_container not in caps.supported_video_containers:
                raise FormatNotAvailableError(
                    f"Container '{target_container.value}' is not supported."
                )

            v_fmt = video_by_id[request.format_id]
            a_fmt = audio_by_id[request.audio_format_id]
            return self._manager.enqueue(
                url=analysis.metadata.webpage_url,
                platform=analysis.metadata.platform,
                format_id=v_fmt.format_id,
                title=analysis.metadata.title,
                preferred_stem=request.filename,
                mode=DownloadMode.VIDEO,
                audio_format_id=a_fmt.format_id,
                target_video_container=target_container,
                duration_seconds=analysis.metadata.duration_seconds,
                video_codec=v_fmt.vcodec,
                audio_codec=a_fmt.acodec,
            )

        # Quality / container / no-audio selection request
        if (
            request.resolution_height is not None
            or request.video_container is not None
            or not request.include_audio
        ):
            candidates = list(analysis.video_formats)
            if request.format_id is not None:
                if request.format_id not in video_by_id:
                    raise FormatNotAvailableError(
                        f"Video format '{request.format_id}' is not available."
                    )
                selected_fmt = video_by_id[request.format_id]
                if (
                    request.resolution_height is not None
                    and selected_fmt.height != request.resolution_height
                ):
                    raise FormatNotAvailableError(
                        f"Format '{request.format_id}' does not match requested resolution "
                        f"{request.resolution_height}p."
                    )
                candidates = [selected_fmt]
            elif request.resolution_height is not None:
                candidates = [f for f in candidates if f.height == request.resolution_height]

            if not candidates:
                raise FormatNotAvailableError(
                    "No video streams match the requested resolution."
                )

            if not request.include_audio:
                video_only = [f for f in candidates if not f.has_audio]
                if not video_only:
                    raise FormatNotAvailableError(
                        "No video-only stream without audio is available at the requested quality."
                    )
                if request.video_container is not None:
                    matching_container = [
                        f for f in video_only if f.ext == request.video_container.value
                    ]
                    if not matching_container:
                        raise FormatNotAvailableError(
                            f"No video-only '{request.video_container.value}' stream is available "
                            "at the requested resolution."
                        )
                    chosen = matching_container[0]
                else:
                    chosen = video_only[0]

                return self._manager.enqueue(
                    url=analysis.metadata.webpage_url,
                    platform=analysis.metadata.platform,
                    format_id=chosen.format_id,
                    title=analysis.metadata.title,
                    preferred_stem=request.filename,
                    mode=DownloadMode.VIDEO,
                    duration_seconds=analysis.metadata.duration_seconds,
                    direct_stream_url=chosen.direct_url,
                )

            # include_audio is True: check progressive first
            progressive = [f for f in candidates if f.has_audio]
            if request.video_container is not None:
                progressive = [
                    f for f in progressive if f.ext == request.video_container.value
                ]
            if progressive:
                chosen = progressive[0]
                return self._manager.enqueue(
                    url=analysis.metadata.webpage_url,
                    platform=analysis.metadata.platform,
                    format_id=chosen.format_id,
                    title=analysis.metadata.title,
                    preferred_stem=request.filename,
                    mode=DownloadMode.VIDEO,
                    duration_seconds=analysis.metadata.duration_seconds,
                    direct_stream_url=chosen.direct_url,
                )

            # Merge adaptive video + audio
            if not analysis.audio_formats:
                raise FormatNotAvailableError(
                    "No audio stream available to combine with the selected video resolution."
                )
            if not caps.ffmpeg_available:
                raise MediaProcessingUnavailableError(
                    "High-resolution video merging is currently unavailable on this device."
                )

            target_container = request.video_container or VideoContainer.MP4
            if target_container not in caps.supported_video_containers:
                raise FormatNotAvailableError(
                    f"Video container '{target_container.value}' is not supported."
                )

            chosen_video = _pick_compatible_video(candidates, target_container)
            chosen_audio = _pick_compatible_audio(analysis.audio_formats, target_container)
            return self._manager.enqueue(
                url=analysis.metadata.webpage_url,
                platform=analysis.metadata.platform,
                format_id=chosen_video.format_id,
                title=analysis.metadata.title,
                preferred_stem=request.filename,
                mode=DownloadMode.VIDEO,
                audio_format_id=chosen_audio.format_id,
                target_video_container=target_container,
                duration_seconds=analysis.metadata.duration_seconds,
                video_codec=chosen_video.vcodec,
                audio_codec=chosen_audio.acodec,
            )

        # Phase 1 backward-compatible selection path
        if request.format_id is None and analysis.video_formats and not any(
            f.has_audio for f in analysis.video_formats
        ) and analysis.audio_formats and caps.ffmpeg_available:
            chosen_video = _pick_compatible_video(analysis.video_formats, VideoContainer.MP4)
            chosen_audio = _pick_compatible_audio(analysis.audio_formats, VideoContainer.MP4)
            return self._manager.enqueue(
                url=analysis.metadata.webpage_url,
                platform=analysis.metadata.platform,
                format_id=chosen_video.format_id,
                title=analysis.metadata.title,
                preferred_stem=request.filename,
                mode=DownloadMode.VIDEO,
                audio_format_id=chosen_audio.format_id,
                target_video_container=VideoContainer.MP4,
                duration_seconds=analysis.metadata.duration_seconds,
                video_codec=chosen_video.vcodec,
                audio_codec=chosen_audio.acodec,
            )

        selected_format_id = _select_phase1_format_id(analysis, request.format_id)
        chosen_video = video_by_id.get(selected_format_id)
        return self._manager.enqueue(
            url=analysis.metadata.webpage_url,
            platform=analysis.metadata.platform,
            format_id=selected_format_id,
            title=analysis.metadata.title,
            preferred_stem=request.filename,
            mode=DownloadMode.VIDEO,
            duration_seconds=analysis.metadata.duration_seconds,
            direct_stream_url=chosen_video.direct_url if chosen_video else None,
        )

    def list_downloads(
        self,
        status: DownloadStatus | None = None,
        platform: Platform | None = None,
        q: str | None = None,
        limit: int | None = None,
        offset: int = 0,
    ) -> DownloadListResponse:
        items, total = self._manager.query_tasks(
            status=status,
            platform=platform,
            q=q,
            limit=limit,
            offset=offset,
        )
        return DownloadListResponse(items=items, total=total)

    def get_download(self, download_id: str) -> DownloadTaskResponse:
        return self._manager.get(download_id)

    def cancel_download(self, download_id: str) -> DownloadTaskResponse:
        return self._manager.cancel(download_id)

    def retry_download(self, download_id: str) -> DownloadTaskResponse:
        return self._manager.retry(download_id)

    def rename_download(self, download_id: str, new_filename: str) -> DownloadTaskResponse:
        return self._manager.rename(download_id, new_filename)

    def delete_download(self, download_id: str) -> None:
        self._manager.remove(download_id)

    def get_download_file(
        self, download_id: str, *, item_index: int | None = None
    ) -> tuple[Path, str]:
        return self._manager.get_completed_file(download_id, item_index=item_index)

    def clear_history(self, status: DownloadStatus | None = None) -> int:
        return self._manager.clear_history(status=status)
