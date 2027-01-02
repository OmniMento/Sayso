import asyncio
from dataclasses import replace
import json
from pathlib import Path
from threading import Event
from types import SimpleNamespace
import sys
import wave

import httpx
import pytest

from voice_input import adapters
from voice_input.adapters import (
    Cancelled, OpenAICleanup, WhisperCliAdapter, WorkError, record_wav,
)
from voice_input.config import Audio, WhisperCliConfig, load_config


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


@pytest.mark.parametrize("source", ["auth_env", "auth_key"])
def test_s1_prompt_and_query_are_sent_as_chat_messages(monkeypatch, source):
    settings = load_config(ROOT / "config.example.toml").cleanup
    expected_prompt = (
        "You are a text normalizer for speech-to-text transcripts. The input begins with a "
        "control line specifying the styling, structure, and context settings; clean the "
        "transcript to match those settings and output only the cleaned text."
    )

    async def reply(request):
        assert request.url.query == b"api-version=2024-10-21"
        assert request.headers["api-key"] == "test-placeholder"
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

    monkeypatch.setenv("TEST_API_KEY", "test-placeholder")
    credentials = {source: "TEST_API_KEY" if source == "auth_env" else "test-placeholder"}
    settings = replace(
        settings, auth_mode="api-key", **credentials,
        endpoint=settings.endpoint.copy_with(query=b"api-version=2024-10-21"),
    )
    assert asyncio.run(OpenAICleanup(settings, httpx.MockTransport(reply)).clean("my\ntext")) == ""


@pytest.mark.parametrize(("provider", "url"), [
    ("lm_studio", "http://127.0.0.1:1234/v1/chat/completions"),
    ("ollama", "http://127.0.0.1:11434/v1/chat/completions"),
    ("llama_cpp", "http://127.0.0.1:8080/v1/chat/completions"),
    ("vllm", "http://127.0.0.1:8000/v1/chat/completions"),
    ("custom", "https://cleanup.example.test/chat?version=1"),
])
def test_cleanup_presets_send_compatible_chat_requests(tmp_path, provider, url):
    path = tmp_path / "config.toml"
    extra = f'endpoint = "{url}"\nallow_remote = true\n' if provider == "custom" else ""
    path.write_text(f'[cleanup]\nprovider = "{provider}"\nmodel = "my-model"\n'
                    f'system_prompt = "Clean."\n{extra}', encoding="utf-8")
    settings = load_config(path).cleanup

    def reply(request):
        assert str(request.url) == url
        assert request.method == "POST" and "Authorization" not in request.headers
        assert json.loads(request.content) == {
            "model": "my-model", "temperature": 0,
            "messages": [
                {"role": "system", "content": "Clean."},
                {"role": "user", "content": "Raw text."},
            ],
        }
        return httpx.Response(200, json={"choices": [{"message": {"content": "Clean text."},
                                                       "finish_reason": "stop"}]})

    assert asyncio.run(OpenAICleanup(settings, httpx.MockTransport(reply)).clean("Raw text.")) == "Clean text."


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


@pytest.mark.parametrize(("payload", "message"), [
    ({}, "invalid chat-completions"),
    ({"choices": []}, "invalid chat-completions"),
    ({"choices": [{"message": {}}]}, "invalid chat-completions"),
    ({"choices": [{"message": {"content": None}}]}, "no text content"),
    ({"choices": [{"message": {"content": ["unsupported"]}}]}, "no text content"),
    ({"choices": [{"message": {"content": ""}, "finish_reason": "length"}]}, "complete result"),
])
def test_cleanup_validates_external_chat_response(payload, message):
    settings = load_config(ROOT / "config.qwen.example.toml").cleanup
    transport = httpx.MockTransport(lambda _request: httpx.Response(200, json=payload))
    with pytest.raises(WorkError, match=message):
        asyncio.run(OpenAICleanup(settings, transport).clean("test transcript"))
