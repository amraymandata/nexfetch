"""Truthful audio conversion and bitrate availability derivation."""

from app.models.analysis import AudioConversionOption, AudioFormatOption
from app.models.enums import AudioOutputFormat
from app.processors.base import ProcessorCapabilities

STANDARD_AUDIO_BITRATES: tuple[int, ...] = (128, 192, 256, 320)

AUDIO_QUALITY_NOTICE = (
    "Converting audio to a higher bitrate or lossless format (WAV/FLAC) "
    "does not improve original source audio quality."
)


def build_audio_conversion_options(
    audio_formats: list[AudioFormatOption],
    processor_caps: ProcessorCapabilities,
    *,
    has_audio_source: bool,
) -> list[AudioConversionOption]:
    """Derive actually producible audio output formats and bitrates from source metadata."""
    if not processor_caps.ffmpeg_available or not has_audio_source:
        return []

    known_bitrates = [fmt.abr for fmt in audio_formats if fmt.abr is not None and fmt.abr > 0]
    max_source_abr = max(known_bitrates) if known_bitrates else None

    options: list[AudioConversionOption] = []
    for target_format in processor_caps.supported_audio_formats:
        if target_format in (AudioOutputFormat.WAV, AudioOutputFormat.FLAC):
            options.append(
                AudioConversionOption(
                    format=target_format,
                    lossless=True,
                    available_bitrates_kbps=[],
                    max_source_bitrate_kbps=max_source_abr,
                    recommended_bitrate_kbps=None,
                    notes=(
                        "Lossless output preserves decoded source audio without "
                        "improving original quality."
                    ),
                )
            )
            continue

        if max_source_abr is not None:
            available_bitrates = [b for b in STANDARD_AUDIO_BITRATES if b <= max_source_abr]
            if not available_bitrates:
                # Source bitrate is below 128 kbps; do not advertise inflated 128-320 kbps options
                continue
        else:
            # Bitrate unknown on source metadata; avoid advertising inflated high tiers
            available_bitrates = [128, 192]

        options.append(
            AudioConversionOption(
                format=target_format,
                lossless=False,
                available_bitrates_kbps=available_bitrates,
                max_source_bitrate_kbps=max_source_abr,
                recommended_bitrate_kbps=available_bitrates[-1],
                notes=(
                    f"Capped at {int(max_source_abr)} kbps source ceiling."
                    if max_source_abr is not None
                    else "Source bitrate unknown; standard bitrates offered."
                ),
            )
        )

    return options
