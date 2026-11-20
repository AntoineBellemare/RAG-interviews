# Interview Explorer

A web application for exploring interview transcripts. It runs entirely on your computer. The language models run on your own GPU, and the interviews stay on the machine.

You upload transcripts, check who speaks, and then ask questions. Answers cite the exact passages they come from, and every quote is checked against the transcripts. The app also keeps a lexicon of Lakota terms with all their spellings.

## Install

Users receive a zip built by `tools/make_release.py` and follow `Installation guide.html` inside it. They install with double-clicks only.

1. Extract the zip.
2. Double-click **Install Interview Explorer** (Windows) or **Install Interview Explorer.command** (macOS). It installs [uv](https://docs.astral.sh/uv/) (it manages Python) and [Ollama](https://ollama.com) (it runs the answer model) when they are missing, turns off Ollama's prompt cache in memory (see Troubleshooting), sets up Python (about 3 GB, mostly PyTorch) and adds a start shortcut.
3. The app opens on its **Setup** page. The page names the GPU, lists the models for it with the reason for each, checks the disk space, downloads what is missing with a progress bar, and tests every model.

Running the installer again is safe, since finished steps and downloads are reused.

### Models follow the hardware

Each model is set to Automatic until someone picks another in Settings or on the Setup page. Automatic follows the GPU (table below), so the same folder on another computer gets the models that suit that computer. Only hand-picked models are saved in `projects/settings.json`. The Ask page states which answer model is in use and why, and Settings warns when a hand-picked model is larger than the GPU memory, with a button that returns to the recommended one.

| Hardware | Answer model | Search models |
|---|---|---|
| NVIDIA GPU with 24 GB or more (desktop RTX 4090, 3090) | gemma4:26b, 18.7 GB | Qwen3-Embedding-0.6B and bge-reranker-v2-m3, 3.5 GB |
| NVIDIA GPU with 16 GB (laptop RTX 4090) | gemma4:12b, 8.0 GB | same |
| NVIDIA GPU with 8 to 12 GB | gemma4:e4b, 6.6 GB | same |
| Mac with Apple Silicon | by memory: about 70% of it serves as GPU memory | same |
| No supported GPU | gemma4:e4b, answers take minutes | Qwen3-Embedding-0.6B and a small reranker |

### Scripted installs

With any option, the installers set up the models in the console instead of the browser:

| Windows (`install.ps1`) | macOS and Linux (`install.sh`) | Effect |
|---|---|---|
| `-DryRun` | `--dry-run` | Shows the plan, changes nothing |
| `-Yes` | `--yes` | Answers yes to every question |
| `-Reset` | `--reset` | Returns every model to the recommendation for this hardware |
| `-AnswerModel gemma4:26b` | `--answer-model gemma4:26b` | Picks the answer model yourself |
| `-InConsole` | `--in-console` | Sets up the models in the console, with no other change |

### Building the release

```bash
cd frontend && npm run build && cd ..
uv run python tools/make_release.py     # writes release/Interview-Explorer-<version>.zip
```

The zip is built from a fixed list of files (code, `frontend/dist`, installers, examples, the guide with its screenshots inlined). `projects/`, `data/`, transcripts and the Python environment stay out, and the script checks this again before writing. The guide's source is `docs/installation-guide.html`.

## Use

Start the app with the shortcut. A window stays open while the app runs, and closing it stops the app. The app itself lives at http://127.0.0.1:8000 and only this computer can reach it. When another program holds port 8000, the app takes the next free port and the window shows the address.

1. **Library.** Create a project, drop the transcripts in, and check the speakers of each interview. Then build the search index, and optionally write passage context.
2. **Ask.** Ask a question and get an answer with numbered citations. "Sweep every interview" reads every interview in full, for questions about the whole corpus.
3. **Search.** Browse the matching passages directly.
4. **Lexicon.** Add Lakota terms with their spellings and glosses, find spelling variants, and read every occurrence in context.
5. **Settings.** See the hardware and the models, test them, or switch models.

Project data lives in `projects/`, one folder per project. Back up that folder to keep your work.

### Themes, in testing

Themes lets the model propose codes, then you review the codebook, apply it, and read the theme × interview heatmap. It stays off in this version while its long runs are tested against the memory limits of 32 GB computers. To turn it on, start the app with the environment variable `RAG_THEMES=1`. In PowerShell, run `$env:RAG_THEMES = "1"` and then `uv run python -m backend --open` in the app folder.

## Transcripts

WhisperX JSON with speaker diarization gives the best results (2 to 3 speakers). The app also reads `.srt`, `.vtt`, `.txt`, `.md`, `.docx` and `.html` files with `Speaker: text` lines and optional `[hh:mm:ss]` timestamps. HTML exports from [noScribe](https://github.com/kaixxx/noScribe) keep the time of every phrase, and overlapping speech marked with `//` goes to the person who said it.

To ask for help with a file that fails to import without sharing its words, `uv run python tools/shape_copy.py <file>` writes a copy to `data/redacted/` where every letter is x and every digit 0, keeping the layout. Read that copy before sending it to anyone. Giving Whisper's initial prompt the preferred spellings of frequent Lakota terms makes the transcripts more consistent. Details in [PLAN.md](PLAN.md#transcript-input).

To try the app first, `examples/` holds eight generated interviews and a script that loads them into a project ([examples/README.md](examples/README.md)).

## Troubleshooting

- **"Ollama is not running."** The start script launches Ollama. If answers still fail, start the Ollama app from the Start menu or Applications.
- **"The answer model did not fit in memory."** Close other programs and ask again. Large models also use memory on disk (the Windows page file), so keep 20 GB or more free on the system drive. On a 16 GB GPU, gemma4:12b loads faster and needs less memory than gemma4:26b. Ollama's model server also keeps copies of recent prompts in memory, about 1 GB each with gemma4:12b and up to 8 GB per model. The installers turn that off with `LLAMA_ARG_CACHE_RAM=0` (a user environment variable on Windows, a login item on macOS) and restart Ollama, and the app passes the same setting to an Ollama it starts itself. 32 GB of RAM is the practical minimum on Windows. When memory runs short, the app retries with a smaller context window, and when Ollama's model server stops midway through an answer, the app sends the request once more.
- **"The NVIDIA driver stopped answering."** The driver lost the GPU, which needs a restart of the computer. Until then the app keeps the models chosen for that GPU (the last GPU seen on this computer is kept in `projects/hardware.json`) and shows this note on every page.
- **A model fails its test, or Ollama lists it without its files.** Open Setup and press the download button again. The Setup page counts a listed model without its files as missing.
- **Not enough disk space.** The Setup page and the installers stop before downloading and name the drive. Free space there, or choose a smaller answer model.
- **Downloads stop halfway.** Press Try again on the Setup page. Downloads resume where they stopped.

## Development

```bash
uv sync                      # includes the test tools
uv run pytest
uv run uvicorn backend.api:app --reload
cd frontend && npm install && npm run dev   # live reloading at http://127.0.0.1:5173
cd frontend && npm run build                # updates frontend/dist, which ships with the project
```

The design and build phases are in [PLAN.md](PLAN.md).
