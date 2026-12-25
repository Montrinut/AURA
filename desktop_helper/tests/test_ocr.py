import asyncio
import os
import struct
from pathlib import Path

import pytest
from app.security.image_input import MAX_PNG_BYTES, MAX_PNG_SIDE

from desktop_helper import ocr

FIXTURES = Path(__file__).parent / "fixtures"
PNG_HEADER = (FIXTURES / "ocr-en.png").read_bytes()[:16]


@pytest.mark.parametrize(
    ("extension", "data", "message"),
    [
        (".txt", b"invalid", "regular PNG"),
        (".png", b"invalid", "invalid PNG header"),
        (".png", b"x" * (MAX_PNG_BYTES + 1), "4 MiB"),
        (
            ".png",
            PNG_HEADER + struct.pack(">II", 1, MAX_PNG_SIDE + 1) + bytes(9),
            "dimensions",
        ),
        (
            ".png",
            PNG_HEADER + struct.pack(">II", 4096, 4096) + bytes(9),
            "dimensions",
        ),
    ],
)
def test_read_png_rejects_invalid_or_oversized_input(
    tmp_path: Path, extension: str, data: bytes, message: str
) -> None:
    image = tmp_path / ("image" + extension)
    image.write_bytes(data)
    with pytest.raises(ocr.OcrError, match=message):
        asyncio.run(ocr.read_png(image, "en-US"))


def test_windows_ocr_reads_synthetic_text_and_bounds_output(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    pytest.importorskip("winrt.windows.media.ocr")
    if "en-US" not in ocr.windows_languages():
        pytest.skip("Windows en-US OCR is unavailable")
    image = FIXTURES / "ocr-en.png"
    assert asyncio.run(ocr.read_png(image, "en-US")) == {
        "engine": "windows",
        "language": "en-US",
        "text": "AURA 123",
        "truncated": False,
    }
    monkeypatch.setattr(ocr, "MAX_TEXT_BYTES", 4)
    truncated = asyncio.run(ocr.read_png(image, "en-US"))
    assert truncated["truncated"] and truncated["text"] == "AURA"


def test_thai_ocr_uses_explicit_fallback_when_windows_does_not_support_thai() -> None:
    pytest.importorskip("winrt.windows.media.ocr")
    from winrt.windows.globalization import Language
    from winrt.windows.media.ocr import OcrEngine

    image = FIXTURES / "ocr-th.png"
    if OcrEngine.is_language_supported(Language("th-TH")):
        result = asyncio.run(ocr.read_png(image, "th-TH"))
        assert result["engine"] == "windows"
    else:
        with pytest.raises(ocr.OcrError, match="language is unavailable"):
            asyncio.run(ocr.read_png(image, "th-TH"))
        tessdata = os.environ.get("AURA_TEST_TESSDATA")
        if not tessdata:
            pytest.skip("Set AURA_TEST_TESSDATA to verify optional Thai fallback")
        pytest.importorskip("tesserocr")
        result = asyncio.run(ocr.read_png(image, "th-TH", thai_data=Path(tessdata)))
        assert result["engine"] == "tesseract"
    assert result["text"] == "ทดสอบภาษาไทย"
