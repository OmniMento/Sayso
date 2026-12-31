import asyncio
from dataclasses import replace
import hashlib
import json
from pathlib import Path
from threading import Event
from types import SimpleNamespace
import sys
import wave
from weakref import ref

import httpx
import pytest

from voice_input import adapters
from voice_input.adapters import (
    Cancelled, FasterWhisperAdapter, OpenAICleanup, WhisperCliAdapter, WorkError, record_wav,
)
from voice_input.config import Audio, FasterWhisperConfig, WhisperCliConfig, load_config


ROOT = Path(__file__).resolve().parents[1]


def test_audio_limit_caps_frames_and_closes_stream(tmp_path, monkeypatch):
    closed = Event()

    class Stream:
        active = True
        read_available = 4_000

        def __init__(self, **options):
            assert options == dict(samplerate=16_000, channels=1, dtype="int16", device=3)

        def __enter__(self):
            return self

        def __exit__(self, *_):
            closed.set()

        def read(self, frames):
            return b"\x00\x01" * frames, False

    monkeypatch.setitem(sys.modules, "sounddevice", SimpleNamespace(
        RawInputStream=Stream, PortAudioError=RuntimeError,
    ))
    path = tmp_path / "audio.wav"
    assert record_wav(Audio(3, 0.1), path, Event(), Event())
    assert closed.is_set()
    with wave.open(str(path), "rb") as wav:
        assert (wav.getnchannels(), wav.getsampwidth(), wav.getframerate()) == (1, 2, 16_000)
        assert wav.getnframes() == 1600


@pytest.mark.parametrize("file_mode", [False, True])
def test_asr_argv_config_relative_paths_and_transcript(tmp_path, monkeypatch, file_mode):
    for module in ("faster_whisper", "huggingface_hub"):
        monkeypatch.setitem(sys.modules, module, None)
    monkeypatch.setenv("SAYSO_TINYASR_MANIFEST", str(tmp_path / "missing.json"))
    job_dir = tmp_path / "job with spaces"
    job_dir.mkdir()
    audio = job_dir / "audio.wav"
    audio.touch()
    runner = tmp_path / "fake asr.py"
    runner.write_text(
        "import sys\n"
        "from pathlib import Path\n"
        "assert Path(sys.argv[1]).is_file()\n"
        "payload = 'Ligne un\\nLigne deux\\n'.encode('utf-8')\n"
        "if sys.argv[2] == 'file':\n"
        "    print('progress log on stdout')\n"
        "    Path(sys.argv[3], 'out.txt').write_bytes(payload)\n"
        "else:\n"
        "    sys.stdout.buffer.write(payload)\n",
        encoding="utf-8",
    )
    mode = "file" if file_mode else "stdout"
    settings = WhisperCliConfig((sys.executable, "./fake asr.py", "{audio}", mode, "{output_dir}"),
                                tmp_path, 3, Path("out.txt") if file_mode else None)
    assert WhisperCliAdapter(settings).transcribe(audio, Event()) == "Ligne un\nLigne deux\n"


@pytest.mark.parametrize("abort", [True, False])
def test_whisper_cancel_or_timeout_kills_and_reaps(tmp_path, monkeypatch, abort):
    cancel = Event()
    calls = []

    class Process:
        returncode = None

        def __enter__(self):
            if abort:
                cancel.set()
            return self

        def __exit__(self, *_):
            calls.append("close")

        def poll(self):
            return self.returncode

        def kill(self):
            calls.append("kill")
            self.returncode = 1

        def wait(self):
            calls.append("wait")

    monkeypatch.setattr(adapters.subprocess, "Popen", lambda *args, **kwargs: Process())
    settings = WhisperCliConfig((sys.executable, "{audio}"), tmp_path, 0.01, None)
    with pytest.raises(Cancelled if abort else WorkError):
        WhisperCliAdapter(settings).transcribe(tmp_path / "audio.wav", cancel)
    assert calls == ["kill", "wait", "close"]


WHISPER_FILES = {
    "config.json": b"{}",
    "model.bin": b"complete weights",
    "tokenizer.json": b"{}",
    "vocabulary.json": b"[]",
}


def cache_whisper_tree(folder):
    from huggingface_hub._tree_cache import TreeCacheEntry, write_tree_cache
    from huggingface_hub.utils.sha import git_hash

    write_tree_cache(str(folder.parent.parent), folder.name, {
        name: TreeCacheEntry(
            len(data), git_hash(data),
            lfs_sha256=hashlib.sha256(data).hexdigest() if name == "model.bin" else None,
        )
        for name, data in WHISPER_FILES.items()
    })


@pytest.mark.parametrize("cache", ["missing", "incomplete", "complete", "legacy", "missing_after_idle"])
def test_faster_whisper_reuses_model_until_idle_then_reloads_from_cache(tmp_path, monkeypatch, cache):
    import faster_whisper
    import huggingface_hub
    from huggingface_hub.errors import LocalEntryNotFoundError

    monkeypatch.setenv("SAYSO_TINYASR_MANIFEST", str(tmp_path / "missing.json"))
    folder = tmp_path / "models--mobiuslabsgmbh--faster-whisper-large-v3-turbo" / "snapshots" / ("a" * 40)
    if cache != "missing":
        folder.mkdir(parents=True)
    if cache in ("complete", "legacy", "missing_after_idle"):
        for name, data in WHISPER_FILES.items():
            (folder / name).write_bytes(data)
    if cache in ("complete", "missing_after_idle"):
        cache_whisper_tree(folder)
    lookups = []
    loads = []
    now = 0.0
    monkeypatch.setattr(adapters, "monotonic", lambda: now)

    def download(model, *, cache_dir, local_files_only):
        assert model == "large-v3-turbo"
        assert cache_dir == str(tmp_path)
        assert local_files_only
        lookups.append("cache")
        if not folder.is_dir():
            raise LocalEntryNotFoundError("not cached")
        return str(folder)

    def snapshot(repo_id, *, cache_dir, tqdm_class, allow_patterns, force_download, revision):
        assert repo_id == "mobiuslabsgmbh/faster-whisper-large-v3-turbo"
        assert cache_dir == str(tmp_path)
        assert set(adapters.WHISPER_REQUIRED_FILES).issubset(allow_patterns)
        assert not force_download
        assert revision is None
        lookups.append("download")
        with (
            tqdm_class(desc="Downloading bytes", unit="B", total=100) as transfer,
            tqdm_class(desc="Reconstructing (incomplete total...)", unit="B", total=300) as progress,
        ):
            transfer.update(100)
            transfer.refresh()
            progress.update(100)
            progress.refresh()
        folder.mkdir(parents=True, exist_ok=True)
        for name, data in WHISPER_FILES.items():
            if not (folder / name).exists():
                (folder / name).write_bytes(data)
        cache_whisper_tree(folder)
        return str(folder)

    class Model:
        def __init__(self, path, **options):
            assert path == str(folder)
            loads.append(options)

        def transcribe(self, path, **options):
            assert options == {"language": None, "vad_filter": True}
            return iter([SimpleNamespace(text=f" {Path(path).stem}.")]), None

    monkeypatch.setattr(faster_whisper, "WhisperModel", Model)
    monkeypatch.setattr(faster_whisper, "download_model", download)
    monkeypatch.setattr(huggingface_hub, "snapshot_download", snapshot)
    whisper = FasterWhisperAdapter(
        FasterWhisperConfig("large-v3-turbo", "cpu", None, tmp_path, idle_timeout_seconds=20),
    )
    assert whisper.model_status is adapters.ModelStatus.NOT_LOADED
    stages = []
    whisper.prepare(stages.append)
    assert whisper.model_status is adapters.ModelStatus.LOADED
    initial_model = ref(whisper.model)
    for name in ("First", "Second"):
        now += 19
        whisper.unload_if_idle()
        assert initial_model() is not None
        assert whisper.transcribe(tmp_path / f"{name}.wav", Event()) == f"{name}."
    initially_cached = cache in ("complete", "missing_after_idle")
    initial_lookups = ["cache"] if initially_cached else ["cache", "download"]
    assert lookups == initial_lookups
    if initially_cached:
        assert not stages
    else:
        progress = adapters.ModelSetupProgress
        stage = adapters.ModelSetupStage
        assert stages[0] == progress(stage.DOWNLOADING)
        assert progress(stage.DOWNLOADING, 100, 300) in stages
        assert all(update.total_bytes in (None, 300) for update in stages)
        assert stages[-1] == progress(stage.LOADING)
    assert loads == [dict(device="cpu", local_files_only=True, compute_type="int8")]

    now += 20
    whisper.unload_if_idle()
    assert initial_model() is None
    assert whisper.model_status is adapters.ModelStatus.UNLOADED
    if cache == "missing_after_idle":
        for name in WHISPER_FILES:
            (folder / name).unlink()
        folder.rmdir()
    assert whisper.transcribe(tmp_path / "Third.wav", Event()) == "Third."
    assert whisper.model_status is adapters.ModelStatus.LOADED
    assert len(loads) == 2
    assert lookups == initial_lookups + (["cache", "download"] if cache == "missing_after_idle" else ["cache"])


def test_faster_whisper_does_not_evict_when_timeout_is_disabled(monkeypatch):
    whisper = FasterWhisperAdapter(FasterWhisperConfig("small", "cpu", None, idle_timeout_seconds=0))
    model = whisper.model = object()
    monkeypatch.setattr(adapters, "monotonic", lambda: 86401)
    whisper.unload_if_idle()
    assert whisper.model is model


@pytest.mark.parametrize("cache", ["truncated", "missing_and_truncated", "repair_fails", "same_size_after_idle"])
def test_faster_whisper_repairs_damaged_snapshot_before_loading(tmp_path, monkeypatch, cache):
    import faster_whisper
    import huggingface_hub
    from huggingface_hub.errors import IncompleteSnapshotError

    folder = tmp_path / "models--mobiuslabsgmbh--faster-whisper-large-v3-turbo" / "snapshots" / ("a" * 40)
    folder.mkdir(parents=True)
    cache_whisper_tree(folder)
    for name, data in WHISPER_FILES.items():
        (folder / name).write_bytes(data)
    tokenizer = folder / "tokenizer.json"
    if cache == "missing_and_truncated":
        tokenizer.unlink()
    weights = folder / "model.bin"
    complete_weights = WHISPER_FILES["model.bin"]
    if cache != "same_size_after_idle":
        weights.write_bytes(complete_weights[:4])
    downloads = []
    loads = []
    now = 0.0
    monkeypatch.setattr(adapters, "monotonic", lambda: now)

    def lookup(model, *, cache_dir, local_files_only):
        assert local_files_only
        if not tokenizer.is_file():
            raise IncompleteSnapshotError("snapshot incomplete", str(folder))
        return str(folder)

    def snapshot(repo_id, *, cache_dir, tqdm_class, allow_patterns, force_download, revision):
        downloads.append(force_download)
        if force_download:
            assert revision == folder.name
            assert allow_patterns == ("model.bin",)
            if cache != "repair_fails":
                weights.write_bytes(complete_weights)
        else:
            assert revision is None
            tokenizer.write_bytes(WHISPER_FILES["tokenizer.json"])
        return str(folder)

    def load_model(path, **options):
        assert Path(path) == folder
        assert {name: (folder / name).read_bytes() for name in WHISPER_FILES} == WHISPER_FILES
        loads.append(path)
        return object()

    monkeypatch.setattr(faster_whisper, "download_model", lookup)
    monkeypatch.setattr(faster_whisper, "WhisperModel", load_model)
    monkeypatch.setattr(huggingface_hub, "snapshot_download", snapshot)
    whisper = FasterWhisperAdapter(FasterWhisperConfig("large-v3-turbo", "cpu", None, tmp_path))
    if cache == "same_size_after_idle":
        whisper.prepare()
        assert len(loads) == 1 and not downloads
        weights.write_bytes(b"!" * len(complete_weights))
        now += 600
        whisper.unload_if_idle()
        assert whisper.model is None

    stages = []
    if cache != "repair_fails":
        whisper.prepare(stages.append)
        assert whisper.model is not None
        assert [progress.stage for progress in stages] == [
            adapters.ModelSetupStage.DOWNLOADING, adapters.ModelSetupStage.LOADING,
        ]
    else:
        with pytest.raises(WorkError, match="incomplete"):
            whisper.prepare()
        assert whisper.model is None
        assert not loads
    assert downloads == ([False, True] if cache == "missing_and_truncated" else [True])


def test_s1_prompt_and_query_are_sent_as_chat_messages(monkeypatch):
    settings = load_config(ROOT / "config.example.toml").cleanup
    expected_prompt = (
        "You are a text normalizer for speech-to-text transcripts. The input begins with a "
        "control line specifying the styling, structure, and context settings; clean the "
        "transcript to match those settings and output only the cleaned text."
    )

    async def reply(request):
        assert request.url.query == b"api-version=2024-10-21"
        assert request.headers["api-key"] == "env-placeholder"
        assert "Authorization" not in request.headers
        assert json.loads(request.content) == {
            "model": "s1-mini",
            "temperature": 0,
            "messages": [
                {"role": "system", "content": expected_prompt},
                {"role": "user", "content":
                    "[Styling: semi-formal] [Structure: prose] [Context: general]\nmy\ntext"},
            ],
        }
        return httpx.Response(200, json={"choices": [{"message": {"content": ""}}]})

    monkeypatch.setenv("TEST_API_KEY", "env-placeholder")
    settings = replace(
        settings, auth_mode="api-key", auth_env="TEST_API_KEY",
        endpoint=settings.endpoint.copy_with(query=b"api-version=2024-10-21"),
    )
    assert asyncio.run(OpenAICleanup(settings, httpx.MockTransport(reply)).clean("my\ntext")) == ""


def test_redirect_is_not_followed_or_reported_with_body(monkeypatch):
    settings = load_config(ROOT / "config.qwen.example.toml").cleanup
    monkeypatch.setenv("TEST_API_KEY", "env-placeholder")
    settings = replace(settings, auth_mode="bearer", auth_env="TEST_API_KEY")

    async def redirect(request):
        assert request.url.host == "127.0.0.1"
        assert request.headers["Authorization"] == "Bearer env-placeholder"
        assert json.loads(request.content)["messages"][1]["content"] == "Text to clean."
        return httpx.Response(307, headers={"Location": "https://outside.example/"},
                              text="private redirect body")

    with pytest.raises(WorkError, match="HTTP 307") as error:
        asyncio.run(OpenAICleanup(settings, httpx.MockTransport(redirect)).clean("Text to clean."))
    assert "private redirect body" not in str(error.value)
