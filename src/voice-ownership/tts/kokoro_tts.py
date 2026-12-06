#!/workspace/iris/jobs/voice-ownership/tts/kokoro-venv/bin/python
"""CPU-only Kokoro-82M synthesizer for the Iris voice loop.

Public API:
    synth(text, recipe) -> (pcm16_bytes, sample_rate)

`recipe` is a dict with:
    weights: {voice_name: float, ...}  # mixed by weighted tensor average
    speed:   float, optional, default 1.0
or a path to a JSON file that is either that object, or a samples file
(with a top-level "samples" list) plus recipe={"path": "...", "id": "A"}.

This module does not touch voice_loop.py. The later swap is one import.
"""

from __future__ import annotations

import json
import os
import shutil
from pathlib import Path
from typing import Any, Union

TTS_DIR = Path(__file__).resolve().parent
MODELS_DIR = TTS_DIR / "kokoro-models"
VOICES_DIR = MODELS_DIR / "voices"
HF_HOME = MODELS_DIR / "hf"
REPO_ID = "hexgrad/Kokoro-82M"
SAMPLE_RATE = 24000
CONFIG_PATH = MODELS_DIR / "config.json"
MODEL_PATH = MODELS_DIR / "kokoro-v1_0.pth"

# Keep Hugging Face downloads inside the durable models folder (not a wiped .cache).
os.environ.setdefault("HF_HOME", str(HF_HOME))
os.environ.setdefault("HUGGINGFACE_HUB_CACHE", str(HF_HOME / "hub"))

_pipeline = None


def _as_recipe(recipe: Union[dict, str, Path]) -> dict:
    if isinstance(recipe, (str, Path)):
        data = json.loads(Path(recipe).read_text(encoding="utf-8"))
        if "weights" in data:
            return data
        raise ValueError(
            f"{recipe} has no 'weights'. Pass a dict like "
            '{"path": "/path/recipe.json", "id": "A"} to pick a sample.'
        )
    if not isinstance(recipe, dict):
        raise TypeError("recipe must be a dict or a path to JSON")
    if "weights" in recipe:
        return recipe
    path = recipe.get("path") or recipe.get("recipe_path")
    sample_id = recipe.get("id")
    if path and sample_id:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        for sample in data.get("samples") or []:
            if sample.get("id") == sample_id:
                return sample
        raise KeyError(f"no sample id {sample_id!r} in {path}")
    raise ValueError("recipe needs 'weights', or 'path' and 'id'")


def ensure_assets(voice_names: list[str]) -> None:
    """Download model + named voices into kokoro-models if they are missing."""
    MODELS_DIR.mkdir(parents=True, exist_ok=True)
    VOICES_DIR.mkdir(parents=True, exist_ok=True)
    HF_HOME.mkdir(parents=True, exist_ok=True)
    from huggingface_hub import hf_hub_download

    def _fetch(filename: str, dest: Path) -> None:
        if dest.is_file() and dest.stat().st_size > 0:
            return
        src = hf_hub_download(repo_id=REPO_ID, filename=filename)
        if Path(src).resolve() != dest.resolve():
            shutil.copy2(src, dest)

    _fetch("config.json", CONFIG_PATH)
    _fetch("kokoro-v1_0.pth", MODEL_PATH)
    for name in voice_names:
        _fetch(f"voices/{name}.pt", VOICES_DIR / f"{name}.pt")


def available_voices() -> list[str]:
    if not VOICES_DIR.is_dir():
        return []
    return sorted(p.stem for p in VOICES_DIR.glob("*.pt"))


def _get_pipeline(voice_names: list[str]):
    global _pipeline
    ensure_assets(voice_names)
    if _pipeline is not None:
        return _pipeline
    import torch
    from kokoro import KModel, KPipeline

    torch.set_num_threads(max(1, min(6, os.cpu_count() or 4)))
    model = (
        KModel(repo_id=REPO_ID, config=str(CONFIG_PATH), model=str(MODEL_PATH))
        .to("cpu")
        .eval()
    )
    _pipeline = KPipeline(lang_code="a", repo_id=REPO_ID, model=model, device="cpu")
    return _pipeline


def mix_voice(pipeline, weights: dict[str, float]):
    import torch

    acc = None
    total = 0.0
    for name, weight in weights.items():
        w = float(weight)
        if w == 0:
            continue
        local = VOICES_DIR / f"{name}.pt"
        if not local.is_file():
            ensure_assets([name])
        pack = pipeline.load_single_voice(str(local))
        acc = pack * w if acc is None else acc + pack * w
        total += w
    if acc is None or total <= 0:
        raise ValueError("recipe weights are empty")
    blend = acc / total
    if not isinstance(blend, torch.Tensor):
        raise TypeError("voice mix did not produce a tensor")
    return blend


def synth(text: str, recipe: Union[dict, str, Path]) -> tuple[bytes, int]:
    """Synthesize `text` and return (signed 16-bit little-endian PCM, sample rate)."""
    import numpy as np

    rec = _as_recipe(recipe)
    weights = rec["weights"]
    speed = float(rec.get("speed", 1.0))
    if not text or not str(text).strip():
        raise ValueError("text is empty")
    pipeline = _get_pipeline(list(weights.keys()))
    voice = mix_voice(pipeline, weights)
    chunks: list[Any] = []
    for _gs, _ps, audio in pipeline(text, voice=voice, speed=speed, split_pattern=r"\n+"):
        if audio is None:
            continue
        chunks.append(np.asarray(audio, dtype=np.float32).reshape(-1))
    if not chunks:
        raise RuntimeError("Kokoro produced no audio")
    wave = np.concatenate(chunks)
    wave = np.clip(wave, -1.0, 1.0)
    pcm16 = (wave * 32767.0).astype(np.int16).tobytes()
    return pcm16, SAMPLE_RATE


def main() -> None:
    import argparse
    import sys
    import time
    import wave

    parser = argparse.ArgumentParser(description="Kokoro CPU synth helper")
    parser.add_argument("text")
    parser.add_argument("--recipe", required=True, help="JSON recipe or samples file")
    parser.add_argument("--id", default=None, help="sample id if --recipe is a samples file")
    parser.add_argument("--out", default=None, help="optional WAV path")
    parser.add_argument("--time", action="store_true", help="print warm RTF and exit")
    args = parser.parse_args()
    recipe: dict = {"path": args.recipe, "id": args.id} if args.id else args.recipe
    # Load once (cold), then time a second call if requested.
    if args.time:
        synth(args.text, recipe)
        t0 = time.perf_counter()
        pcm, sr = synth(args.text, recipe)
        elapsed = time.perf_counter() - t0
    else:
        t0 = time.perf_counter()
        pcm, sr = synth(args.text, recipe)
        elapsed = time.perf_counter() - t0
    duration = (len(pcm) / 2) / sr
    rtf = elapsed / duration if duration else float("inf")
    print(f"sr={sr} duration_s={duration:.3f} synth_s={elapsed:.3f} rtf={rtf:.3f}", file=sys.stderr)
    if args.out:
        with wave.open(args.out, "wb") as wf:
            wf.setnchannels(1)
            wf.setsampwidth(2)
            wf.setframerate(sr)
            wf.writeframes(pcm)
    else:
        sys.stdout.buffer.write(pcm)


if __name__ == "__main__":
    main()
