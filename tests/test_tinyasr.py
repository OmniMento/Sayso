from contextlib import contextmanager
import hashlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import subprocess
import sys
from threading import Event, Thread

import pytest

from voice_input import adapters
from voice_input.asr_assets import tinyasr as tinyasr_assets
from voice_input.asr_assets.manifest import MANIFEST
from voice_input.adapters import Cancelled, ModelSetupStage, TinyAsrAdapter, WorkError
from voice_input.config import TinyAsrConfig
from voice_input.schemas.assets import DownloadPin, TinyManifest
from voice_input.schemas.config import TINYASR_LANGUAGES


FILES = {
    "/helper": b"test helper bytes",
    "/pack": b"test model pack",
    "/vad": b"test VAD",
}


@pytest.mark.parametrize("change", [
    {"size": True}, {"size": 0}, {"size": 129 * 1024 * 1024},
    {"sha256": "invalid"}, {"url": "http://example.com/model"},
    {"url": "https://user:password@example.com/model"}, {"unexpected": "field"},
])
def test_untrusted_tinyasr_asset_is_rejected(change):
    entry = {"size": 1, "sha256": "a" * 64, "url": "https://example.com/model"}
    entry.update(change)
    with pytest.raises(tinyasr_assets.AssetError):
        tinyasr_assets.parse_asset("model.tzf.gz", entry, False)


def test_local_manifest_tool_uses_relocated_pins(tmp_path):
    helper = tmp_path / "helper.exe"
    helper.write_bytes(b"test helper")
    output = tmp_path / "manifest.json"
    script = Path(__file__).resolve().parents[1] / "tools" / "sayso-tinyasr" / "local-manifest.py"
    subprocess.run([sys.executable, str(script), "--helper", str(helper), "--output", str(output)],
                   check=True, capture_output=True)
    data = json.loads(output.read_text(encoding="utf-8"))
    assert data["helpers"]["windows-x86_64"]["sha256"] == hashlib.sha256(b"test helper").hexdigest()
    assert data["models"]["en-ru-uk"]["url"].startswith("https://")


def test_model_pins_and_supported_languages_stay_in_sync():
    assert set(MANIFEST.models) == set(TINYASR_LANGUAGES)
    for name, pin in MANIFEST.models.items():
        asset = tinyasr_assets.parse_asset(
            f"{name}.tzf.gz", {"url": pin.url, "size": pin.size, "sha256": pin.sha256}, False,
        )
        assert asset.source.host == "huggingface.co"
        assert f"/{name}.tzf.gz" in asset.source.path
        assert TINYASR_LANGUAGES[name]


def test_local_manifest_accepts_only_some_model_files(tmp_path):
    helper = tmp_path / "helper.exe"
    helper.write_bytes(b"test helper")
    assets = tmp_path / "assets"
    assets.mkdir()
    (assets / "en-ru-uk.tzf.gz").write_bytes(b"local model")
    (assets / "silero_vad.onnx.gz").write_bytes(b"local vad")
    output = tmp_path / "manifest.json"
    script = Path(__file__).resolve().parents[1] / "tools" / "sayso-tinyasr" / "local-manifest.py"
    subprocess.run([sys.executable, str(script), "--helper", str(helper), "--output", str(output),
                    "--assets-dir", str(assets)], check=True, capture_output=True)
    data = json.loads(output.read_text(encoding="utf-8"))
    assert data["models"]["en-ru-uk"]["path"] == str((assets / "en-ru-uk.tzf.gz").resolve())
    assert data["vad"]["path"] == str((assets / "silero_vad.onnx.gz").resolve())
    assert data["models"]["fr-de"]["url"].startswith("https://")


@pytest.mark.parametrize("frozen", [False, True])
def test_relocated_tinyasr_helper_path(monkeypatch, frozen):
    monkeypatch.setattr(sys, "frozen", frozen, raising=False)
    folder = "tinyasr" if frozen else "tools/sayso-tinyasr/target/release"
    assert tinyasr_assets.bundled_helper() == Path(__file__).resolve().parents[1] / folder / "sayso-tinyasr.exe"


@contextmanager
def serve_assets(files, requests):
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            requests.append(self.path)
            if self.path not in files:
                self.send_error(404)
                return
            data = files[self.path]
            self.send_response(200)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def log_message(self, *_):
            pass

    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        thread = Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01})
        thread.start()
        try:
            yield f"http://127.0.0.1:{server.server_port}"
        finally:
            server.shutdown()
            thread.join()


@pytest.fixture
def manifest(tmp_path, monkeypatch):
    path = tmp_path / "manifest.json"
    monkeypatch.setenv("SAYSO_TINYASR_MANIFEST", str(path))
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "local"))
    monkeypatch.setattr(tinyasr_assets, "helper_platform", lambda: "windows-x86_64")

    def write(base=None):
        def entry(name):
            data = FILES[name]
            if base is None:
                source = tmp_path / name.lstrip("/")
                source.write_bytes(data)
                location = {"path": str(source)}
            else:
                location = {"url": base + name}
            return dict(location, size=len(data), sha256=hashlib.sha256(data).hexdigest())

        path.write_text(json.dumps({
            "version": 1,
            "helpers": {"windows-x86_64": entry("/helper")},
            "models": {"en-ru-uk": entry("/pack"), "unselected": {"url": "invalid"}},
            "vad": entry("/vad"),
        }), encoding="utf-8")

    return write


def test_first_download_and_offline_cache_hit(manifest, tmp_path, monkeypatch):
    for module in ("faster_whisper", "huggingface_hub"):
        monkeypatch.setitem(sys.modules, module, None)
    requests = []
    progress = []
    settings = TinyAsrConfig("en-ru-uk", "en", 5)
    with serve_assets(FILES, requests) as base:
        manifest(base)
        TinyAsrAdapter(settings).prepare(progress.append)
    assert requests == ["/helper", "/pack", "/vad"]
    assert {event.asset_name for event in progress if event.downloaded_bytes == event.total_bytes} == {
        "sayso-tinyasr.exe", "en-ru-uk.tzf.gz", "silero_vad.onnx.gz",
    }
    assert all(event.stage is ModelSetupStage.DOWNLOADING for event in progress)
    monkeypatch.setattr(tinyasr_assets.httpx, "Client", lambda **_: pytest.fail("Cache hit used HTTP"))
    TinyAsrAdapter(settings).prepare(lambda _: pytest.fail("Cache hit reported a download"))
    cache = tmp_path / "local" / "Sayso" / "cache" / "tinyasr" / "v1"
    assert {path.read_bytes() for path in cache.glob("*/*")} == set(FILES.values())


def test_bundled_helper_and_selected_models_work_without_manifest_override(tmp_path, monkeypatch):
    monkeypatch.delenv("SAYSO_TINYASR_MANIFEST", raising=False)
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "local"))
    monkeypatch.setattr(tinyasr_assets, "helper_platform", lambda: "windows-x86_64")
    helper = tmp_path / "bundled.exe"
    helper.write_bytes(FILES["/helper"])
    monkeypatch.setattr(tinyasr_assets, "bundled_helper", lambda: helper)
    requests = []
    with serve_assets(FILES, requests) as base:
        def entry(name):
            data = FILES[name]
            return DownloadPin(base + name, hashlib.sha256(data).hexdigest(), len(data))
        monkeypatch.setattr(tinyasr_assets, "validate_url", lambda *_: None)
        monkeypatch.setattr(tinyasr_assets, "MANIFEST", TinyManifest(
            1, {}, {"en-ru-uk": entry("/pack")}, entry("/vad"),
        ))
        asr = TinyAsrAdapter(TinyAsrConfig("en-ru-uk", "en", 5))
        asr.prepare()
    assert requests == ["/pack", "/vad"]
    assert {path.read_bytes() for path in (tmp_path / "local").rglob("*") if path.is_file()} == {
        FILES["/pack"], FILES["/vad"],
    }
    assert asr.assets.resolve(lambda *_: None, lambda: None)[0] == helper


@pytest.mark.parametrize(("data", "message"), [
    (b"x" * len(FILES["/helper"]), "SHA-256 checksum mismatch"),
    (b"partial", "download is incomplete"),
    (None, "artifact is missing"),
])
def test_failed_download_never_publishes_or_launches(manifest, tmp_path, monkeypatch, data, message):
    requests = []
    monkeypatch.setattr(adapters.subprocess, "Popen", lambda *a, **k: pytest.fail("Unverified helper"))
    with serve_assets({} if data is None else {"/helper": data}, requests) as base:
        manifest(base)
        asr = TinyAsrAdapter(TinyAsrConfig("en-ru-uk", "en", 5))
        with pytest.raises(WorkError, match=message):
            asr.transcribe(tmp_path / "audio.wav", Event())
    assert requests == ["/helper"]
    assert not any(path.is_file() for path in (tmp_path / "local").rglob("*"))


def test_damaged_cached_helper_cannot_run_offline(manifest, tmp_path, monkeypatch):
    with serve_assets(FILES, []) as base:
        manifest(base)
        asr = TinyAsrAdapter(TinyAsrConfig("en-ru-uk", "en", 5))
        asr.prepare()
    helper, = (tmp_path / "local").rglob("sayso-tinyasr.exe")
    helper.write_bytes(b"x" * len(FILES["/helper"]))
    monkeypatch.setattr(adapters.subprocess, "Popen", lambda *a, **k: pytest.fail("Unverified helper"))
    with pytest.raises(WorkError, match="No verified cached"):
        asr.transcribe(tmp_path / "audio.wav", Event())
    assert not list((tmp_path / "local").rglob("*.part"))


def test_missing_bundled_helper_and_unsupported_platform(monkeypatch, tmp_path):
    monkeypatch.delenv("SAYSO_TINYASR_MANIFEST", raising=False)
    asr = TinyAsrAdapter(TinyAsrConfig("en-ru-uk", "en", 5))
    monkeypatch.setattr(tinyasr_assets.platform, "machine", lambda: "unsupported")
    with pytest.raises(WorkError, match="unsupported"):
        asr.prepare()
    monkeypatch.setattr(tinyasr_assets, "helper_platform", lambda: "windows-x86_64")
    monkeypatch.setattr(tinyasr_assets, "bundled_helper", lambda: tmp_path / "missing.exe")
    with pytest.raises(WorkError, match="helper is missing"):
        asr.prepare()


@pytest.mark.parametrize("mode", ["unicode", "silence", "timeout", "cancel", "error"])
def test_tinyasr_helper_subprocess(manifest, tmp_path, monkeypatch, mode):
    manifest()
    asr = TinyAsrAdapter(TinyAsrConfig("en-ru-uk", "uk", 0.1 if mode == "timeout" else 5))
    asr.prepare()
    audio = tmp_path / "isolated job" / "audio.wav"
    audio.parent.mkdir()
    audio.touch()
    cancel = Event()
    processes = []
    popen = subprocess.Popen

    def launch(argv, **kwargs):
        assert Path(argv[0]).read_bytes() == FILES["/helper"]
        assert Path(argv[2]).read_bytes() == FILES["/pack"]
        assert Path(argv[4]).read_bytes() == FILES["/vad"]
        assert argv[1::2] == ["--model", "--vad", "--language", "--audio"]
        assert argv[6:] == ["uk", "--audio", str(audio)]
        assert kwargs["cwd"] == audio.parent
        assert kwargs["shell"] is False and kwargs["stderr"] == subprocess.DEVNULL
        if sys.platform == "win32":
            assert kwargs["creationflags"] == subprocess.CREATE_NO_WINDOW
        code = {
            "unicode": "import sys; sys.stdout.buffer.write('Привіт!'.encode())",
            "silence": "pass",
            "timeout": "import time; time.sleep(10)",
            "cancel": "import time; time.sleep(10)",
            "error": "import sys; sys.stderr.write('private payload'); sys.exit(2)",
        }[mode]
        process = popen([sys.executable, "-X", "utf8", "-c", code], **kwargs)
        processes.append(process)
        if mode == "cancel":
            cancel.set()
        return process

    monkeypatch.setattr(adapters.subprocess, "Popen", launch)
    if mode == "cancel":
        with pytest.raises(Cancelled):
            asr.transcribe(audio, cancel)
    elif mode in ("timeout", "error"):
        message = "TinyASR timed out" if mode == "timeout" else "TinyASR exited with code 2"
        with pytest.raises(WorkError, match=message) as error:
            asr.transcribe(audio, cancel)
        assert "private payload" not in str(error.value)
    else:
        assert asr.transcribe(audio, cancel) == ("Привіт!" if mode == "unicode" else "")
    assert len(processes) == 1 and processes[0].returncode is not None
