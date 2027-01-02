<div align="center">
  <img src="assets/sayso.png" alt="Sayso logo" width="112">
  <h1>Sayso</h1>
  <p><strong>Speak. Review. Paste.</strong></p>
  <p>Local dictation with optional text cleanup and keyboard-first review.</p>
  <p><a href="https://github.com/OmniMento/Sayso/releases">Windows downloads</a> · <a href="#development-install">Development install</a> · <a href="#publishing-a-windows-release">Publishing</a> · <a href="#code-signing-policy">Code signing policy</a></p>
</div>

Sayso stays in the background until you dictate, then opens an editable
review. It copies text only when you ask and never pastes for you.

| Shortcut | Action |
| --- | --- |
| **Alt+Y** | Start or stop recording |
| **Ctrl+Y** | Abort |
| **Ctrl+A → Ctrl+C → Esc** | Copy the review and return to the previous app |

The [Sayso assets](assets/) include the logo as SVG and PNG, a
[GitHub social preview](assets/github-social.png), and a
[Windows and installer icon](assets/sayso.ico).

## Development install

From this folder, use Python 3.14 with Tkinter. GitHub Actions uses the same
version from `.python-version`. On Debian/Ubuntu,
install `python3-tk`, `python3-venv`, and `libportaudio2` with your package
manager. On macOS, the python.org distribution includes Tk; on Windows, keep
the Python installer's Tcl/Tk option enabled. The `sounddevice` wheels
include PortAudio on Windows and macOS.

**Windows (PowerShell)**

```powershell
py -3.14 --version
py -3.14 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
Copy-Item config.example.toml config.toml
```

**macOS / Linux**

```sh
python3.14 --version
python3.14 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
cp config.example.toml config.toml
```

Set `[cleanup].enabled = false` for a first run using the raw transcript, or
configure a cleanup server. Start the app:

```powershell
.\.venv\Scripts\python.exe -m voice_input --config config.toml
```

```sh
.venv/bin/python -m voice_input --config config.toml
```

The default config path is `config.toml` in the launch directory. For the
multilingual preset, copy `config.qwen.example.toml` to `config.toml` instead.
For source development on Windows, run
`.\.venv\Scripts\python.exe .\tools\prepare-whisper.py` once to obtain the
pinned executable. On macOS or Linux, configure the existing `whisper_cli`
provider with your own executable.

### Local Windows executable build

Extract the whole `Sayso` folder to a location you plan to keep and open
`Sayso.exe`. There is no installer. To build it from this checkout:

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements-build.txt
powershell -ExecutionPolicy RemoteSigned -File .\build-windows.ps1
.\dist\Sayso\Sayso.exe
```

On first launch, Sayso copies its [Windows example](windows/config.example.toml)
to `%LOCALAPPDATA%\Sayso\config.toml` if the file is missing. Cleanup is off by
default. Edit that file to choose your Whisper model and configure a cleanup
backend, then restart Sayso. Replacing the executable does not replace the
config. To keep settings from an older build, copy your existing `config.toml`
to this location before first launch, or pass `--config` to use it for a
specific launch. Automatic sign-in launches use the per-user config.
Use **Open config** in the main window or tray menu to edit the current
launch's settings by section. **Save & restart** saves and restarts Sayso
automatically. The ASR provider and model lists contain
the bundled, verified options. Cleanup model IDs are entered manually because
they depend on the separate server. If the settings are invalid, Sayso opens the main
window with the error and keeps recording disabled; fix the file and save or click **Restart**.
Restarting during dictation or review asks for confirmation because the current
dictation and any review edits will be discarded.

The first launch registers **Sayso** under **Task Manager → Startup apps**
for the current user, without admin rights. Use that page to disable or
re-enable it. If you move the portable folder, launch Sayso once in the new
location to update its automatic entry. Look for **Sayso** in the Windows
notification area (check the **^** hidden-icons menu). Sayso starts there
without showing its main window; click the icon to open it. If the tray icon
is unavailable, the main window opens instead.
Closing the main window sends Sayso back to the background. Right-click the icon
and choose **Quit Sayso** to exit. The app also appears under
**Processes → Sayso** (check **Background processes** when its window is hidden)
and **Details → Sayso.exe**. The raw build above isn't managed by the updater.

## Publishing a Windows release

This repository builds the app and publishes the installer and notes to
[GitHub Releases](https://github.com/OmniMento/Sayso/releases).

### Code signing policy

For signed Windows releases: Free code signing provided by
[SignPath.io](https://about.signpath.io), certificate by
[SignPath Foundation](https://signpath.org).

- Committer, reviewer, and signing approver: the
  [repository owner](https://github.com/OmniMento).
- Privacy: Sayso transcribes microphone recordings locally. It checks for
  updates on GitHub and downloads the configured Whisper model from
  Hugging Face if it is missing. Optional text cleanup is off by default;
  when enabled, Sayso sends transcript text to the configured cleanup
  endpoint. Remote cleanup requires explicit opt-in. The
  [GitHub](https://docs.github.com/en/site-policy/privacy-policies/github-general-privacy-statement)
  and [Hugging Face](https://huggingface.co/privacy) privacy policies apply
  to their respective services.

### GitHub setup (once)

1. Go to **Settings → Environments** and create
   `public-release`. Under **Deployment branches and tags**, allow only the
   `main` branch. The workflow uses its built-in GitHub token to publish.
2. In **Settings → Rules → Rulesets**, create an active branch ruleset for
   `main`. Enable **Require a pull request before merging** and leave the
   bypass list empty, so direct pushes are blocked for admins too. For a
   solo repo you can leave required approvals at zero. Require both
   **Code Test** and **Test Build**, and block force pushes and branch deletion.
3. Under **Issues → Labels**, the repo should have `release:minor`
   and `release:major`. These labels can be reused across PRs.

### Enable Windows signing

1. [Apply to SignPath Foundation](https://signpath.org/apply) with the
   public repository and a published Windows installer. Review the
   [Foundation terms](https://signpath.org/terms), including MFA and manual
   approval. Wait for the Foundation to approve Sayso and provide a signing
   certificate.
2. In SignPath, link project `sayso` to `OmniMento/Sayso` using its
   [GitHub.com trusted build system](https://docs.signpath.io/trusted-build-systems/github).
   Configure `release-signing` to use the Foundation certificate. Enable
   **Verify origin**, allow only `main`, and require manual approval.
   Assign the maintainer as approver and use a separate submitter API token
   for the release workflow.
   Add artifact configurations `sayso-app` and `sayso-setup` using the
   [corresponding XML files](.github/signpath).
3. In GitHub's `public-release` environment, add the variable
   `SIGNPATH_ORGANIZATION_ID` and the secret `SIGNPATH_API_TOKEN`. Once
   those are set, add `SIGNPATH_ENABLED` with value `true` to enable signing.
   Until enabled, public releases remain unsigned.
4. Run **Windows release** from `main`. In SignPath, review and approve
   two requests for the same run: `sayso-app` before packaging and
   `sayso-setup` after packaging. The workflow waits up to an hour for each
   approval. Releases with signing enabled fail instead of publishing if
   signing or signature verification fails. PR and preview builds remain
   unsigned.

SignPath signs the Sayso application and the public installer wrapper. The
embedded Velopack installer and other upstream binaries retain their
upstream signing status.

### Build and publish

- Open a PR targeting `main`. Each push runs the full suite in **Code Test**.
  After it passes, the separate **Test Build** job verifies
  that Sayso packages successfully by building a temporary unsigned
   installer. Find it under **Artifacts** on the workflow run.
- Ordinary merges wait for the nightly **Windows release** at 02:00
  Europe/Berlin. It builds `main` with all changes merged by then and publishes
  one patch release (for example, `v1.4.7` → `v1.4.8`). If `main` is still at
  the commit used for the latest published release, it skips the build and
  leaves the version unchanged.
- To publish as soon as a PR merges, add `release:minor` or `release:major`
  in the PR sidebar before merging. From `v1.4.7`, those labels give `v1.5.0`
  and `v2.0.0`, respectively. Applying both labels fails the check.
- The first patch in this repository is `v0.0.5`, continuing the existing
  version sequence. Each release uploads `Sayso-Setup.exe`, the Velopack feed,
  and the full update package to a draft before publishing it.
- To run a private test build manually, use **Actions → Windows preview →
  Run workflow** on `main`. To choose a public version and write release notes, use
  **Actions → Windows release → Run workflow** on `main` and enable
  **publish**. If publishing fails,
  use **Re-run failed jobs** on that run to resume its draft. If a newer
  version has already shipped, release from current `main` instead.
  If you edit release notes, keep the `sayso-release-source`
  and `sayso-release-run` comments so the workflow can recognize the release.

When you open Sayso from the tray, the main window checks for updates. If a
newer version is available, click **Update** to see the download progress and
restart into the new version. Check **Automatically update Sayso** to download
updates silently at launch and install them the next time Sayso starts. The
checkbox saves `[updates].automatic` in `config.toml` and defaults to off.
An unavailable release feed does not stop the app from starting.

The updater downloads from the official GitHub repository over HTTPS and
checks the package against the release feed. Authenticode signing covers
the Windows executables; it does not sign the release feed itself.
Install the latest `Sayso-Setup.exe` once if you're using `v0.0.4` or earlier.
Settings and model weights stay in
`%LOCALAPPDATA%\Sayso`.

## Speech recognition and microphone

Sayso defaults to bundled [whisper.cpp](https://github.com/ggml-org/whisper.cpp)
on Windows x64. The app opens immediately, without model weights. The first
recording request downloads the selected model and a small Silero voice-activity
model with progress, and starts recording
automatically when setup finishes. The verified cache works offline afterwards.
Each transcription runs a separate CPU-only process and releases its model memory
when it exits.

```toml
[asr]
provider = "whisper_cpp"
model = "large-v3-turbo"
language = "auto"
timeout_seconds = 180
```

`language = "auto"` detects the spoken language; set a language code such
as `"en"` to fix it. The pinned model choices are `tiny`, `tiny.en`, `base`,
`base.en`, `small`, `small.en`, `medium`, `large-v3`, `large-v3-turbo`, and
`large-v3-turbo-q5_0`. The default is about 1.62 GB; the quantized turbo model
is about 574 MB. Cache defaults to `%LOCALAPPDATA%\Sayso\cache\whisper`;
set `cache_dir = "models"` to store it beside the config instead. Model files
are verified by size and SHA-256 when first used by the app. Recordings are
not cached.

Older CPU `faster_whisper` configurations using one of these model names still
work without editing, but download new whisper.cpp weights; old weights are not
compatible. CUDA configurations and custom Hub repositories require editing
the config. GPU acceleration is not included in this Windows build.

The app removes the temporary WAV and any job output on completion, abort,
and orderly shutdown. A crash or forced termination can leave temporary job
files behind. The app keeps the reviewed text in memory and doesn't save a
transcript history.

### Existing Whisper CLI configurations

The `whisper_cli` provider remains available for an existing
[whisper.cpp](https://github.com/ggml-org/whisper.cpp) installation:

```toml
[asr]
provider = "whisper_cli"
argv = ["whisper-cli", "-m", "./models/ggml-base.en.bin", "-l", "en", "-f", "{audio}", "-otxt", "-of", "{output_dir}/transcript"]
timeout_seconds = 180
transcript_source = "file"
transcript_file = "transcript.txt"
```

The CLI runs directly with the given argument list and the config file's
directory as its working directory. Keep entries separate, including paths
with spaces. `{audio}` is the absolute path to a mono 16-bit, 16 kHz WAV;
`{output_dir}` is its per-job temporary directory. Use `{output_dir}` for
generated files. whisper.cpp appends `.txt` to the `-of` basename, and the
app reads that UTF-8 text file while discarding console output. For a CLI
whose stdout contains only UTF-8 transcript text, set
`transcript_source = "stdout"` and omit `transcript_file`.
Older configs with `argv` and no `provider` still select `whisper_cli`.
Install the executable and model yourself; Sayso does not download them.

### TinyASR experiment (Windows x64)

The Windows app bundles the TinyASR helper, but not the model or VAD. The
helper contains the TinyASR Rust library and Sayso's WAV-reading, model/VAD
loading, and transcription wrapper; it runs as a separate process. Select
`tinyasr` with [the example config](config.tinyasr.example.toml) or the config
window. Choose one of these model packs and one of its language codes:

| Model | Language codes |
| --- | --- |
| `en-ru-uk` | `en`, `ru`, `uk` |
| `en-es-it-pt` | `en`, `es`, `it`, `pt` |
| `fr-de` | `fr`, `de` |
| `pl-cs-sk` | `pl`, `cs`, `sk` |
| `nl-sv-no-da-is-af` | `nl`, `sv`, `no`, `da`, `is`, `af` |
| `hu-fi-et` | `hu`, `fi`, `et` |
| `ro-sq` | `ro`, `sq` |

TinyASR needs one explicit language; `auto` is not supported. Sayso
uses the bundled helper and downloads only the selected pack and Silero VAD on the
first recording request. It verifies their size
and SHA-256 before publishing them to
`%LOCALAPPDATA%\Sayso\cache\tinyasr\v1` and checks cached bytes before each job.
After setup, the verified cache works offline. Each
dictation runs a separate helper process. The Windows bundle includes license
files for TinyASR and the helper's Rust dependencies.

For source development, build the helper from the repository root in PowerShell, with the development Python
environment above, Rust stable (MSVC x64), and Visual Studio C++ Build
Tools with a Windows SDK. The first Cargo fetch of the pinned upstream
Git repository can be large because upstream tracks model files there:

```powershell
Push-Location tools/sayso-tinyasr
cargo test --locked
cargo build --release --locked
Pop-Location

$python = ".\.venv\Scripts\python.exe"
$dev = Join-Path $env:TEMP "sayso-tinyasr-dev"
New-Item -ItemType Directory -Force $dev | Out-Null
$env:SAYSO_TINYASR_MANIFEST = Join-Path $dev "assets.json"
& $python .\tools\sayso-tinyasr\local-manifest.py --output $env:SAYSO_TINYASR_MANIFEST
$config = Join-Path $dev "config.toml"
Copy-Item .\config.tinyasr.example.toml $config
```

The manifest script hashes the release helper you built. It uses the
checked-in model and VAD pins; add `--assets-dir C:\path\to\assets` to use
local copies of those files. Missing files still download from Hugging Face,
and local files are checked against the published pins. Set
`SAYSO_TINYASR_MANIFEST` only to manifests you trust: the helper hash in an
override identifies the executable you authorize Sayso to run.

To run the helper directly before launching Sayso, populate the verified
cache and point it at a short, non-private mono 16 kHz PCM16 WAV:

```powershell
$helper, $model, $vad = & $python -c "from voice_input.asr_assets.tinyasr import TinyAsrAssets; print(*TinyAsrAssets.for_model('en-ru-uk').resolve(lambda *_: None, lambda: None), sep='\n')"
$wav = "C:\path\to\sample.wav"
& $helper --model $model --vad $vad --language en --audio $wav
& $python -m voice_input --config $config
```

You can instead launch Sayso directly and let setup download the pinned files
when you first request a recording. The helper also accepts raw `.tzf` and
`.onnx` files when invoked directly. `build-windows.ps1` bundles the release
helper and builds it from the locked dependencies; model weights are not bundled.

### Microphone

To list audio devices, run `.\.venv\Scripts\python.exe -m sounddevice`
(Windows) or `.venv/bin/python -m sounddevice` (macOS/Linux). Set
`[audio].device` to an input device index or name, or omit it for the
system default. Choose a device that accepts 16 kHz mono input.
`max_duration_seconds` is configurable; hitting the limit stops and
processes the captured audio.

## Cleanup providers

Sayso connects to a separately installed server using OpenAI-compatible Chat
Completions. Select a provider under **Open config → Cleanup**, enable cleanup,
enter the model ID served by that provider, and provide a system prompt or
prompt file. Sayso does not install or discover cleanup models. Start the
server and load or pull the model separately.

| Provider | Default full endpoint |
| --- | --- |
| [`lm_studio`](https://lmstudio.ai/docs/developer/openai-api) | `http://127.0.0.1:1234/v1/chat/completions` |
| [`ollama`](https://docs.ollama.com/api/openai-compatibility) | `http://127.0.0.1:11434/v1/chat/completions` |
| [`llama_cpp`](https://github.com/ggml-org/llama.cpp/blob/master/tools/server/README.md) | `http://127.0.0.1:8080/v1/chat/completions` |
| [`vllm`](https://docs.vllm.ai/en/v0.22.0/serving/online_serving/openai_compatible_server/) | `http://127.0.0.1:8000/v1/chat/completions` |
| `custom` | Starts with the LM Studio URL; enter your own full Chat Completions URL. |

Every endpoint is editable: change its hostname or IP, port and path to match
your server. When editing TOML directly, an explicit `endpoint` overrides the
provider default; update or remove it when changing providers. A non-loopback
address requires the explicit **Allow remote
endpoint** setting, including a server on your LAN. Remote endpoints receive
the transcript; use HTTPS for remote servers and credentials. Authentication,
temperature, timeout, prompts and model ID are configurable for every provider.
Changing provider in the editor starts with a fresh connection and clears the
previous model, credentials and remote permission; switching back before saving
restores that provider's draft.

`custom` supports services implementing the OpenAI Chat Completions request and
response format; it does not translate arbitrary native APIs. Existing
`provider = "openai"` configs continue to work unchanged: `openai` is the
legacy generic OpenAI-compatible provider and retains its LM Studio default
endpoint, not the OpenAI cloud endpoint. Use `custom` and the appropriate URL
for other compatible services.

### LM Studio example

1. Import or download your cleanup model in LM Studio and load it. Start
   the local server in the **Developer** tab on port `1234`, bound to
   loopback. Select `lm_studio` or keep the existing `openai` preset.
2. Set `[cleanup].enabled = true` and use the model ID reported by
   `curl http://127.0.0.1:1234/v1/models` (`curl.exe` in PowerShell). If
   LM Studio requires a token, set `auth_mode = "bearer"` and
    choose a credential source as described below.
3. Choose the preset:
   - [`config.example.toml`](config.example.toml) uses [S1-mini by
     Superwhisper](https://huggingface.co/superwhisper/s1-mini-GGUF),
     an **English-only** model. It uses the model card's exact system prompt
     and control line, with temperature `0`.
   - [`config.qwen.example.toml`](config.qwen.example.toml) uses
     **Qwen2.5-3B-Instruct** for multilingual cleanup, with a prompt that
     preserves the source language. It pairs with multilingual Whisper
     weights and `-l auto`.

**Verify the S1-mini template.** Disable thinking/reasoning in the server's
model or prompt-template settings and verify the **API request's** rendered
template. In LM Studio, run `lms log stream --source model --filter input`
in a separate terminal while running the sample below. Use only the sample
text because server-side logs can display prompts. The model input should
end its assistant prefix with
`<|im_start|>assistant\n<think>\n\n</think>\n\n` (shown with escaped newlines).
The response should contain only the cleaned text. If the prefix is wrong,
adjust the model's server-side template or use a runtime with explicit
template control. For example, with a local GGUF, llama.cpp's `llama-server`
accepts `-m s1-mini-q4_k_m.gguf --jinja --chat-template-kwargs '{"enable_thinking":false}' --temp 0`
(then change `endpoint` to its listening port). The app doesn't send a
server-specific thinking flag.

### Endpoint and authentication

The shared Chat Completions adapter sends the system prompt as a system message and the
transcript as a user message. A nonempty `user_prefix` is put on a separate
line before the transcript. Use either `system_prompt` or
`system_prompt_file`; relative prompt file paths start at the config
directory and the file must be UTF-8. `endpoint` is the full HTTP(S) URL,
including any query string. The client connects directly, with redirects
disabled. Non-loopback URLs require `allow_remote = true`. Only text goes
to the cleanup server. The app does not log transcripts, credentials, or
provider response bodies. Aborting cleanup cancels the local HTTP request;
the server may continue inference.

For Azure OpenAI's **deployment-scoped** Chat Completions API, replace your
`[cleanup]` table with the following example. Use the resource name in the
host, the deployment name in the path (and in `model`), and a supported API
version in the `api-version` query parameter. The example uses
`AZURE_OPENAI_API_KEY` from the environment. No Azure SDK is required.

```toml
[cleanup]
enabled = true
provider = "custom"
model = "my-deployment"
endpoint = "https://my-resource.openai.azure.com/openai/deployments/my-deployment/chat/completions?api-version=2024-10-21"
auth_mode = "api-key"
auth_env = "AZURE_OPENAI_API_KEY"
allow_remote = true
timeout_seconds = 60
temperature = 0
system_prompt = "Clean up the dictated text. Preserve its language and meaning. Return only the edited text."
```

Use `none` for a server without authentication, `bearer` for an
`Authorization: Bearer` header, or `api-key` for an `api-key` header.
For either authenticated mode, set `auth_env` to the name of an environment
variable containing the key, or set `auth_key` to the key directly. If both are
set, a nonempty `auth_key` takes precedence. A direct key is stored in plain
text; keep that config private.

## Shortcuts and desktop behavior

- Sayso runs one desktop instance per Windows sign-in session, or per user on
  macOS and Linux. A second launch exits quietly, even with a different config.
  The `cleanup` command can run independently.
- The app starts in the background when global shortcuts are available.
  A purple border around the primary screen shows when recording is active.
  It disappears when you stop, abort, or hit the recording time limit.
- By default, **Alt+Y** starts or stops recording and **Ctrl+Y** aborts.
  Set `[hotkeys].start`, `[hotkeys].stop`, and `[hotkeys].abort` in `config.toml`,
  then restart Sayso. Use the same chord for `start` and `stop` if you want one
  toggle. An existing `toggle` setting still supplies either chord you leave out.
  Hold the modifier(s) before pressing the letter; holding the letter doesn't
  retrigger the shortcut. Recording shortcuts are ignored
  in review. If global shortcuts are disabled or unavailable, a control
  window provides **Record**, **Stop**, and **Abort**. The chords use
  `Ctrl`, `Alt`, `Shift`, or `Cmd` (Windows/Super
  on other platforms) and one letter `A`–`Z`. Use left Alt on keyboards
  with an AltGr key. Other applications continue to receive these keys.
- When a recording stops, the progress dialog shows **Transcribing audio to text…**,
  then **Cleaning up the text…** if cleanup runs. The same window becomes the
  editable review once the text is ready. On Windows it stays centered on the
  monitor that held the active window when recording stopped. **Abort**, **Esc**,
  or closing the progress dialog cancels the job.
- The review takes keyboard focus when it opens. Press **Ctrl+A** then
  **Ctrl+C** (**Cmd+A**, **Cmd+C** on macOS) to copy all the text, or use
  **Copy to clipboard**. You can also edit or copy just a selection.
  **Close**, **Esc**, or the window manager close button dismisses the review.
  On Windows, closing the focused review restores focus to the previous app.
  Selecting text doesn't claim the X11 primary selection.
- If cleanup is enabled but fails, the original Whisper transcript opens
  in a light orange review titled **Sayso — Review dictation (not cleaned up)**.
- **Windows:** allow microphone access for desktop apps under **Settings →
  Privacy & security → Microphone**. Check hotkeys from another app in the
  same interactive desktop session.
- **macOS:** grant the launching terminal or Python process **Microphone**
  and **Input Monitoring** permissions under **System Settings → Privacy
  & Security**. Depending on macOS and how Python is launched, the listener
  can also require **Accessibility**. Restart the launcher after granting
  access.
- **Linux:** check input device access and routing in your desktop's sound
  settings. Global shortcuts use X11. On Wayland the app uses the control
  buttons; monitoring only XWayland apps would not provide session-wide
  hotkeys. Your desktop needs a display usable by Tk.
- The app owns the clipboard after Copy so closing the review
  doesn't release it. On X11, copied text may disappear on **app exit**
  unless a clipboard manager saves it. Clipboard persistence after exit
  depends on the desktop; verify it if your workflow relies on it.

## Smoke test and automated tests

With LM Studio running and configured for S1-mini, run either command
below. The result should read `I need to send the report by Thursday.`
This command reads UTF-8 on stdin and writes UTF-8 on stdout without
adding a newline or initializing the desktop. With cleanup disabled it
passes the input through unchanged.

```powershell
'so um i need to like send the the report by uh friday no wait make that thursday' | .\.venv\Scripts\python.exe -m voice_input --config config.toml cleanup
```

```sh
printf '%s' 'so um i need to like send the the report by uh friday no wait make that thursday' | .venv/bin/python -m voice_input --config config.toml cleanup
```

For a desktop smoke test, copy a marker in another app. Launch Sayso
and verify that it starts without a window. Record with Alt+Y while another
app has focus. Check that the purple border appears during recording and
disappears as soon as you stop. Check that the text appears for review and
the old clipboard survives closing the first result. Edit a second result,
copy a selection with Ctrl+C (Cmd+C on macOS), then click **Copy to clipboard**
and close the review. Paste manually into the other app and verify the full
edited text. Try Ctrl+Y during recording and processing, and try a short
recording limit to check automatic stop. These checks need a real desktop,
microphone, and your Whisper setup.

Run the headless suite (no microphone, display, model, or service needed):

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
.\.venv\Scripts\python.exe -m pytest -q
```

```sh
.venv/bin/python -m pip install -r requirements-dev.txt
.venv/bin/python -m pytest -q
```
