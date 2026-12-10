# Third-party notices (Dhara Desktop)

## Microsoft Visual C++ Redistributable (app-local)

Dhara Desktop bundles unmodified Visual C++ 2015–2022 (VC143) runtime DLLs next to the
bundled PostgreSQL binaries (`resources/win-x64/pgsql/bin`) so `initdb` / `postgres` can
start on PCs that do not have the system-wide Visual C++ Redistributable installed and
cannot run `vc_redist.x64.exe` (no administrator rights).

- Source: Visual Studio `VC\Redist\MSVC\…\x64\Microsoft.VC143.CRT`, or the official
  Visual C++ Redistributable package (`https://aka.ms/vs/17/release/vc_redist.x64.exe`),
  copied by `scripts/fetch-win-deps.ps1`
- Files are redistributed **unmodified** as part of this application (Microsoft-supported
  app-local deployment)
- License: Microsoft Software License Terms for Visual Studio / Visual C++ Redistributable
  (distribution limited to licensed Visual Studio / Build Tools users on the build machine)
- Docs: https://learn.microsoft.com/en-us/cpp/windows/redistributing-visual-cpp-files  
  https://learn.microsoft.com/en-us/visualstudio/releases/2022/redistribution

These DLLs are updated when Dhara Desktop is rebuilt with a newer CRT; they are not
serviced by Windows Update while they live in the application folder.

## Ollama

Ollama is an optional local LLM runtime bundled for Windows (standalone CLI zip).

- Source: https://github.com/ollama/ollama
- Website: https://ollama.com
- License: MIT (see the upstream repository `LICENSE`)
- Artifact: `ollama-windows-amd64.zip` from GitHub Releases (pinned by `scripts/fetch-ollama.ps1`)

Dhara may start the bundled `ollama serve` when you opt into a local model in Settings.
Model weights such as `gemma3:1b` are **not** redistributed with the installer; they are
downloaded on first use via Ollama’s pull API into `%LOCALAPPDATA%\Dhara\ollama`.
Builds with `-SkipOllama` omit the runtime.

## google/embeddinggemma-300m

EmbeddingGemma is provided by Google and distributed under the **Gemma** license terms.

- Source: https://huggingface.co/google/embeddinggemma-300m
- License: Gemma (see `resources/licenses/gemma-terms-of-use.txt` and
  `resources/licenses/gemma-prohibited-use-policy.txt`)
- Access is gated on Hugging Face: builders must accept the license and use an `HF_TOKEN` when running `prepare-backend.ps1`.

Dhara Desktop bundles model weights under `resources/win-x64/models/embeddinggemma-300m/` for offline NCO occupation matching. Builds with `-SkipEmbeddings` omit this model.

### Required notice (verbatim from Gemma Terms)

Gemma is provided under and subject to the Gemma Terms of Use found at gemma.ai/resources/terms

Full terms and prohibited-use policy are shipped under `resources/licenses/`. Online references:

- https://ai.google.dev/gemma/terms
- https://ai.google.dev/gemma/prohibited_use_policy
