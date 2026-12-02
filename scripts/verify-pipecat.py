"""Verify the local Pipecat Smart Turn and Chinese embedding endpoints."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import httpx
import numpy as np

from dsh_voice.config import load_config
from dsh_voice.turn_detection import PipecatTurnDetector


def main() -> int:
    config_path = Path(sys.argv[1] if len(sys.argv) > 1 else "config.toml").resolve()
    config = load_config(config_path)
    detector = PipecatTurnDetector(config.turn_detection)
    try:
        sample_rate = 16_000
        seconds = np.arange(sample_rate, dtype=np.float64) / sample_rate
        pcm = (
            0.08
            * np.sin(2 * np.pi * 220 * seconds)
            * np.iinfo(np.int16).max
        ).astype("<i2")
        prediction = detector.predict(pcm, sample_rate)
        if prediction is None:
            raise RuntimeError("Pipecat Smart Turn did not return a prediction")

        with httpx.Client(timeout=30) as client:
            response = client.post(
                f"{config.turn_detection.service_url.rstrip('/')}/embed",
                json={
                    "texts": ["用户喜欢茉莉花茶", "明天下午提醒我开会"],
                    "model": config.agent_brain.embedding_model,
                },
            )
            response.raise_for_status()
            payload = response.json()
        vectors = payload.get("vectors")
        if not isinstance(vectors, list) or len(vectors) != 2:
            raise RuntimeError("Pipecat embedding service returned invalid vectors")
        dimensions = len(vectors[0])
        if dimensions <= 0 or any(len(vector) != dimensions for vector in vectors):
            raise RuntimeError("Pipecat embedding dimensions are inconsistent")

        print(
            json.dumps(
                {
                    "turn_model": prediction.model,
                    "turn_complete": prediction.complete,
                    "turn_probability": prediction.probability,
                    "embedding_model": payload.get("model"),
                    "embedding_vectors": len(vectors),
                    "embedding_dimensions": dimensions,
                },
                ensure_ascii=False,
            )
        )
        return 0
    finally:
        detector.close()


if __name__ == "__main__":
    raise SystemExit(main())
