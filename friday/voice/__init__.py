"""Voice: LiveKit wake, Silero VAD, whisper.cpp STT, Kokoro TTS.

Dec 2026 pins; Piper (GPL) / pvporcupine / edge-tts dropped,
Chatterbox demoted. Sounddevice loop feeds the pipeline.
"""
from friday.voice.interfaces import (
    PINS,
    STT_TIERS,
    FasterWhisperSTT,
    KokoroTTS,
    LiveKitWakeDetector,
    SileroVAD,
    SpeechToText,
    TextToSpeech,
    VoiceActivityDetector,
    VoiceDependencyError,
    WakeDetector,
    WhisperCppSTT,
    VOICE_CATALOG,
    audio_stats,
    clean_spoken_text, verbalize_for_speech,
    resolve_voice,
    build_voice_components,
    choose_stt_tier,
    clean_transcript,
    detect_specs,
    is_silence,
    stt_threads,
)
from friday.voice.loop import VoiceLoop
from friday.voice.pipeline import OrbState, VoicePipeline

__all__ = [
    "OrbState", "VoicePipeline", "VoiceLoop", "PINS", "STT_TIERS",
    "WakeDetector", "VoiceActivityDetector", "SpeechToText",
    "TextToSpeech", "LiveKitWakeDetector", "SileroVAD",
    "FasterWhisperSTT", "WhisperCppSTT", "KokoroTTS",
    "VoiceDependencyError", "build_voice_components",
    "audio_stats", "choose_stt_tier", "clean_transcript",
    "detect_specs", "is_silence", "stt_threads",
    "VOICE_CATALOG", "clean_spoken_text", "verbalize_for_speech", "resolve_voice",
]
