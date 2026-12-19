"""Voice pipeline (slice 2): wake -> listen -> understand -> speak.

One voice, one path. Everything heavy is lazy-loaded and the whole
pipeline is off unless the profile's Voice listening toggle is on, so
idle JARVIS costs ~nothing. Interfaces are real; model adapters load
their libraries only when first used and never download in tests.
"""

from friday.voice.interfaces import (
    FasterWhisperSTT,
    KokoroTTS,
    LiveKitWakeDetector,
    PiperTTS,
    SileroVAD,
    SpeechToText,
    TextToSpeech,
    VoiceActivityDetector,
    WakeDetector,
)
from friday.voice.pipeline import OrbState, VoicePipeline

__all__ = [
    "OrbState", "VoicePipeline",
    "WakeDetector", "VoiceActivityDetector", "SpeechToText",
    "TextToSpeech", "LiveKitWakeDetector", "SileroVAD",
    "FasterWhisperSTT", "KokoroTTS", "PiperTTS",
]
