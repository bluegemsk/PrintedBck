"""PrintedBck - cold backup of binary files on printed A4 sheets.

Files are compressed, optionally encrypted, protected with Reed-Solomon ECC and
CRC-32, and rendered as high-density black/white module grids with corner
fiducials, an internal sync grid and a strongly protected sheet header.
"""
from .constants import FORMAT_VERSION, PROJECT_URL

__version__ = "0.1.2"

from .layout import SUPPORTED_DPI, Capacity, Layout, PROFILES, capacity, profile_layout  # noqa: E402
from .encoder import EncodedBackup, encode_bytes, encode_file, plan_backup  # noqa: E402
from .decoder import (  # noqa: E402
    DecodeError,
    DecodeResult,
    MissingSheetsError,
    PasswordError,
    decode_files,
    decode_images,
    decode_page,
    read_header,
    read_headers,
)

__all__ = [
    "FORMAT_VERSION", "PROJECT_URL", "__version__",
    "SUPPORTED_DPI", "Capacity", "Layout", "PROFILES", "capacity", "profile_layout",
    "EncodedBackup", "encode_bytes", "encode_file", "plan_backup",
    "DecodeError", "DecodeResult", "MissingSheetsError", "PasswordError",
    "decode_files", "decode_images", "decode_page", "read_header", "read_headers",
]
