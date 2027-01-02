"""Pinned TinyASR assets. This module is included in frozen app builds."""

from ..schemas.assets import DownloadPin, TinyManifest

_MODEL_BASE = (
    "https://huggingface.co/TelegramMessenger/TinyASR/resolve/"
    "0b8ad96c026b90e3d47e20fa2b3d7b0c87a68239/models"
)

MANIFEST = TinyManifest(
    version=1,
    # The release helper is bundled; explicit development manifests may override it.
    helpers={},
    models={
        "en-ru-uk": DownloadPin(
            url=f"{_MODEL_BASE}/en-ru-uk.tzf.gz?download=true",
            sha256="5215d4e6c90b9c119f1267862d83833ba5b6ea9c28c5df4ebefe4265e26f2f53",
            size=33400935,
        ),
        "en-es-it-pt": DownloadPin(
            url=f"{_MODEL_BASE}/en-es-it-pt.tzf.gz?download=true",
            sha256="7f2dcfcf16abd076769291aff538afa48ae08697c1ec69b90c7b9896f28b2e20",
            size=32201841,
        ),
        "fr-de": DownloadPin(
            url=f"{_MODEL_BASE}/fr-de.tzf.gz?download=true",
            sha256="bad824503ae2250abab9004e36e863746e540209e01200a2294314e185a6b226",
            size=32274593,
        ),
        "pl-cs-sk": DownloadPin(
            url=f"{_MODEL_BASE}/pl-cs-sk.tzf.gz?download=true",
            sha256="66ecf9a7b787e9dc77e8b1eb56357e38f309101ea8c531825b34961f8da891fd",
            size=31813763,
        ),
        "nl-sv-no-da-is-af": DownloadPin(
            url=f"{_MODEL_BASE}/nl-sv-no-da-is-af.tzf.gz?download=true",
            sha256="f3953e13b986071c11fc333ae6d9ca973fc0a67e9364fb5203e4ac7082e8d234",
            size=38278216,
        ),
        "hu-fi-et": DownloadPin(
            url=f"{_MODEL_BASE}/hu-fi-et.tzf.gz?download=true",
            sha256="1a9748a89206e1dd0d34111d36e9c26e6ce81118da9258287601adcaaebca353",
            size=37774766,
        ),
        "ro-sq": DownloadPin(
            url=f"{_MODEL_BASE}/ro-sq.tzf.gz?download=true",
            sha256="3ded1e7a2330cf38ebabbf1521d90f91ab6f3c32fbf01be009910fc190546d91",
            size=36809390,
        ),
    },
    vad=DownloadPin(
        url=f"{_MODEL_BASE}/silero_vad.onnx.gz?download=true",
        sha256="4f4fd094f7d05a852d037c5c190c91fd2c0b87047f4f788da63ad7322e7fbc13",
        size=1936861,
    ),
)
