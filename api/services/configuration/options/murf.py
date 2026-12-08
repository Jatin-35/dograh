"""Murf speech-to-text options (Finch-Indic, Murf's India-hosted streaming model).

Language values are the ones Murf documents for ``finch_indic_1.0``. English is
``en_IN`` in a request, though Murf reports it back as ``en``. Hindi and
English (India), the Hinglish pair, come first.
"""

MURF_STT_MODELS = ("finch_indic_1.0",)
MURF_STT_DEFAULT_LANGUAGES = ("hi", "en_IN")
MURF_STT_LANGUAGES = (
    "hi",
    "en_IN",
    "pa",
    "ta",
    "te",
    "kn",
    "ml",
    "mr",
    "gu",
    "bn",
    "or",
    "as",
)
# How Indic words are written: Murf's default writes each word in its own
# language's script (Hindi in Devanagari, English words in English letters).
MURF_STT_SCRIPTS = ("mixed", "native", "romanized")
