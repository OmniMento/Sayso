"""Audio capture, transcription and text-only HTTP boundaries."""

import asyncio
from contextlib import nullcontext
from dataclasses import dataclass
from enum import Enum, auto
import hashlib
import os
from pathlib import Path
import re
import shutil
from stat import S_ISREG
import subprocess
from tempfile import TemporaryFile
from threading import Event
from time import monotonic
from typing import Callable, Protocol, runtime_checkable
import wave

import httpx

from .config import AsrConfig, Audio, Cleanup, FasterWhisperConfig, TinyAsrConfig, WhisperCliConfig
from .tinyasr_assets import AssetError, TinyAsrAssets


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


class ModelSetupStage(Enum):
    DOWNLOADING = auto()
    LOADING = auto()


class ModelStatus(Enum):
    NOT_LOADED = auto()
    LOADED = auto()
    UNLOADED = auto()


@dataclass(frozen=True)
class ModelSetupProgress:
    stage: ModelSetupStage
    downloaded_bytes: int = 0
    total_bytes: int | None = None
    asset_name: str | None = None


SetupReporter = Callable[[ModelSetupProgress], None]


@runtime_checkable
class PreparableAsr(AsrAdapter, Protocol):
    @property
    def display_name(self) -> str: ...
    @property
    def model_name(self) -> str: ...
    def prepare(self, report_setup: SetupReporter | None = None) -> None: ...


@runtime_checkable
class IdleUnloadAsr(PreparableAsr, Protocol):
    @property
    def model_status(self) -> ModelStatus: ...
    @property
    def idle_unload_enabled(self) -> bool: ...
    def unload_if_idle(self) -> None: ...


WHISPER_REQUIRED_FILES = ("config.json", "model.bin", "tokenizer.json")
WHISPER_DOWNLOAD_PATTERNS = (*WHISPER_REQUIRED_FILES, "preprocessor_config.json", "vocabulary.*")


def check_whisper_snapshot(folder: Path) -> tuple[bool, tuple[str, ...]]:
    """Return whether files or metadata are missing, and which files are damaged."""
    from huggingface_hub._tree_cache import read_tree_cache
    from huggingface_hub.utils import filter_repo_objects

    # The public cached-tree API in Hub 2.8 omits LFS checksums, including model.bin's.
    files = read_tree_cache(str(folder.parent.parent), folder.name)
    if files is None:
        return True, ()

    missing = not all(name in files for name in WHISPER_REQUIRED_FILES)
    damaged = []
    for name in filter_repo_objects(files, allow_patterns=WHISPER_DOWNLOAD_PATTERNS):
        if any(separator in name for separator in ("/", "\\", ":")):
            continue
        path = folder / name
        expected = files[name]
        try:
            info = path.stat()
            if not S_ISREG(info.st_mode) or info.st_size == 0 or info.st_size != expected.size:
                damaged.append(name)
                continue
            checksum = expected.lfs_sha256 or expected.blob_id
            digest = hashlib.new("sha256" if len(checksum) == 64 else "sha1")
            if expected.lfs_sha256 is None:
                digest.update(f"blob {info.st_size}\0".encode("ascii"))
            with path.open("rb") as file:
                actual = hashlib.file_digest(file, lambda: digest).hexdigest()
        except FileNotFoundError:
            missing = True
            continue
        if actual != checksum:
            damaged.append(name)
    return missing, tuple(damaged)


def download_whisper_snapshot(
    repo_id: str, cache_dir: str | None, report: Callable[[ModelSetupProgress], None] | None,
    *, revision: str | None = None, damaged: tuple[str, ...] = (),
) -> Path:
    from faster_whisper.utils import disabled_tqdm
    from huggingface_hub import snapshot_download
    from tqdm import tqdm

    with open(os.devnull, "w") as output:
        class DownloadProgress(tqdm):
            def __init__(self, *args, **kwargs):
                kwargs.update(file=output, miniters=1, leave=False)
                super().__init__(*args, **kwargs)

            def display(self, msg=None, pos=None):
                # The Hub also emits file counts and Xet network bytes, whose total
                # can differ from the model size. Use the aggregate bytes written.
                if (
                    report is not None and msg is None and self.unit == "B" and self.total
                    and self.desc.startswith("Reconstruct")
                ):
                    report(ModelSetupProgress(
                        ModelSetupStage.DOWNLOADING, int(self.n), int(self.total),
                    ))

        return Path(snapshot_download(
            repo_id, cache_dir=cache_dir, revision=revision, force_download=bool(damaged),
            tqdm_class=DownloadProgress if report is not None else disabled_tqdm,
            allow_patterns=damaged or WHISPER_DOWNLOAD_PATTERNS,
        ))


class FasterWhisperAdapter:
    """Load, use, and release the model on the desktop's single job worker."""

    display_name = "Faster Whisper"

    def __init__(self, settings: FasterWhisperConfig):
        self.settings = settings
        self.model_name = settings.model
        self.idle_unload_enabled = bool(settings.idle_timeout_seconds)
        self.model = None
        self.model_status = ModelStatus.NOT_LOADED
        self._last_used = 0.0

    def prepare(self, report_setup: SetupReporter | None = None) -> None:
        if self.model is not None:
            return
        try:
            from faster_whisper import WhisperModel, download_model
            from faster_whisper.utils import _MODELS
            from huggingface_hub.constants import HF_HUB_CACHE
            from huggingface_hub.errors import HfHubHTTPError, IncompleteSnapshotError, LocalEntryNotFoundError
            from huggingface_hub.file_download import repo_folder_name
        except (ImportError, OSError):
            raise WorkError("Cannot import faster-whisper. Install requirements.txt "
                            "and check the native runtime libraries.") from None

        cache_dir = str(self.settings.cache_dir) if self.settings.cache_dir is not None else None
        repo_id = _MODELS.get(self.settings.model, self.settings.model)
        try:
            try:
                folder = Path(download_model(
                    self.settings.model, cache_dir=cache_dir, local_files_only=True,
                ))
            except IncompleteSnapshotError as exc:
                folder = Path(exc.snapshot_path)
            except LocalEntryNotFoundError:
                folder = None

            cache_root = Path(cache_dir or HF_HUB_CACHE).expanduser().resolve()
            snapshots = cache_root / repo_folder_name(repo_id=repo_id, repo_type="model") / "snapshots"
            if folder is not None and (
                folder.parent != snapshots or not re.fullmatch(r"[0-9a-f]{40}", folder.name)
            ):
                folder = None
            if folder is not None and not folder.is_dir():
                folder.unlink(missing_ok=True)
                folder = None
            missing, damaged = check_whisper_snapshot(folder) if folder is not None else (True, ())
            if missing or damaged:
                if report_setup is not None:
                    report_setup(ModelSetupProgress(ModelSetupStage.DOWNLOADING))
                if missing:
                    folder = download_whisper_snapshot(repo_id, cache_dir, report_setup)
                    missing, damaged = check_whisper_snapshot(folder)
                if damaged:
                    assert folder is not None
                    for name in damaged:
                        path = folder / name
                        # Let the Hub replace regular files atomically; clear invalid pointers first.
                        if path.is_symlink():
                            path.unlink(missing_ok=True)
                        elif path.is_dir():
                            path.rmdir()
                    folder = download_whisper_snapshot(
                        repo_id, cache_dir, report_setup, revision=folder.name, damaged=damaged,
                    )
                    missing, damaged = check_whisper_snapshot(folder)
                if missing or damaged:
                    raise WorkError("The Whisper model download is incomplete or could not be verified. "
                                    "Check internet access, cache space, and [asr].model, then try again.")
                if report_setup is not None:
                    report_setup(ModelSetupProgress(ModelSetupStage.LOADING))
        except (HfHubHTTPError, OSError, ValueError):
            raise WorkError("Cannot download the Whisper model. Check [asr].model, "
                            "internet access, and space in the Hugging Face cache.") from None

        device = self.settings.device
        assert folder is not None
        try:
            self.model = WhisperModel(
                str(folder), device=device, local_files_only=True,
                compute_type="int8_float16" if device == "cuda" else "int8",
            )
        except (OSError, RuntimeError, ValueError):
            raise WorkError(self.failure_message("load")) from None
        self._last_used = monotonic()
        self.model_status = ModelStatus.LOADED

    def unload_if_idle(self) -> None:
        timeout = self.settings.idle_timeout_seconds
        if self.model is not None and timeout and monotonic() - self._last_used >= timeout:
            self.model = None
            self.model_status = ModelStatus.UNLOADED

    def transcribe(self, audio: Path, cancel: Event) -> str:
        check_cancelled(cancel)
        self.prepare()
        check_cancelled(cancel)
        assert self.model is not None
        try:
            segments, _ = self.model.transcribe(
                str(audio), language=self.settings.language, vad_filter=True,
            )
            text = []
            for segment in segments:
                check_cancelled(cancel)
                text.append(segment.text)
            check_cancelled(cancel)
            return "".join(text).strip()
        except (OSError, RuntimeError, ValueError):
            raise WorkError(self.failure_message("run")) from None
        finally:
            self._last_used = monotonic()

    def failure_message(self, operation: str) -> str:
        if self.settings.device == "cuda":
            return (f"Cannot {operation} Whisper on the GPU. Check the CUDA libraries and free "
                    'VRAM, or set [asr].device = "cpu".')
        return f"Cannot {operation} Whisper. Check the model, language and available memory."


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

    def prepare(self, report_setup: SetupReporter | None = None) -> None:
        self._resolve_assets(report_setup, Event())

    def transcribe(self, audio: Path, cancel: Event) -> str:
        helper, model, vad = self._resolve_assets(None, cancel)
        return transcribe_subprocess(
            [str(helper), "--model", str(model), "--vad", str(vad),
             "--language", self.settings.language, "--audio", str(audio.absolute())],
            audio, cancel, cwd=audio.parent, timeout=self.settings.timeout_seconds,
            engine=self.display_name, advice="Check the audio, model pack and helper compatibility.",
        )


def make_asr_adapter(settings: AsrConfig) -> AsrAdapter:
    if isinstance(settings, FasterWhisperConfig):
        return FasterWhisperAdapter(settings)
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
            choice = response.json()["choices"][0]
            content = choice["message"]["content"]
            finish_reason = choice.get("finish_reason")
        except (ValueError, KeyError, TypeError, IndexError):
            raise WorkError("Cleanup returned an invalid chat-completions response.") from None
        if finish_reason in ("length", "content_filter"):
            raise WorkError(f"Cleanup did not return a complete result ({finish_reason}).")
        if not isinstance(content, str):
            raise WorkError("Cleanup returned no text content. Check the model and chat template.")
        return content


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
