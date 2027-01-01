"""Pinned TinyASR assets. This module is included in frozen app builds."""

_MODEL_BASE = (
    "https://huggingface.co/TelegramMessenger/TinyASR/resolve/"
    "0b8ad96c026b90e3d47e20fa2b3d7b0c87a68239/models"
)

MANIFEST = {
    "version": 1,
    # The release helper is bundled; explicit development manifests may override it.
    "helpers": {},
    "models": {
        "en-ru-uk": {
            "url": f"{_MODEL_BASE}/en-ru-uk.tzf.gz?download=true",
            "sha256": "5215d4e6c90b9c119f1267862d83833ba5b6ea9c28c5df4ebefe4265e26f2f53",
            "size": 33400935,
        },
    },
    "vad": {
        "url": f"{_MODEL_BASE}/silero_vad.onnx.gz?download=true",
        "sha256": "4f4fd094f7d05a852d037c5c190c91fd2c0b87047f4f788da63ad7322e7fbc13",
        "size": 1936861,
    },
}
