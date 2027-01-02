import hashlib
from pathlib import Path
import subprocess
import sys
from threading import Event

import httpx
import pytest

from voice_input import adapters
from voice_input.asr_assets import whisper as whisper_assets
from voice_input.adapters import Cancelled, ModelSetupStage, WhisperCppAdapter, WorkError
from voice_input.config import WhisperCppConfig
from voice_input.schemas.assets import DownloadPin, ModelPin


DATA = b"verified whisper model"
HTTP_CLIENT = httpx.Client


@pytest.fixture
def download(tmp_path, monkeypatch):
    monkeypatch.setitem(whisper_assets.MODELS, "test", ModelPin(len(DATA), hashlib.sha256(DATA).hexdigest()))
    monkeypatch.setattr(whisper_assets, "VAD_FILENAME", "vad.bin")
    monkeypatch.setattr(whisper_assets, "VAD", DownloadPin(
        "https://example.test/vad", hashlib.sha256(DATA).hexdigest(), len(DATA),
    ))
    monkeypatch.setattr(adapters, "bundled_executable", lambda: tmp_path / "whisper-cli.exe")
    requests = []
    content = [DATA]

    def handler(request):
        requests.append(request.url)
        return httpx.Response(200, stream=httpx.ByteStream(content[0]))

    monkeypatch.setattr(
        whisper_assets.httpx, "Client",
        lambda **kwargs: HTTP_CLIENT(transport=httpx.MockTransport(handler), **kwargs),
    )
    asr = WhisperCppAdapter(WhisperCppConfig("test", "en", tmp_path / "cache", 5))
    return asr, requests, content


def test_download_progress_verified_cache_and_repair(download):
    asr, requests, content = download
    events = []
    asr.prepare(events.append)
    assert len(requests) == 2
    assert whisper_assets.REVISION in str(requests[0])
    assert events[0].downloaded_bytes == 0
    assert events[-1].stage is ModelSetupStage.DOWNLOADING
    assert events[-1].downloaded_bytes == events[-1].total_bytes == len(DATA)
    assert asr.model.read_bytes() == DATA

    other = WhisperCppAdapter(asr.settings)
    other.prepare(lambda _: pytest.fail("Verified cache should not download"))
    assert len(requests) == 2
    asr.model.write_bytes(b"x" * len(DATA))
    other = WhisperCppAdapter(asr.settings)
    other.prepare()
    assert len(requests) == 3 and other.model.read_bytes() == DATA


@pytest.mark.parametrize("body", [b"short", b"x" * len(DATA), DATA + b"extra"])
def test_invalid_download_is_not_published(download, tmp_path, body):
    asr, _, content = download
    content[0] = body
    with pytest.raises(WorkError, match="Whisper model download"):
        asr.prepare()
    assert asr.model is None
    assert not list(tmp_path.rglob("*.bin"))
    assert not list(tmp_path.rglob("*.part"))


def test_cancelled_download_is_not_published(download, tmp_path):
    asr, _, _ = download
    cancel = Event()
    with pytest.raises(Cancelled):
        whisper_assets.resolve_model(
            "test", asr.settings.cache_dir,
            lambda *_: cancel.set(),
            lambda: adapters.check_cancelled(cancel),
        )
    assert not list(tmp_path.rglob("*.bin"))
    assert not list(tmp_path.rglob("*.part"))


def test_insecure_redirect_is_rejected(download, tmp_path, monkeypatch):
    asr, _, _ = download
    transport = httpx.MockTransport(
        lambda request: httpx.Response(302, headers={"location": "http://example.test/model"}),
    )
    monkeypatch.setattr(whisper_assets.httpx, "Client", lambda **kwargs: HTTP_CLIENT(
        transport=transport, **kwargs,
    ))
    with pytest.raises(WorkError, match="redirects must use HTTPS"):
        asr.prepare()
    assert not list(tmp_path.rglob("*.bin"))
    assert not list(tmp_path.rglob("*.part"))


def test_vad_failure_prevents_transcription(download, tmp_path, monkeypatch):
    asr, _, _ = download
    monkeypatch.setattr(adapters, "resolve_vad", lambda *_: (_ for _ in ()).throw(
        whisper_assets.WhisperAssetError("VAD unavailable"),
    ))
    monkeypatch.setattr(adapters.subprocess, "Popen", lambda *_args, **_kwargs: pytest.fail("Launched"))
    with pytest.raises(WorkError, match="VAD unavailable"):
        asr.transcribe(tmp_path / "audio.wav", Event())
    assert asr.model.read_bytes() == DATA


def test_whisper_runs_bundled_cli_and_reads_utf8_output(download, tmp_path, monkeypatch):
    asr, requests, _ = download
    audio = tmp_path / "job with spaces" / "audio.wav"
    audio.parent.mkdir()
    audio.touch()
    real_popen = subprocess.Popen

    def launch(argv, **kwargs):
        assert argv == [
            str(tmp_path / "whisper-cli.exe"), "-m", str(asr.model), "-l", "en",
            "-f", str(audio), "-otxt", "-of", str(audio.parent / "transcript"),
            "-ng", "--vad", "-vm", str(asr.vad),
        ]
        assert kwargs["cwd"] == audio.parent and kwargs["shell"] is False
        return real_popen([
            sys.executable, "-c",
            "from pathlib import Path; Path('transcript.txt').write_bytes('Привіт!\\n'.encode())",
        ], **kwargs)

    monkeypatch.setattr(adapters.subprocess, "Popen", launch)
    assert asr.transcribe(audio, Event()) == "Привіт!"
    assert len(requests) == 2
    assert asr.transcribe(audio, Event()) == "Привіт!"
    assert len(requests) == 2


def test_bundled_executable_missing_prevents_download(download, tmp_path, monkeypatch):
    asr, requests, _ = download
    monkeypatch.setattr(adapters, "bundled_executable",
                        lambda: (_ for _ in ()).throw(whisper_assets.WhisperAssetError("missing")))
    with pytest.raises(WorkError, match="missing"):
        asr.prepare()
    assert not requests and not (tmp_path / "cache").exists()


@pytest.mark.parametrize("frozen", [False, True])
def test_relocated_whisper_executable_path(monkeypatch, frozen):
    monkeypatch.setattr(whisper_assets.sys, "platform", "win32")
    monkeypatch.setattr(whisper_assets.sys, "frozen", frozen, raising=False)
    monkeypatch.setattr(whisper_assets.platform, "machine", lambda: "AMD64")
    monkeypatch.setattr(Path, "is_file", lambda _: True)
    folder = "whisper" if frozen else "build/whisper-b5907"
    assert whisper_assets.bundled_executable() == Path(__file__).resolve().parents[1] / folder / "whisper-cli.exe"
