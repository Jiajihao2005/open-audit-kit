"""shenji-recognize：上传批次与识别防呆（A3）。"""

from .core import (
    KINDS,
    VERSION,
    RecognitionReport,
    RecognizeError,
    extract_period,
    recognize_upload,
)

__version__ = VERSION

__all__ = [
    "KINDS",
    "VERSION",
    "RecognitionReport",
    "RecognizeError",
    "extract_period",
    "recognize_upload",
]
