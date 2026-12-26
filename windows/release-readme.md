<div align="center">
  <img src="assets/sayso.png" width="112" alt="Sayso logo">
  <h1>Sayso</h1>
  <p><strong>Speak. Review. Paste.</strong></p>
  <p>Local dictation for Windows, ready wherever you type.</p>
  <p><a href="https://github.com/OmniMento/Sayso/releases/latest"><strong>Download for Windows</strong></a> · <a href="https://github.com/OmniMento/Sayso/releases">Release notes</a></p>
</div>

## Get started

1. Open the [latest release](https://github.com/OmniMento/Sayso/releases/latest) and run **Sayso-Setup.exe**. It installs to `%LOCALAPPDATA%\Programs\Sayso` for your Windows account without requiring admin rights.
2. Launch **Sayso** from Start. On first launch it downloads the Whisper model and then stays in the background. No WSL or Docker is required.
3. Press **Alt+Y** to record and again to stop. A purple border shows when the microphone is recording. Press **Ctrl+Y** to abort.
4. In the review, use **Ctrl+A → Ctrl+C → Esc** to copy the text and return to your previous app. Paste when you're ready.

## Settings and updates

- Settings live in `%LOCALAPPDATA%\Sayso\config.toml`. Restart Sayso after editing. The model cache stays beside the config.
- Click the notification-area icon to open Sayso. Closing the main window sends it back to the background. To exit, right-click the icon and choose **Quit Sayso**.
- Right-click **Sayso** in the Windows notification area (check the **^** hidden-icons menu) to see the Whisper model. Its entry is greyed out after the model unloads to free memory. The model loads again when you next dictate.
- Transcription runs locally. Text cleanup is optional and off by default. If a configured cleanup service is unavailable, Sayso shows the original transcript in an orange review.
- Open Sayso from the notification area to check for updates. When an update is available, click **Update** to see download progress. Sayso restarts to finish installing.
- Check **Automatically update Sayso** on the main screen to download updates silently and install them the next time Sayso starts. This is off by default.
- If you're using `v0.0.4` or earlier, install **Sayso-Setup.exe** from the [latest release](https://github.com/OmniMento/Sayso/releases/latest) once to reconnect updates.

## Configuration reference

Edit `%LOCALAPPDATA%\Sayso\config.toml` and restart Sayso. This example
uses the default microphone and local Whisper on the CPU. Cleanup is off
so you can use the example before configuring a cleanup server.

```toml
[hotkeys]
enabled = true
start = "Alt+Y"
stop = "Alt+Y"                   # Use a different chord for a separate stop shortcut.
abort = "Ctrl+Y"                 # Must differ from start and stop.
# toggle = "Alt+Y"               # Older setting: used for start and stop if they are omitted.

[audio]
# device = 1                     # Example microphone index; or use a device name such as "USB Microphone".
max_duration_seconds = 120

[asr]
provider = "faster_whisper"
model = "large-v3-turbo"         # A faster-whisper model name or Hugging Face repository ID.
device = "cpu"                   # Or "cuda" with the required NVIDIA libraries.
language = "auto"                # Or a language code, such as "en" or "de".
cache_dir = "models"             # Relative to config.toml. Omit to use the Hugging Face cache.
idle_timeout_seconds = 600       # Seconds before unloading Whisper (0–86400); 0 keeps it loaded.

[cleanup]
enabled = false
provider = "openai"
endpoint = "http://127.0.0.1:1234/v1/chat/completions"
model = "your-cleanup-model-id"
allow_remote = false
auth_mode = "none"               # "none", "bearer" (Authorization), or "api-key".
auth_env = "SAYSO_API_KEY"        # Environment variable name; never put a key in this file.
timeout_seconds = 30
temperature = 0.0
system_prompt = "Clean up the dictation. Preserve its language and meaning. Return only the edited text."
# system_prompt_file = "cleanup-prompt.txt" # UTF-8 file relative to config.toml; use instead of system_prompt.
user_prefix = ""                 # Optional prefix sent on a separate line before the transcript.
```

To enable cleanup, set `enabled = true` under `[cleanup]` and replace the
dummy model ID with the one your server reports. If it requires
authentication, select the matching `auth_mode` and set the environment
variable named by `auth_env` before launching Sayso. For a remote server,
use its full HTTPS endpoint (for example,
`https://cleanup.example.com/v1/chat/completions`) and set
`allow_remote = true`. The cleanup endpoint receives the transcript text,
not the audio.

### Alternative: existing Whisper CLI installation

If you already use `whisper.cpp`, replace the entire `[asr]` section with
this example and substitute your executable and model paths. The built-in
`faster_whisper` provider above needs no separate installation of `whisper.cpp`.

```toml
[asr]
provider = "whisper_cli"
argv = ['C:\path\to\whisper-cli.exe', '-m', 'C:\path\to\ggml-base.bin', '-l', 'auto', '-f', '{audio}', '-otxt', '-of', '{output_dir}/transcript']
timeout_seconds = 180
transcript_source = "file"
transcript_file = "transcript.txt"
```

`{audio}` and `{output_dir}` are filled in by Sayso for each recording.
If your CLI writes only the UTF-8 transcript to standard output, use
`transcript_source = "stdout"`, omit `transcript_file`, and adjust `argv`
to match. Use only one `[asr]` section.
