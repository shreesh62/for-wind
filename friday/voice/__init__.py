"""Voice: LiveKit wake, Silero VAD, TinyASR STT (only engine), Kokoro TTS.

Dec 2026 pins; Piper (GPL) / pvporcupine / edge-tts dropped,
Chatterbox demoted. Sounddevice loop feeds the pipeline."""

# Lazy re-exports (speed round): importing a submodule of this
# package must not drag in every sibling (some pull heavy
# stacks -- cv2/pyautogui via planner, the whole panel via
# api, surfaces/voice/motor lanes).  Names resolve on first
# attribute access (PEP 562) and are then cached in globals,
# so `from friday.voice import X` behaves exactly as before,
# just later.  Submodule attributes resolve the same way.

import importlib as _importlib

_LAZY = {
    "OrbState": "friday.voice.pipeline",
    "VoicePipeline": "friday.voice.pipeline",
    "VoiceLoop": "friday.voice.loop",
    "PINS": "friday.voice.interfaces",
    "WakeDetector": "friday.voice.interfaces",
    "VoiceActivityDetector": "friday.voice.interfaces",
    "SpeechToText": "friday.voice.interfaces",
    "TextToSpeech": "friday.voice.interfaces",
    "LiveKitWakeDetector": "friday.voice.interfaces",
    "SileroVAD": "friday.voice.interfaces",
    "TinyAsrSTT": "friday.voice.tinyasr",
    "legacy_stt_engine_notice": "friday.voice.tinyasr",
    "tinyasr_language": "friday.voice.tinyasr",
    "KokoroTTS": "friday.voice.interfaces",
    "VoiceDependencyError": "friday.voice.interfaces",
    "build_voice_components": "friday.voice.interfaces",
    "audio_stats": "friday.voice.interfaces",
    "clean_transcript": "friday.voice.interfaces",
    "detect_specs": "friday.voice.interfaces",
    "is_silence": "friday.voice.interfaces",
    "stt_threads": "friday.voice.interfaces",
    "VOICE_CATALOG": "friday.voice.interfaces",
    "clean_spoken_text": "friday.voice.interfaces",
    "verbalize_for_speech": "friday.voice.interfaces",
    "resolve_voice": "friday.voice.interfaces",
}
_SUBMODULES = {"interfaces", "loop", "pipeline", "tinyasr"}

__all__ = [
    "OrbState", "VoicePipeline", "VoiceLoop", "PINS",
    "WakeDetector", "VoiceActivityDetector", "SpeechToText",
    "TextToSpeech", "LiveKitWakeDetector", "SileroVAD",
    "TinyAsrSTT", "legacy_stt_engine_notice", "tinyasr_language",
    "KokoroTTS", "VoiceDependencyError", "build_voice_components",
    "audio_stats", "clean_transcript", "detect_specs",
    "is_silence", "stt_threads", "VOICE_CATALOG", "clean_spoken_text",
    "verbalize_for_speech", "resolve_voice",
]


def __getattr__(name):
    module_name = _LAZY.get(name)
    if module_name is not None:
        value = getattr(_importlib.import_module(module_name), name)
        globals()[name] = value
        return value
    if name in _SUBMODULES:
        return _importlib.import_module("friday.voice." + name)
    raise AttributeError(
        f"module {__name__!r} has no attribute {name!r}")


def __dir__():
    return sorted(set(globals()) | set(__all__) | _SUBMODULES)
