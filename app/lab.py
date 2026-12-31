"""Helpers the agent can use in the Python it writes. Each call runs in the run's own folder, next to clip.wav."""
import json
import os
from functools import lru_cache
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import scipy.signal as sig
import soundfile as sf

MODELS = Path(os.environ.get("SOUND_LAB_MODELS", "/models"))
BG, PANEL, INK, DIM = "#0e1116", "#161b22", "#e6edf3", "#8b949e"
BLUE, YELLOW, GREEN, RED, PURPLE = "#6cb6ff", "#f2c94c", "#7ee2a8", "#ff8f87", "#c9a2ff"
plt.rcParams.update({
    "figure.facecolor": PANEL, "axes.facecolor": BG, "savefig.facecolor": PANEL,
    "text.color": INK, "axes.labelcolor": INK, "axes.titlecolor": INK, "xtick.color": DIM, "ytick.color": DIM,
    "axes.edgecolor": "#30363d", "grid.color": "#30363d", "axes.grid": True, "grid.linewidth": 0.6,
    "axes.prop_cycle": matplotlib.cycler(color=[BLUE, YELLOW, GREEN, RED, PURPLE]),
    "figure.figsize": (9, 4), "figure.dpi": 110, "font.size": 12, "lines.linewidth": 1.4,
    "image.cmap": "magma", "legend.facecolor": PANEL, "legend.edgecolor": "#30363d",
    "axes.spines.top": False, "axes.spines.right": False,
})


def load(sr=None):
    """The clip as (samples, sample_rate): mono floats. Give sr to resample."""
    x, rate = sf.read("clip.wav", dtype="float64", always_2d=True)
    x = x.mean(axis=1)
    if sr and sr != rate:
        g = np.gcd(sr, rate)
        x, rate = sig.resample_poly(x, sr // g, rate // g), sr
    return x, rate


def db(v):
    return 20 * np.log10(np.maximum(np.abs(v), 1e-12))


def save(name, fig=None):
    """Save the current figure as <name>.png. You will be shown it, and can publish it by name."""
    fig = fig or plt.gcf()
    fig.tight_layout()
    fig.savefig(f"{Path(name).stem}.png")
    plt.close(fig)


def spectrogram(x, sr, ax=None, fmin=0, fmax=None, t0=0.0, nperseg=2048, span=70):
    """Draw a spectrogram in dB on ax, and return (freqs, times, levels in dB)."""
    f, t, z = sig.spectrogram(x, sr, nperseg=min(nperseg, len(x)), noverlap=int(min(nperseg, len(x)) * 0.85))
    level = 10 * np.log10(z + 1e-16)
    keep = (f >= fmin) & (f <= (fmax or sr / 2))
    if ax is None:
        ax = plt.gca()
    top = np.percentile(level[keep], 99.7)
    ax.pcolormesh(t + t0, f[keep], level[keep], vmin=top - span, vmax=top, rasterized=True)
    ax.grid(False)
    ax.set(xlabel="Time (s)", ylabel="Frequency (Hz)")
    return f, t + t0, level


@lru_cache(1)
def _whisper():
    from faster_whisper import WhisperModel
    return WhisperModel(str(MODELS / "whisper"), device="cpu", compute_type="int8", local_files_only=True)


def transcribe():
    """Words heard, with times and probabilities. It invents words when there is no speech: check no_speech and p."""
    x, _ = load(16000)
    segments, info = _whisper().transcribe(x.astype("float32"), word_timestamps=True, beam_size=1)
    return {"language": info.language, "language_p": round(info.language_probability, 2), "segments": [
        {"text": s.text.strip(), "no_speech": round(s.no_speech_prob, 2), "avg_logprob": round(s.avg_logprob, 2),
         "words": [[w.word.strip(), round(w.start, 2), round(w.end, 2), round(w.probability, 2)] for w in s.words or []]}
        for s in segments]}


@lru_cache(1)
def _tagger():
    import onnxruntime as ort
    options = ort.SessionOptions()
    options.log_severity_level = 3
    labels = json.loads((MODELS / "ast/config.json").read_text())["id2label"]
    session = ort.InferenceSession(str(MODELS / "ast/onnx/model_quantized.onnx"), options, providers=["CPUExecutionProvider"])
    return session, [labels[str(i)] for i in range(len(labels))]


def tag_sounds(start=0.0, end=None, top=8, gain=True):
    """Likely sound types (from 527 AudioSet labels) with scores from 0 to 1, for a stretch of the clip. gain normalises quiet clips."""
    import kaldi_native_fbank as knf
    x, sr = load(16000)
    x = x[int(start * sr):int((end or len(x) / sr) * sr)]
    x = x - x.mean()
    if gain:
        x = x * 0.3 / (np.abs(x).max() + 1e-9)
    options = knf.FbankOptions()
    options.frame_opts.samp_freq, options.frame_opts.dither, options.frame_opts.window_type = sr, 0.0, "hanning"
    options.mel_opts.num_bins, options.htk_compat, options.use_energy = 128, True, False
    bank = knf.OnlineFbank(options)
    bank.accept_waveform(sr, x.tolist())
    bank.input_finished()
    frames = np.array([bank.get_frame(i) for i in range(bank.num_frames_ready)], dtype="float32")[:1024]
    frames = np.pad(frames, ((0, 1024 - len(frames)), (0, 0)))
    frames = (frames + 4.2677393) / (4.5689974 * 2)
    session, labels = _tagger()
    logits = session.run(None, {session.get_inputs()[0].name: frames[None]})[0][0]
    scores = 1 / (1 + np.exp(-logits))
    return [(labels[i], round(float(scores[i]), 3)) for i in np.argsort(-scores)[:top]]


def overview():
    """A first look: levels, bands, loudest moments, sound types, any speech, and a chart saved as overview.png."""
    x, sr = load()
    n = sr // 10
    levels = db(np.sqrt((x[: len(x) // n * n].reshape(-1, n) ** 2).mean(1)))
    f, p = sig.welch(x, sr, nperseg=min(len(x), 8192))
    bands = [(20, 60), (60, 250), (250, 1000), (1000, 4000), (4000, 8000), (8000, 16000), (16000, 24000)]
    print(f"{len(x) / sr:.2f} s, {sr} Hz, mono. Peak {db(np.abs(x).max()):.1f} dBFS, RMS {db(x.std()):.1f} dBFS, quietest tenth {np.percentile(levels, 10):.1f} dBFS")
    print("Level every 0.1 s (dBFS):", " ".join(f"{v:.0f}" for v in levels))
    print("Bands (dBFS):", ", ".join(f"{a}-{b} Hz {10 * np.log10(p[(f >= a) & (f < b)].sum() * f[1] + 1e-20):.0f}" for a, b in bands if a < sr / 2))
    print("Sound types, whole clip:", tag_sounds())
    for a in np.arange(0, len(x) / sr - 1, 2):
        print(f"  {a:.0f}-{a + 2:.0f} s:", tag_sounds(a, a + 2, 4))
    print("Speech-to-text:", json.dumps(transcribe(), ensure_ascii=False))
    fig, (a, b) = plt.subplots(2, 1, figsize=(10, 6.4), height_ratios=[1, 2.4], sharex=True)
    a.plot(np.arange(len(x)) / sr, x, lw=0.5)
    a.set_ylabel("Amplitude")
    spectrogram(x, sr, b)
    b.set_xlim(0, len(x) / sr)
    save("overview", fig)
