"""Audio capture, transcription and text-only HTTP boundaries."""

import asyncio
from contextlib import nullcontext
import os
from pathlib import Path
import re
import shutil
import subprocess
from tempfile import TemporaryFile
from threading import Event
from time import monotonic
from typing import Callable, Protocol, runtime_checkable
import wave

import httpx
from pydantic import ValidationError

from .config import AsrConfig, Audio, Cleanup, TinyAsrConfig, WhisperCliConfig, WhisperCppConfig
from .asr_assets.tinyasr import AssetError, TinyAsrAssets
from .asr_assets.whisper import WhisperAssetError, bundled_executable, resolve_model, resolve_vad
from .schemas.workflow import ModelSetupProgress, ModelSetupStage
from .schemas.external import ChatResponseInput


POLL_SECONDS = 0.05


class WorkError(Exception):
    """A diagnostic safe to show without exposing transcripts or credentials."""


class Cancelled(Exception):
    pass


def check_cancelled(cancel: Event) -> None:
    if cancel.is_set():
        raise Cancelled


def record_wav(settings: Audio, path: Path, stop: Event, cancel: Event) -> bool:
    """Record mono 16-bit PCM at 16 kHz; return whether any frames were captured."""
    try:
        import sounddevice as sd
    except (ImportError, OSError):
        raise WorkError("Audio is unavailable. Install sounddevice and PortAudio.") from None

    rate = 16_000
    remaining = int(rate * settings.max_duration_seconds)
    captured = 0
    try:
        check_cancelled(cancel)
        if stop.is_set():
            return False
        with wave.open(str(path), "wb") as wav:
            wav.setparams((1, 2, rate, 0, "NONE", "not compressed"))
            with sd.RawInputStream(
                samplerate=rate, channels=1, dtype="int16", device=settings.device,
            ) as stream:
                deadline = monotonic() + settings.max_duration_seconds
                while remaining and not stop.is_set():
                    check_cancelled(cancel)
                    time_left = deadline - monotonic()
                    if time_left <= 0:
                        break
                    if not stream.active:
                        raise WorkError("The microphone stream stopped unexpectedly.")
                    frames = min(stream.read_available, remaining, rate)
                    if not frames:
                        stop.wait(min(0.01, time_left))
                        continue
                    data, overflow = stream.read(frames)
                    if overflow:
                        raise WorkError("Microphone input overflowed. Try recording again.")
                    wav.writeframesraw(data)
                    captured += frames
                    remaining -= frames
    except (sd.PortAudioError, ValueError):
        raise WorkError("Cannot record 16 kHz mono audio. Check microphone permissions "
                        "and [audio].device.") from None
    except OSError:
        raise WorkError("Cannot write temporary audio. Check available disk space.") from None
    return captured > 0


class AsrAdapter(Protocol):
    def transcribe(self, audio: Path, cancel: Event) -> str: ...


def transcribe_subprocess(
    argv: list[str], audio: Path, cancel: Event, *, cwd: Path, timeout: float,
    engine: str, advice: str, transcript_file: Path | None = None,
) -> str:
    try:
        output = TemporaryFile(dir=audio.parent) if transcript_file is None else nullcontext(subprocess.DEVNULL)
        with output as stdout:
            check_cancelled(cancel)
            with subprocess.Popen(
                argv, cwd=cwd, stdin=subprocess.DEVNULL, stdout=stdout,
                stderr=subprocess.DEVNULL, shell=False,
                creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
            ) as process:
                try:
                    deadline = monotonic() + timeout
                    while process.poll() is None:
                        check_cancelled(cancel)
                        time_left = deadline - monotonic()
                        if time_left <= 0:
                            raise WorkError(f"{engine} timed out. Check [asr].timeout_seconds.")
                        cancel.wait(min(POLL_SECONDS, time_left))
                finally:
                    if process.poll() is None:
                        process.kill()
                    process.wait()
                check_cancelled(cancel)
                if process.returncode != 0:
                    raise WorkError(f"{engine} exited with code {process.returncode}. {advice}")

            try:
                if transcript_file is not None:
                    path = (audio.parent / transcript_file).resolve()
                    if not path.is_relative_to(audio.parent.resolve()) or not path.is_file():
                        raise WorkError(f"{engine} did not produce the configured [asr].transcript_file.")
                    return path.read_bytes().decode("utf-8")
                stdout.seek(0)
                return stdout.read().decode("utf-8")
            except (OSError, UnicodeError):
                raise WorkError(f"Could not read the {engine} transcript as UTF-8.") from None
    except OSError:
        raise WorkError(f"Could not run {engine}. {advice}") from None


class WhisperCliAdapter:
    def __init__(self, settings: WhisperCliConfig):
        self.settings = settings

    def transcribe(self, audio: Path, cancel: Event) -> str:
        settings = self.settings
        substitutions = {"{audio}": str(audio), "{output_dir}": str(audio.parent)}
        program, *args = (
            re.sub(r"\{audio\}|\{output_dir\}", lambda match: substitutions[match[0]], arg)
            for arg in settings.argv
        )
        if "/" in program or "\\" in program or Path(program).is_absolute():
            program = str(settings.cwd / program)
        executable = shutil.which(program)
        if not executable or (os.name == "nt" and Path(executable).suffix.lower() in {".bat", ".cmd"}):
            raise WorkError("Cannot find a Whisper CLI executable. Check [asr].argv and PATH.")
        return transcribe_subprocess(
            [str(Path(executable).absolute()), *args], audio, cancel,
            cwd=settings.cwd, timeout=settings.timeout_seconds, engine="Whisper CLI",
            advice="Check [asr].argv, executable permissions and the installed model.",
            transcript_file=settings.transcript_file,
        )


SetupReporter = Callable[[ModelSetupProgress], None]


@runtime_checkable
class PreparableAsr(AsrAdapter, Protocol):
    @property
    def display_name(self) -> str: ...
    @property
    def model_name(self) -> str: ...
    def prepare(self, report_setup: SetupReporter | None = None, cancel: Event | None = None) -> None: ...


class WhisperCppAdapter:
    display_name = "whisper.cpp"

    def __init__(self, settings: WhisperCppConfig):
        self.settings = settings
        self.model_name = settings.model
        self.model: Path | None = None
        self.vad: Path | None = None
        self.executable: Path | None = None

    def _prepare(self, report_setup: SetupReporter | None, cancel: Event) -> None:
        def report(name: str, received: int, total: int) -> None:
            if report_setup is not None:
                report_setup(ModelSetupProgress(ModelSetupStage.DOWNLOADING, received, total, name))

        try:
            check_cancelled(cancel)
            self.executable = bundled_executable()
            if self.model is None or not self.model.is_file():
                self.model = resolve_model(
                    self.model_name, self.settings.cache_dir, report, lambda: check_cancelled(cancel),
                )
            if self.vad is None or not self.vad.is_file():
                self.vad = resolve_vad(self.settings.cache_dir, report, lambda: check_cancelled(cancel))
        except WhisperAssetError as exc:
            raise WorkError(str(exc)) from None

    def prepare(self, report_setup: SetupReporter | None = None, cancel: Event | None = None) -> None:
        self._prepare(report_setup, cancel if cancel is not None else Event())

    def transcribe(self, audio: Path, cancel: Event) -> str:
        self._prepare(None, cancel)
        assert self.executable is not None and self.model is not None and self.vad is not None
        return transcribe_subprocess(
            [str(self.executable), "-m", str(self.model), "-l", self.settings.language,
             "-f", str(audio.absolute()), "-otxt", "-of", str(audio.parent / "transcript"),
             "-ng", "--vad", "-vm", str(self.vad)],
            audio, cancel, cwd=audio.parent, timeout=self.settings.timeout_seconds,
            engine=self.display_name, advice="Check the model, language and available memory.",
            transcript_file=Path("transcript.txt"),
        ).strip()


class TinyAsrAdapter:
    display_name = "TinyASR"

    def __init__(self, settings: TinyAsrConfig):
        self.settings = settings
        self.model_name = settings.model
        self.assets: TinyAsrAssets | None = None

    def _resolve_assets(
        self, report_setup: SetupReporter | None, cancel: Event,
    ) -> tuple[Path, Path, Path]:
        def report(name: str, received: int, total: int) -> None:
            if report_setup is not None:
                report_setup(ModelSetupProgress(ModelSetupStage.DOWNLOADING, received, total, name))

        try:
            check_cancelled(cancel)
            if self.assets is None:
                self.assets = TinyAsrAssets.for_model(self.model_name)
            return self.assets.resolve(report, lambda: check_cancelled(cancel))
        except AssetError as exc:
            raise WorkError(str(exc)) from None

    def prepare(self, report_setup: SetupReporter | None = None, cancel: Event | None = None) -> None:
        self._resolve_assets(report_setup, cancel if cancel is not None else Event())

    def transcribe(self, audio: Path, cancel: Event) -> str:
        helper, model, vad = self._resolve_assets(None, cancel)
        return transcribe_subprocess(
            [str(helper), "--model", str(model), "--vad", str(vad),
             "--language", self.settings.language, "--audio", str(audio.absolute())],
            audio, cancel, cwd=audio.parent, timeout=self.settings.timeout_seconds,
            engine=self.display_name, advice="Check the audio, model pack and helper compatibility.",
        )


def make_asr_adapter(settings: AsrConfig) -> AsrAdapter:
    if isinstance(settings, WhisperCppConfig):
        return WhisperCppAdapter(settings)
    if isinstance(settings, WhisperCliConfig):
        return WhisperCliAdapter(settings)
    if isinstance(settings, TinyAsrConfig):
        return TinyAsrAdapter(settings)
    raise TypeError("Unsupported ASR configuration")


class TextCleanup(Protocol):
    async def clean(self, transcript: str) -> str: ...


class OpenAICleanup:
    def __init__(self, settings: Cleanup, transport: httpx.AsyncBaseTransport | None = None):
        self.settings = settings
        self.transport = transport

    async def clean(self, transcript: str) -> str:
        settings = self.settings
        user_text = f"{settings.user_prefix}\n{transcript}" if settings.user_prefix else transcript
        try:
            async with asyncio.timeout(settings.timeout_seconds):
                async with httpx.AsyncClient(
                    transport=self.transport, timeout=settings.timeout_seconds,
                    follow_redirects=False, trust_env=False,
                ) as client:
                    response = await client.post(
                        settings.endpoint, headers=settings.auth_headers(),
                        json={
                            "model": settings.model,
                            "temperature": settings.temperature,
                            "messages": [
                                {"role": "system", "content": settings.system_prompt},
                                {"role": "user", "content": user_text},
                            ],
                        },
                    )
        except (TimeoutError, httpx.TimeoutException):
            raise WorkError("Cleanup timed out. Check the model and [cleanup].timeout_seconds.") from None
        except httpx.HTTPError:
            raise WorkError("Could not contact the cleanup server. Check that it is running "
                            "and [cleanup].endpoint is correct.") from None

        if not response.is_success:
            raise WorkError(f"Cleanup returned HTTP {response.status_code}. Check the endpoint, "
                            "model and authentication settings.")
        try:
            choice = ChatResponseInput.model_validate_json(response.content).choices[0]
        except ValidationError as exc:
            if any(
                error["loc"] == ("choices", 0, "message", "content") and error["type"] != "missing"
                for error in exc.errors(include_url=False, include_context=False, include_input=False)
            ):
                raise WorkError("Cleanup returned no text content. Check the model and chat template.") from None
            raise WorkError("Cleanup returned an invalid chat-completions response.") from None
        if choice.finish_reason in ("length", "content_filter"):
            raise WorkError(f"Cleanup did not return a complete result ({choice.finish_reason}).")
        if not isinstance(choice.message.content, str):
            raise WorkError("Cleanup returned no text content. Check the model and chat template.")
        return choice.message.content


async def clean_until_cancelled(cleaner: TextCleanup, transcript: str, cancel: Event) -> str:
    check_cancelled(cancel)
    request = asyncio.create_task(cleaner.clean(transcript))
    try:
        while not request.done():
            check_cancelled(cancel)
            await asyncio.wait({request}, timeout=POLL_SECONDS)
        check_cancelled(cancel)
        return request.result()
    finally:
        if not request.done():
            request.cancel()
        await asyncio.gather(request, return_exceptions=True)
