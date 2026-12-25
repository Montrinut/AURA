"""Bound PNG input before handing it to a native image decoder."""

import struct

MAX_PNG_BYTES = 4 * 1024 * 1024
MAX_PNG_PIXELS = 8 * 1024 * 1024
MAX_PNG_SIDE = 4096
_PNG_HEADER = b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR"


def png_dimensions(data: bytes) -> tuple[int, int]:
    if len(data) > MAX_PNG_BYTES:
        raise ValueError("The PNG exceeds the 4 MiB limit.")
    if len(data) < 33 or not data.startswith(_PNG_HEADER):
        raise ValueError("The selected file has an invalid PNG header.")
    width, height = struct.unpack_from(">II", data, len(_PNG_HEADER))
    if (
        not 1 <= width <= MAX_PNG_SIDE
        or not 1 <= height <= MAX_PNG_SIDE
        or width * height > MAX_PNG_PIXELS
    ):
        raise ValueError("The PNG dimensions exceed the image limits.")
    return width, height
