"""Smart Turn v3.2 optional end-of-turn detector (BSD-2-Clause).

Official pipecat-ai/smart-turn-v3 CPU ONNX (int8, mel input
[1,80,800], logits out), pinned revision + sha256 in the
onboarding manifest, consent download only, never in the default
set. The model's log-mel front-end reimplemented in numpy (no
transformers dependency): 16kHz, n_fft=400, hop=160, 80 Slaney
mel bins, last 8s zero-padded at front. Returns True when the
turn sounds complete; any failure returns True so endpointing
falls back to Silero hysteresis instead of wedging.
"""
from __future__ import annotations

import math
from pathlib import Path

SAMPLE_RATE = 16000
WINDOW = 128000          # 8s
N_FFT = 400
HOP = 160
N_MELS = 80


def _mel_filters():
    import numpy as np
    # Slaney mel scale (the model's filterbank contract).
    def hz_to_mel(f):
        f = np.asarray(f, dtype=np.float64)
        mel = 3.0 * f / 200.0
        log_t = f >= 1000.0
        mel = np.where(
            log_t,
            15.0 + 27.0 * np.log(np.maximum(f, 1.0) / 1000.0)
            / math.log(6.4),
            mel)
        return mel

    def mel_to_hz(m):
        m = np.asarray(m, dtype=np.float64)
        f = 200.0 * m / 3.0
        log_t = m >= 15.0
        return np.where(
            log_t,
            1000.0 * (6.4 ** ((m - 15.0) / 27.0)), f)

    fft_freqs = np.linspace(0, SAMPLE_RATE / 2, N_FFT // 2 + 1)
    mel_points = mel_to_hz(np.linspace(
        hz_to_mel(0.0), hz_to_mel(SAMPLE_RATE / 2), N_MELS + 2))
    filters = np.zeros((N_MELS, len(fft_freqs)))
    for i in range(N_MELS):
        left, center, right = mel_points[i:i + 3]
        up = (fft_freqs - left) / max(center - left, 1e-9)
        down = (right - fft_freqs) / max(right - center, 1e-9)
        filters[i] = np.maximum(0, np.minimum(up, down))
    enorm = 2.0 / (mel_points[2:N_MELS + 2]
                   - mel_points[:N_MELS])
    filters *= enorm[:, None]
    return filters.astype(np.float32)


_FILTERS = None


def log_mel(audio_int16: bytes):
    """int16 PCM bytes -> float32 [80,800] Smart Turn log-mel."""
    import numpy as np
    global _FILTERS
    if _FILTERS is None:
        _FILTERS = _mel_filters()
    if not isinstance(audio_int16, (bytes, bytearray, memoryview)):
        raise TypeError("smart-turn audio must be PCM bytes")
    # Only the last 8s window is used; slice before copying so a
    # huge buffer is never duplicated whole.
    audio_int16 = bytes(audio_int16[-(WINDOW * 2 + 2):])
    audio_int16 = audio_int16[:len(audio_int16)
                              - (len(audio_int16) % 2)]
    samples = np.frombuffer(audio_int16, dtype=np.int16) \
        .astype(np.float32) / 32768.0
    samples = samples[-WINDOW:]
    if len(samples) < WINDOW:
        samples = np.pad(samples, (WINDOW - len(samples), 0))
    # Center-pad reflect like torch stft(center=True).
    padded = np.pad(samples, N_FFT // 2, mode="reflect")
    frames = np.lib.stride_tricks.sliding_window_view(
        padded, N_FFT)[::HOP]
    window = np.hanning(N_FFT + 1)[:-1].astype(np.float32)
    spectrum = np.fft.rfft(frames * window, axis=1)
    power = (np.abs(spectrum) ** 2).T          # [201, 800]
    mel = (_FILTERS @ power)[:, :800]  # model drops last frame
    log = np.log10(np.maximum(mel, 1e-10))
    log = np.maximum(log, log.max() - 8.0)
    return ((log + 4.0) / 4.0).astype(np.float32)


class SmartTurnDetector:
    def __init__(self, model_path: str, *,
                 threshold: float = 0.5, session=None) -> None:
        self.model_path = model_path if isinstance(model_path, str) else ""
        try:
            _thr_ok = not isinstance(threshold, bool) and \
                isinstance(threshold, (int, float)) and \
                math.isfinite(float(threshold))
        except OverflowError:
            _thr_ok = False
        if not _thr_ok:
            threshold = 0.5
        self.threshold = max(0.05, min(0.95, float(threshold)))
        self._session = session
        self.last_probability = None

    def _load(self):
        if self._session is None:
            import onnxruntime as ort
            opts = ort.SessionOptions()
            opts.intra_op_num_threads = 2
            self._session = ort.InferenceSession(
                self.model_path,
                sess_options=opts,
                providers=["CPUExecutionProvider"])
        return self._session

    def probability(self, audio_int16: bytes) -> float:
        import numpy as np
        if not isinstance(audio_int16, (bytes, bytearray,
                                        memoryview)) \
                or len(audio_int16) < 2:
            # Unknown, not confident-complete. __call__ keeps the
            # documented True fallback to VAD hysteresis.
            self.last_probability = None
            raise ValueError("smart-turn needs PCM audio")
        session = self._load()
        features = log_mel(audio_int16)[None, :, :]
        _inputs = session.get_inputs()
        if not _inputs:
            self.last_probability = None
            raise ValueError("smart-turn model has no inputs")
        _out = session.run(None, {_inputs[0].name: features})
        if not _out:
            self.last_probability = None
            raise ValueError("smart-turn returned no logits")
        logits = _out[0]
        flat = np.asarray(logits).reshape(-1)
        if flat.size != 1:
            # Extra logits are a different/corrupt model
            # contract; reading only the first fabricates a
            # completeness score from unknown output.
            self.last_probability = None
            raise ValueError("smart-turn returned bad logits")
        raw = flat[0].item() if hasattr(flat[0], "item") else flat[0]
        if isinstance(raw, bool) or not isinstance(
                raw, (int, float)):
            self.last_probability = None
            raise ValueError("smart-turn returned non-numeric logit")
        value = float(raw)
        if not math.isfinite(value):
            self.last_probability = None
            raise ValueError("smart-turn returned non-finite logit")
        value = max(-60.0, min(60.0, value))
        # Stable sigmoid: exp(1000) overflowed for a strongly
        # incomplete turn and __call__ then returned True.
        if value >= 0:
            self.last_probability = 1.0 / (1.0 + math.exp(-value))
        else:
            exp_v = math.exp(value)
            self.last_probability = exp_v / (1.0 + exp_v)
        return self.last_probability

    def __call__(self, audio_int16: bytes) -> bool:
        try:
            # Revalidate at use: a mutated 0/negative/string
            # threshold must not fabricate turn-complete.
            thr = self.threshold
            if isinstance(thr, bool) or not isinstance(
                    thr, (int, float)) or \
                    not math.isfinite(float(thr)):
                thr = 0.5
            thr = max(0.05, min(0.95, float(thr)))
            return self.probability(audio_int16) >= thr
        except Exception:
            return True  # fall back to VAD hysteresis, never wedge


def build_turn_detector(models_dir):
    try:
        path = Path(models_dir) / "smart-turn-v3.2-cpu.onnx"
    except (TypeError, ValueError):
        return None
    return SmartTurnDetector(str(path)) if path.is_file() else None
