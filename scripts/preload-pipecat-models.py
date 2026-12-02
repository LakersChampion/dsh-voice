"""Download and verify the local Smart Turn and Chinese embedding models."""

from __future__ import annotations

from pathlib import Path

from fastembed import TextEmbedding
from pipecat.audio.turn.smart_turn.base_smart_turn import SmartTurnParams
from pipecat.audio.turn.smart_turn.local_smart_turn_v3 import (
    LocalSmartTurnAnalyzerV3,
)


def main() -> int:
    LocalSmartTurnAnalyzerV3(
        sample_rate=16_000,
        params=SmartTurnParams(
            stop_secs=3.0,
            pre_speech_ms=500,
            max_duration_secs=8.0,
        ),
    )
    cache = Path("data/models/fastembed").resolve()
    cache.mkdir(parents=True, exist_ok=True)
    embedding = TextEmbedding(
        model_name="BAAI/bge-small-zh-v1.5",
        cache_dir=str(cache),
        local_files_only=False,
    )
    vector = next(iter(embedding.embed(["模型预热"])))
    print(
        f"PIPECAT_MODELS_READY embedding_dimensions={len(vector)}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
