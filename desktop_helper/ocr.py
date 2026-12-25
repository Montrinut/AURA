"""Read text from an explicitly selected PNG in the owner's local console."""

import argparse
import asyncio
import json
import stat
import sys
from pathlib import Path
from typing import cast

from app.security.image_input import MAX_PNG_BYTES, png_dimensions

MAX_TEXT_BYTES = 8192


class OcrError(RuntimeError):
    """An OCR error that can be displayed without exposing the input."""


def _read_image(path: Path) -> tuple[bytes, int, int]:
    try:
        if path.suffix.lower() != ".png" or not stat.S_ISREG(path.stat().st_mode):
            raise OcrError("Select a regular PNG file.")
        with path.open("rb") as source:
            data = source.read(MAX_PNG_BYTES + 1)
    except (OSError, ValueError):
        raise OcrError("Could not read the selected PNG.") from None
    try:
        width, height = png_dimensions(data)
    except ValueError as exc:
        raise OcrError(str(exc)) from None
    return data, width, height


def windows_languages() -> tuple[str, ...]:
    try:
        from winrt.windows.globalization import Language
        from winrt.windows.media.ocr import OcrEngine

        languages: tuple[Language, ...] = tuple(
            OcrEngine.available_recognizer_languages
        )
    except ImportError:
        raise OcrError(
            "Windows OCR bindings are unavailable. Install the desktop-ocr extra."
        ) from None
    except (OSError, RuntimeError):
        raise OcrError("Could not enumerate Windows OCR languages.") from None
    return tuple(sorted(language.language_tag for language in languages))


async def read_png(
    path: Path, language: str, *, thai_data: Path | None = None
) -> dict[str, str | bool]:
    """Process only the supplied PNG and return a bounded, untrusted text result."""
    data, width, height = _read_image(path)
    try:
        import winrt.windows.foundation  # noqa: F401 - registers async projections
        from winrt.windows.globalization import Language
        from winrt.windows.graphics.imaging import (
            BitmapAlphaMode,
            BitmapDecoder,
            BitmapPixelFormat,
            SoftwareBitmap,
        )
        from winrt.windows.media.ocr import OcrEngine
        from winrt.windows.storage.streams import DataWriter, InMemoryRandomAccessStream
    except ImportError:
        raise OcrError(
            "Windows OCR bindings are unavailable. Install the desktop-ocr extra."
        ) from None

    try:
        selected = Language(language)
        is_thai = selected.language_tag.split("-")[0].lower() == "th"
        supported = OcrEngine.is_language_supported(selected)
        fallback_data = thai_data if is_thai and not supported else None
        if fallback_data is None and not supported:
            raise OcrError("The requested language is unavailable in Windows OCR.")
        if fallback_data is None and max(width, height) > OcrEngine.max_image_dimension:
            raise OcrError("The PNG exceeds the Windows OCR dimension limit.")

        async with asyncio.timeout(10):
            with InMemoryRandomAccessStream() as stream, DataWriter(stream) as writer:
                writer.write_bytes(data)
                await writer.store_async()
                writer.detach_stream()
                stream.seek(0)
                decoder = await BitmapDecoder.create_with_id_async(
                    BitmapDecoder.png_decoder_id, stream
                )
                if (decoder.pixel_width, decoder.pixel_height) != (width, height):
                    raise OcrError(
                        "The decoded PNG dimensions do not match its header."
                    )
                with await decoder.get_software_bitmap_converted_async(
                    BitmapPixelFormat.BGRA8, BitmapAlphaMode.IGNORE
                ) as bitmap:
                    if fallback_data is not None:
                        from winrt.windows.storage.streams import Buffer

                        buffer = Buffer(width * height)
                        with SoftwareBitmap.convert(
                            bitmap, BitmapPixelFormat.GRAY8
                        ) as gray:
                            gray.copy_to_buffer(buffer)
                        if buffer.length != width * height:
                            raise OcrError(
                                "The decoded grayscale buffer has an invalid size."
                            )
                        pixels = bytes(memoryview(buffer))
                    else:
                        engine = OcrEngine.try_create_from_language(selected)
                        if engine is None:
                            raise OcrError(
                                "Windows OCR could not start the requested language."
                            )
                        result = await engine.recognize_async(bitmap)
                        text = "\n".join(line.text for line in result.lines)
        if fallback_data is not None:
            text = _read_thai(pixels, width, height, fallback_data)
    except OcrError:
        raise
    except TimeoutError:
        raise OcrError("Windows OCR timed out.") from None
    except (ImportError, OSError, ValueError, RuntimeError):
        raise OcrError("OCR could not decode or recognize the selected PNG.") from None

    encoded = text.encode("utf-8", errors="replace")
    return {
        "engine": "tesseract" if fallback_data is not None else "windows",
        "language": selected.language_tag,
        "text": encoded[:MAX_TEXT_BYTES].decode("utf-8", errors="ignore"),
        "truncated": len(encoded) > MAX_TEXT_BYTES,
    }


def _read_thai(pixels: bytes, width: int, height: int, thai_data: Path) -> str:
    try:
        from tesserocr import PSM, PyTessBaseAPI  # type: ignore[import-untyped]
    except ImportError:
        raise OcrError("Install the desktop-ocr-thai extra to use Tesseract.") from None
    with PyTessBaseAPI(path=str(thai_data), lang="tha", psm=PSM.AUTO) as engine:
        engine.SetImageBytes(pixels, width, height, 1, width)
        if not engine.Recognize(timeout=5000):
            raise OcrError(
                "Tesseract did not complete recognition within its processing budget."
            )
        return cast(str, engine.GetUTF8Text()).strip()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("image", type=Path, nargs="?")
    parser.add_argument("--list-languages", action="store_true")
    parser.add_argument("--language")
    parser.add_argument("--thai-tessdata", type=Path, metavar="DIRECTORY")
    args = parser.parse_args()
    if args.list_languages:
        if args.image or args.language or args.thai_tessdata:
            parser.error("--list-languages is a separate operation")
    elif args.image is None or args.language is None:
        parser.error("select an image and specify its --language")
    try:
        result = (
            {"windows_languages": windows_languages()}
            if args.list_languages
            else asyncio.run(
                read_png(args.image, args.language, thai_data=args.thai_tessdata)
            )
        )
    except OcrError as exc:
        print(str(exc), file=sys.stderr)
        return 1
    print(json.dumps(result))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
