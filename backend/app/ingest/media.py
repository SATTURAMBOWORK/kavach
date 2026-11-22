"""Screenshot and call-recording input.

Both end up as the same `NormalisedInput` that pasted text produces, so every check downstream
works unchanged. What the vision model saw, or what the transcription covered, is passed to the
agent as one more check result (`read_screenshot` / `transcribe_audio`) that the verdict can cite.

Privacy: the vision and speech models necessarily see the original image/audio. Everything Kavach
derives from them (text, description, observations) is redacted before it is logged or sent
anywhere else, and the image is re-encoded first, which strips metadata such as GPS location.
"""

from datetime import date
from io import BytesIO
from typing import Literal

from PIL import Image, ImageOps, UnidentifiedImageError
from pydantic import BaseModel, Field

from app.agent.prompts import SCREENSHOT_SYSTEM
from app.core.llm import LLMClient
from app.core.redaction import redact
from app.core.stt import Transcriber
from app.ingest.text import normalise_text
from app.models.inputs import NormalisedInput
from app.models.verdict import Language
from app.tools.base import ToolResult

READ_SCREENSHOT = "read_screenshot"
TRANSCRIBE_AUDIO = "transcribe_audio"

IMAGE_FORMATS = {"PNG", "JPEG", "WEBP"}
MAX_IMAGE_PIXELS = 40_000_000  # refuse "decompression bombs"
MAX_IMAGE_SIDE = 2048  # long screenshots stay readable; fewer tokens than full resolution

# Container signatures for the formats the speech API accepts. Checked so arbitrary files are
# never forwarded. Value: the extension to send it as (WhatsApp's .opus is Opus in Ogg).
_AUDIO_SIGNATURES: list[tuple[int, bytes, str]] = [
    (0, b"RIFF", "wav"),
    (0, b"OggS", "ogg"),
    (0, b"fLaC", "flac"),
    (0, b"ID3", "mp3"),
    (0, b"\x1a\x45\xdf\xa3", "webm"),
    (4, b"ftyp", "m4a"),
]


class MediaError(ValueError):
    """The upload can't be used. The message is safe to show to the user."""


class ScreenshotReading(BaseModel):
    visible_text: str = Field(description="All text visible in the image, verbatim")
    kind: Literal[
        "sms", "chat", "email", "payment_screen", "website", "social_media", "call_screen",
        "document", "other",
    ]  # fmt: skip
    description: str = Field(description="One or two neutral sentences: what the screen shows")
    observations: list[str] = Field(
        description="Visible details relevant to judging fraud, stated as facts"
    )


def prepare_image(data: bytes) -> tuple[bytes, str]:
    """Check that `data` is a real PNG/JPEG/WebP image, then re-encode it as a JPEG with no
    metadata, scaled down to at most MAX_IMAGE_SIDE pixels on the long side."""
    unreadable = "That file isn't a readable image. Send a PNG or JPEG screenshot."
    try:
        with Image.open(BytesIO(data)) as probe:
            fmt, pixels = probe.format, probe.width * probe.height
            probe.verify()
    except (UnidentifiedImageError, OSError, SyntaxError, ValueError) as exc:
        raise MediaError(unreadable) from exc
    except Image.DecompressionBombError as exc:
        raise MediaError("That image is too large. Send a normal screenshot.") from exc
    if fmt not in IMAGE_FORMATS:
        raise MediaError("Unsupported image type. Send a PNG, JPEG or WebP screenshot.")
    if pixels > MAX_IMAGE_PIXELS:
        raise MediaError("That image is too large. Send a normal screenshot.")
    try:
        with Image.open(BytesIO(data)) as im:
            im.load()
            im = ImageOps.exif_transpose(im).convert("RGB")
    except (OSError, SyntaxError, ValueError) as exc:
        raise MediaError(unreadable) from exc
    im.thumbnail((MAX_IMAGE_SIDE, MAX_IMAGE_SIDE))
    out = BytesIO()
    im.save(out, "JPEG", quality=85)
    return out.getvalue(), "image/jpeg"


def audio_format(data: bytes) -> str:
    """The audio container format, from the file's first bytes. Raises MediaError if unknown."""
    for offset, magic, ext in _AUDIO_SIGNATURES:
        if data[offset : offset + len(magic)] == magic:
            return ext
    if len(data) > 1 and data[0] == 0xFF and data[1] & 0xE0 == 0xE0:  # MP3 frame without ID3
        return "mp3"
    raise MediaError(
        "Unsupported audio type. Send an MP3, M4A, WAV, OGG/Opus (WhatsApp voice note), WebM or "
        "FLAC recording."
    )


def _combine(extracted: str, user_text: str | None) -> str:
    note = (user_text or "").strip()
    return f"{extracted}\n\n{note}" if note else extracted


async def normalise_image(
    data: bytes,
    llm: LLMClient,
    user_text: str | None = None,
    lang: Language | None = None,
    max_chars: int = 5000,
) -> tuple[NormalisedInput, ToolResult]:
    image = prepare_image(data)
    reading = await llm.complete_json(
        SCREENSHOT_SYSTEM,
        f"Read this screenshot. Today's date is {date.today():%d %B %Y}.",
        ScreenshotReading,
        images=[image],
    )
    if not reading.visible_text.strip():
        raise MediaError(
            "Kavach couldn't find any text in that image. Send a screenshot of the message, or "
            "paste the text."
        )
    inp = normalise_text(_combine(reading.visible_text, user_text)[:max_chars], lang)
    inp.source = "image"

    description = redact(reading.description).text
    observations = [redact(o).text for o in reading.observations if o.strip()]
    summary = f"Screenshot ({reading.kind.replace('_', ' ')}): {description}"
    if observations:
        summary += " Notable: " + "; ".join(o.rstrip(". ") for o in observations) + "."
    result = ToolResult(
        tool=READ_SCREENSHOT,
        input="screenshot",
        ok=True,
        summary=summary,
        data={"kind": reading.kind, "description": description, "observations": observations},
    )
    return inp, result


async def normalise_audio(
    data: bytes,
    transcriber: Transcriber,
    user_text: str | None = None,
    lang: Language | None = None,
    max_chars: int = 5000,
) -> tuple[NormalisedInput, ToolResult]:
    ext = audio_format(data)
    # `lang` is the language the user wants the ANSWER in (the app always sends its UI
    # language). It says nothing about what was spoken, so Whisper detects that itself: forcing
    # it would garble a Hindi call checked from the English app, and vice versa.
    transcript = await transcriber.transcribe(data, f"recording.{ext}")
    if not transcript.text:
        raise MediaError("Kavach couldn't hear any speech in that recording.")
    text = _combine(transcript.text, user_text)
    truncated = len(text) > max_chars
    inp = normalise_text(text[:max_chars], lang)
    inp.source = "audio"

    seconds = f"{transcript.duration_s:.0f} s of " if transcript.duration_s else ""
    language = {"en": "English", "hi": "Hindi"}.get(transcript.language or "", "unknown language")
    summary = f"Transcribed {seconds}audio ({language}). Transcripts can contain mistakes."
    if truncated:
        summary += f" Only the first {max_chars} characters were analysed."
    result = ToolResult(
        tool=TRANSCRIBE_AUDIO,
        input="recording",
        ok=True,
        summary=summary,
        data={
            "duration_s": transcript.duration_s,
            "language": transcript.language,
            "truncated": truncated,
        },  # fmt: skip
    )
    return inp, result
