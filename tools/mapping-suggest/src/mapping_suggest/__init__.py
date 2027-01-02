"""mapping-suggest：AI 看表头提出 mapping（列→字段），代码校验后才用。"""

from . import ai
from .suggest import (
    KINDS,
    PROMPT_VERSION,
    VERSION,
    SuggestError,
    Suggestion,
    remember_mapping,
    suggest_mapping,
)

__version__ = VERSION

__all__ = [
    "ai",
    "KINDS",
    "PROMPT_VERSION",
    "VERSION",
    "SuggestError",
    "Suggestion",
    "remember_mapping",
    "suggest_mapping",
]
