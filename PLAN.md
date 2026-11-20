# Lakota interviews RAG: plan

Status: approved 2026-11-14. Phases 0 to 3 built (projects, upload, speaker check, Reader, Settings, passages, Lakota spelling layer, lexicon, hybrid search with reranking, Search page, Ask page with planned retrieval, streamed cited answers, quote verification, question history, passage context headers, interview sweep, theme coding with codebook review and heatmap, concordance) and the phase 4 installer. The evaluation page was dropped (decision of 2026-11-15).

## Constraints and decisions

- **Fully local.** Every model runs on the user's own computer, on GPU when available. At runtime all traffic stays on the machine, between the browser, the application and the local model runtime. Model weights download once during installation.
- **Used by other people.** Each user installs the tool, opens the web interface, uploads transcripts and asks questions. All setup steps after installation happen in the interface.
- **Answering.** Planned retrieval (B) as the default Ask mode, interview sweep (D) as the thorough mode, codebook themes (E).
- **Packaging.** Native application with Ollama (P1).
- **First machine.** One computer with an RTX 4090. The development machine reports an RTX 4090 Laptop GPU with 16 GB (a desktop RTX 4090 has 24 GB), so model defaults follow the detected memory.
- **Transcripts.** English, produced by Whisper speech recognition, not yet transcribed. Format chosen below.
- **Search models run inside the app.** Embedding (Qwen/Qwen3-Embedding-0.6B) and reranking (BAAI/bge-reranker-v2-m3) run with sentence-transformers and PyTorch, from the local Hugging Face cache. Ollama serves the answer model only. Ollama has no rerank endpoint, and this split let phase 1 run on models already cached on the development machine.
- **Development machine.** Its Ollama models lack their weight files, so phase 2 starts by downloading gemma4:26b (16.75 GB). Testing uses the models in the Hugging Face cache until then.
- **Lakota spelling, two levels.** `fold()` strips accents and carons, maps ŋ to n and drops apostrophes (Wakȟáŋ Tȟáŋka → wakhan thanka). `key()` also drops the aspiration h after k, p, t, c and collapses doubled letters (→ wakan tanka, čhaŋnúŋpa → canunpa). BM25 indexes folded text. The lexicon matches by key. A question word bridges to other spellings with the same key only when one side is written with Lakota letters, which keeps English pairs such as three and tree apart.

## Goal

A web application for exploring interview transcripts on the linguistic aspects of Lakota symbols. You ask questions in natural language and receive answers built from verbatim passages, each linked to its interview, speaker, turn and timestamp. The same interface lets you browse interviews, themes and Lakota terms directly.

## Corpus

About 25 interviews of 30 minutes to 2 hours, each with 2 or 3 speakers. At conversational speed (130 to 150 words per minute) this gives the following sizes.

| | Per interview | Whole corpus |
|---|---|---|
| Words | 4,000 to 18,000 | about 260,000 (100,000 to 450,000 depending on the mix of durations) |
| Model tokens | 5K to 24K | about 350K |
| Printed pages at about 450 words per page | 9 to 40 | about 580 |
| Passages | 15 to 70 | about 1,000 |

Consequences for the design:
- The whole corpus exceeds the context a single consumer GPU can hold, which favours the interview sweep over a single read-everything prompt.
- Every interview fits a 32K context window with the question and the answer. The sweep sends interviews up to 16K tokens whole and splits longer ones into two halves at a turn boundary, which keeps memory needs within reach of 12–16 GB GPUs.
- At about 1,000 passages, exact vector search and BM25 both answer in milliseconds.
- Three voices per interview means two participants, or a second interviewer or interpreter. The speaker mapping supports several participants and an "other" role. Speech-recognition diarization with three voices often swaps labels partway through, so the Reader lets the user reassign a turn's speaker.

## Transcript input

Recommended pipeline: WhisperX (Whisper with word timestamps and pyannote speaker diarization), run with a minimum of 2 and a maximum of 3 speakers, exported as JSON. Each segment then carries a speaker label (SPEAKER_00, SPEAKER_01…), start and end times and text. Plain Whisper produces timestamps without speaker labels.

Whisper accepts an initial prompt, and faster-whisper also takes a hotwords list. Passing the preferred spellings of frequent Lakota terms there makes the transcripts more consistent before they reach the application.

Accepted formats:
- Whisper or WhisperX JSON (`segments` with `speaker`, `start`, `end`, `text`)
- SRT or VTT subtitles with speaker tags (`[SPEAKER_00]: text` or `<v Name>`)
- Plain text, Word documents or HTML pages with `Speaker: text` lines, with an optional `[hh:mm:ss]` before the line or right after the label. In HTML, each paragraph, block or table row counts as a line.
- noScribe HTML exports, read from their phrase anchors (`ts_<start ms>_<end ms>_<speaker>`). Each phrase keeps its start and end, overlapping speech between `//` marks goes to its own speaker, and the title and settings block above the transcript is left out.

Consecutive segments from one speaker merge into a turn. Speaker labels map to roles and pseudonyms in the application.

## What this corpus demands

- **Speaker structure.** Transcripts carry diarized labels (Person 1, Person 2…). Each label maps to an interviewer or a participant, and each participant answer makes sense together with the question that prompted it.
- **Lakota orthography.** One term can appear as Wakȟáŋ Tȟáŋka, Wakan Tanka or wakantanka across transcripts. Speech recognition often renders Lakota words phonetically in English letters. Embedding models split these words into fragments that carry little meaning, so exact and fuzzy lexical matching carries more weight here than in a typical RAG.
- **Lakota knowledge in models.** Open models have seen little Lakota text and can invent glosses. Glosses shown to the user and given to the model come from a lexicon the researcher curates.
- **Two kinds of questions.** Local questions ("what does P3 say about the eagle feather?") need precise retrieval. Global questions ("which themes come up around colour symbolism across all interviews?") need coverage of every interview, which top-k retrieval handles poorly.
- **Verbatim quotes.** In qualitative research every quote must exist word for word in a transcript and point to its location.

## Survey of current approaches (November 2026)

### RAG methods

| Approach | How it works | Status in 2026 | Fit under the local constraint |
|---|---|---|---|
| Hybrid RAG with reranking | BM25 and dense embeddings in parallel, merged by reciprocal rank fusion, a reranker keeps the best 10 to 20 | The production default | Core retrieval engine. Runs fully locally |
| Contextual retrieval | Each passage receives a short model-written header situating it in its interview before indexing | Anthropic measured 49% fewer top-20 retrieval failures with contextual embeddings plus contextual BM25, 67% with reranking added | Computed once at ingestion by the local model |
| Agentic RAG | The model calls search tools, reads results, searches again | The current pattern for multi-step questions | Tool calling works on current open models, and its multi-step reliability drops at sizes that fit one GPU. A planned workflow (the model writes the search plan, code executes it) keeps most of the benefit |
| Long context ("read everything") | The whole corpus in one prompt | Competitive accuracy on small corpora with large hosted models | A whole corpus exceeds what one GPU holds in memory. One interview at a time fits, which gives the interview sweep below |
| GraphRAG, LightRAG, LazyGraphRAG | Entity and relation graph with cluster summaries | GraphRAG-Bench (ICLR 2026) finds graph methods help on global questions and trail reranked vector RAG on fact retrieval, at much higher token cost | Graph extraction with a local model would take many GPU hours. A Lakota term co-occurrence network gives the useful part |
| LLM-assisted qualitative coding | The model proposes codes per passage, the researcher validates a codebook | Active research (TALLMesh, LLMCode, DeTAILS). One study found a local 70B model reached substantial similarity to human themes | The theme navigation layer, computed at ingestion |
| Built-in citations | Hosted APIs return verified cited spans | Available on hosted APIs only | Replaced by numbered passages plus verification in code |

### Local components

Generators, 4-bit quantised, served by Ollama or llama.cpp:

| GPU memory | Candidates | Notes |
|---|---|---|
| 12–16 GB | gemma4:12b, gpt-oss:20b, qwen3:14b | Adequate for answering from supplied passages. Weaker synthesis |
| 24 GB | gemma4:26b (mixture of experts, 4B active parameters, about 15 GB, 256K context) | Reported 5.2% hallucination rate on Vectara's grounded-summary leaderboard (September 2026), among the lowest for single-GPU models. Proposed default |
| 32–48 GB | qwen3.6:35b, qwen3.8:27b, gemma4:31b | Stronger long-context reasoning |
| 64 GB and more, or a Mac with large unified memory | llama3.3:70b, gpt-oss:120b | Slower, highest quality available locally |

CPU-only machines run the small models, at minutes per answer. The final default comes from the evaluation on your gold questions, and each user can switch models in Settings.

Embedders: qwen3-embedding (0.6B, 4B, 8B), bge-m3 (567M, dense and sparse), embeddinggemma. All three run in Ollama. Qwen3-Embedding sits at or near the top of the MTEB multilingual leaderboard. All of them have seen little Lakota, so the lexical index carries the Lakota terms.

Rerankers: Qwen3-Reranker (0.6B, 4B) through llama.cpp's `/v1/rerank` endpoint, or bge-reranker-v2-m3 through ONNX Runtime inside the application. Ollama serves chat and embeddings only, so reranking runs beside it. Several public GGUF conversions of Qwen3-Reranker return null scores, so the installer pins a tested file.

Runtimes:
- **Ollama.** One installer for Windows, macOS and Linux. Handles NVIDIA, AMD and Apple GPUs, JSON-schema constrained output, tool calling and embeddings. Manages model downloads.
- **llama.cpp (llama-server).** One binary per platform. Adds reranking. Can be bundled inside the application.
- **vLLM.** Fastest on Linux with NVIDIA GPUs, heavier to install. Suits a shared server with many simultaneous users.

## Options

Two decisions shape the build.

### Answering engine

| # | Option | Idea |
|---|---|---|
| A | Single-shot RAG | Hybrid search, top passages, one answer with numbered citations |
| B | Planned retrieval | The model writes 1 to 4 sub-queries and filters as JSON, code runs them, the model answers from the merged passages |
| C | Agentic tool loop | The model calls search tools itself, for as many rounds as it needs |
| D | Interview sweep | The question runs over each interview in full, one at a time, then a synthesis over the per-interview findings |
| E | Codebook-first themes | Coding computed at ingestion. Global questions answered from coded passages |

Recommendation: B as the default Ask mode and D as the thorough mode for global and comparative questions. E stays as the theme layer. C becomes a switch for 32 GB+ GPUs if the evaluation shows it beats B.

Relation to the first plan: agentic RAG (3) becomes planned retrieval (B), read-everything (1) becomes the interview sweep (D), and the codebook (5) carries over as E.

### Packaging

| # | Option | What the user does |
|---|---|---|
| P1 | Native app with Ollama | Installs Ollama, runs the project installer, opens the app in the browser. A first-run wizard detects the GPU and downloads matching models |
| P2 | Docker Compose | One command on a machine with Docker and an NVIDIA GPU. Suits one lab workstation that others open over the local network |
| P3 | Self-contained desktop app | One installer bundling llama.cpp binaries and model weights. Installs offline, from a USB drive if needed |

Recommendation: P1, with P2 from the same codebase if the tool runs on a shared machine. P3 later, if installing Ollama proves a hurdle for users.

## Recommended architecture

```
 browser (React UI served by the app, all assets bundled)
        │  http://localhost:8000
        ▼
 ┌──────────── app (Python, FastAPI) ──────────────┐
 │ projects · upload · speaker mapping · jobs       │
 │ ingestion  → passages, lexicon, headers, codes   │
 │ retrieval  → folded BM25 + dense + rerank        │
 │ models     → embedder, reranker (in process, GPU)│
 │ answering  → plan · search · answer · verify     │
 │ sweep      → per-interview findings · synthesis  │
 │ storage    → one SQLite file per project         │
 └───────────────┬──────────────────────────────────┘
                 │ localhost only
                 ▼
 Ollama on the same computer (GPU) → answer model
```

### Data model (one SQLite file per project)

- `interviews`: id, title, date, interviewer, participant pseudonyms, language, source file, notes
- `speakers`: interview id, label in the transcript, role (interviewer or participant), pseudonym
- `turns`: interview id, index, speaker, start and end time, text
- `passages`: the retrieval unit. Interview id, turn range, speaker, text, folded text, contextual header, embedding
- `lexicon`: canonical Lakota form, spelling variants, English gloss, category, notes
- `term_hits`: term, passage, surface form as written in the transcript
- `codes` and `passage_codes`: codebook entries with definitions and status, assignments with source (model or researcher), confidence and acceptance
- `findings`: sweep results cached per question and interview
- `queries`: every question with mode, model, retrieved passages, answer and verification results
- `jobs`: ingestion steps with progress, for the progress display

At roughly 2,000 passages an exact vector search with numpy takes milliseconds, so vectors live in the same SQLite file as everything else.

### Ingestion (background jobs with progress in the interface)

1. **Upload.** The user drags transcripts into a project. Parsers handle .docx, .txt and .srt/.vtt, keeping timestamps when present.
2. **Speaker mapping.** The app shows the first lines spoken under each label and pre-selects the label that asks the most questions as interviewer. The user confirms roles (interviewer, participant, other) and pseudonyms. Turns can be reassigned later in the Reader, and re-indexing picks up the change.
3. **Passages.** One passage per participant answer, stored with the interviewer question that prompted it. When two participants answer the same question, each answer becomes its own passage linked to the shared question. Long answers split at sentence boundaries around 250 to 400 words with one sentence of overlap. Short exchanges merge until about 100 words.
4. **Lakota layer.**
   - A folding function lowercases, strips accents, maps ŋ→n, ȟ→h, ǧ→g, č→c, š→s, ž→z and unifies apostrophe variants. The BM25 index runs on folded text.
   - The local model proposes candidate Lakota terms per interview. Fuzzy matching on folded forms clusters spelling variants, including speech-recognition spellings. The user corrects variants and glosses in the Lexicon page.
   - Questions expand through the lexicon on the lexical side, so "sacred pipe" also searches čhaŋnúŋpa, chanunpa and canunpa.
5. **Contextual headers.** One model call per interview. The full interview goes into the prompt and the model returns a JSON list of one- or two-sentence headers, one per passage.
6. **Index.** Embeddings for header plus passage, BM25 over folded header plus passage.
7. **Coding.** Open coding per interview (JSON output), consolidation into a draft codebook, review by the user, recoding with the approved codebook.

### Retrieval (one search)

Folded BM25 with lexicon expansion (top 50) and dense search (top 50) merge by reciprocal rank fusion. The reranker keeps 10 to 20, with a cap per interview so the list spans several participants. Filters apply to interviews, speakers or roles, codes and terms. Each result carries its interview, speaker, timestamp, turn ids and its rank at every stage, which feeds the retrieval inspector.

### Answering (planned retrieval)

1. **Plan.** The model returns JSON under a schema enforced by constrained decoding: sub-queries, optional filters, Lakota terms mentioned, and a question type (local, comparative, global). Global and comparative questions trigger a suggestion to run a sweep.
2. **Search.** Code runs each sub-query, merges and reranks against the original question.
3. **Context.** Each passage brings the interviewer question that prompted it and the lexicon glosses of the Lakota terms it contains.
4. **Answer.** Passages enter the prompt numbered [1] to [n] with interview, participant and timestamp. The model writes the answer with inline markers and puts quotes in quotation marks. Tokens stream to the browser. The system prompt restricts the answer to the passages, asks for attribution to participants and for disagreements between participants, and restricts glosses to the lexicon entries supplied.
5. **Verify.** Code checks every marker against the passages supplied, and every quoted span against the text of its cited passage (exact match after normalising whitespace and punctuation, then fuzzy match at 0.9 or above). Failed quotes appear flagged and stay out of exports. The Sources panel shows passage text from the database, so the passages on screen are always verbatim.

### Interview sweep

For each interview in the selection, the full transcript (5K to 24K tokens in this corpus, split into two halves above 16K) and the question go to the model. It returns JSON with a relevance flag and a list of points, each with a summary, turn ids and a quote. Quotes go through the same verification. Cards fill in on screen as each interview completes, then a synthesis call writes the cross-interview answer with the same citation format. Findings are cached per question and interview, so re-asking is instant.

### Theme layer

1. **Open coding.** Per interview, the model proposes one to four codes for each passage, a one-line rationale and the Lakota terms present.
2. **Consolidation.** The model merges near-duplicate codes into a draft codebook with definitions. The user renames, merges, splits and approves codes in the Themes page.
3. **Recoding.** A second pass applies the approved codebook. The user accepts or rejects assignments per passage.
4. **Views.** Theme × interview heatmap, Lakota term co-occurrence network, passage lists per code.

The codebook can be seeded before the first pass. Examples for this corpus include etymology, morphology, translation and untranslatability, metaphor, colour terms, directional terms, ceremonial vocabulary and kinship terms.

### Model management

A Settings page shows the detected GPU and its memory, the model assigned to each role (generator, embedder, reranker), download buttons with progress, and a test button per model. Defaults follow the memory tiers above. The app sets the context window explicitly on every call (32K tokens for the generator), since Ollama's default window is smaller than the models' maximum and longer prompts get truncated.

## Interface

```
┌─ Library ──────────┬─ Ask ──────────────────────────────┬─ Sources ───────────────────┐
│ Project: Lakota-1  │ Mode  (•) Ask   ( ) Sweep          │ Drew on 4 of 12 interviews  │
│ Interviews     [+] │                                    │ I-03 ████████ 5             │
│ ☑ I-01  P1  58 min │ Q  How do participants relate the  │ I-07 ████ 3                 │
│ ☑ I-02  P2  71 min │    colour terms to the directions? │ I-01 ██ 2    I-05 █ 1       │
│ ☐ I-03  P3  44 min │                                    │ ─────────────────────────── │
│ Speakers           │ A  Answer text with citation       │ [1] I-03 · P3 · 00:23:10    │
│ ☑ participants     │    markers [1][2] …                │ "…verbatim passage…"        │
│ ☐ interviewers     │    ⚠ 1 quote failed verification   │ open in transcript →        │
│ Themes             │                                    │ [2] I-07 · P7 · 01:02:44    │
│ ▸ colour terms (31)│ ▸ Plan  3 sub-queries              │ "…verbatim passage…"        │
│ Lakota terms       │ ▸ Trace 42 hits, reranked to 12    │ No relevant passage         │
│ ▸ wakȟáŋ (48)      │   model gemma4:26b · 14 s          │ I-02, I-04, I-06 …          │
└────────────────────┴────────────────────────────────────┴─────────────────────────────┘
```

Pages:

1. **Projects and Library.** One project per corpus. Interview cards with participant, date, duration, turns, word count, Lakota term count and indexing status. Upload, speaker mapping, re-index, job progress.
2. **Reader.** Full transcript with speaker colours and timestamps. Lakota terms underlined with the lexicon gloss on hover. Codes in the margin. Citation links scroll here and highlight the cited turn.
3. **Ask.** Question box, mode switch (Ask or Sweep), filters, streamed answer with citation markers and verification flags, Sources panel, per-interview contribution bars, the list of interviews without relevant passages, and the expandable plan and retrieval trace (each sub-query with BM25, dense and rerank ranks). In Sweep mode, one card per interview fills in as it completes.
4. **Themes.** Heatmap of codes × interviews. A cell opens its passages. The codebook editor lives here.
5. **Lexicon.** Lakota terms with variants, gloss, category and per-interview counts, plus a keyword-in-context concordance (every occurrence with its left and right context, sortable by interview or neighbouring word).
6. **Notebook.** Pinned answers and quotes, exported to Markdown, CSV or Word with references such as (I-03, P3, 00:23:10).
7. **Settings.** Hardware, models per role, downloads, tests.

## Stack

- Backend: Python 3.12, FastAPI, uv for the environment
- Storage: SQLite, one file per project in a data folder, vectors stored as blobs, numpy for exact search, bm25s for BM25
- Answer model runtime: Ollama, reached over its localhost HTTP API
- Embedder and reranker: sentence-transformers on PyTorch (CUDA build on Windows and Linux), loaded from the local Hugging Face cache and preloaded at startup
- Parsing: python-docx, subtitle parsers for .srt and .vtt
- Frontend: React, TypeScript, Vite, Tailwind. Built to static files served by the backend, with fonts and libraries bundled
- Network: the backend binds to 127.0.0.1 by default. Opening it to the local network is a setting. A test runs the whole pipeline with networking disabled to confirm zero outbound requests

Folder layout:

```
RAG-interviews/
  backend/
    ingest/          parse, speakers, passages, fold, lexicon, headers, embed
    retrieval/       bm25, dense, fuse, rerank
    answer/          plan, answer, verify, sweep
    themes/          open coding, consolidation, recoding
    runtime/         Ollama and llama-server clients, hardware detection
    api.py
  frontend/
  installer/         Windows, macOS and Linux install scripts, docker-compose.yml
  eval/              gold questions, evaluation runner
  projects/          user data (kept out of git)
```

## Phases

| Phase | Builds | Done when |
|---|---|---|
| 0. Skeleton and corpus | Projects, upload, parsers, speaker mapping, Library and Reader pages, Settings with hardware detection and model download | A user uploads transcripts and reads them with correct speakers and timestamps |
| 1. Retrieval | Passages, folding, lexicon v0, contextual headers, hybrid search with reranking, a Search page with the inspector | Your gold questions find the expected passage in the top 10. Built, except contextual headers (moved to phase 2, they need the answer model) and the gold-set check (needs real transcripts) |
| 2. Ask | Plan, search, answer, verify, streaming, Sources panel, contribution bars, passage context headers (moved from phase 1) | Citations open the transcript at the right turn and quote checks pass on the gold set. Built. Answers and questions are saved in a history with pinning |
| 3. Sweep, themes, lexicon | Interview sweep, coding passes, codebook editor, heatmap, concordance, lexicon editor, query expansion | Codebook approved and the heatmap reflects it. Built. Sweep findings are cached per question and interview. Coding is keyed by passage text, so it survives index rebuilds, and researcher decisions persist across coding runs. The term co-occurrence network became a list of Lakota terms per theme |
| 4. Packaging | Installers for Windows (install.ps1) and macOS/Linux (install.sh) that install uv and Ollama, set up Python, detect the hardware (NVIDIA memory, Apple Silicon unified memory, CPU), pick the model set for its tier, check disk space, download, test and save the choice, plus a start shortcut and a user guide in the README. The evaluation page was dropped | A new user installs and starts the app on a clean machine. Built and dry-run tested on the development machine. The full install on a clean machine remains to be done |

Phase 1 needs 15 to 30 gold questions from you, each with the interview and passage you expect.

## Evaluation

- Retrieval: recall@10 and mean reciprocal rank on the gold set, with switches for each component (BM25 only, dense only, hybrid, contextual headers, reranker, lexicon expansion) to measure what each one contributes.
- Answers: rate of failed quote checks and invalid markers per model, claim support judged by you on a sample, and comparison between Ask and Sweep on which interviews each one used.
- Models: the evaluation page reruns the gold set with any installed model, so each user can pick the best model for their hardware.

## Hardware and time

Rough expectations, to be measured in phase 1. Every question costs nothing beyond electricity.

| GPU memory | Ask question | Sweep over the 25 interviews | Ingestion of the 25 interviews |
|---|---|---|---|
| 12–16 GB | 20–60 s | 8–15 min | 1.5–4 h |
| 24 GB | 10–30 s | 4–8 min | 40–120 min |
| 48 GB | 10–30 s with a larger model | 4–8 min | 40–120 min |

## Limitations

- Open models at sizes that fit one GPU follow citation instructions less reliably than the largest hosted models. Verification catches invalid markers and altered quotes. A paraphrased claim attached to the wrong passage can still pass, so every cited passage stays one click away.
- Open models know little Lakota. Glosses come from the curated lexicon, and the model can still misread a term inside a passage.
- Speech-recognition spellings of Lakota terms can drift beyond what folding and fuzzy matching recover. The lexicon review fixes the frequent cases.
- Model-proposed codes reflect the model's reading of the passages. Theme counts become meaningful after the codebook is validated.
- Ask mode can miss passages that share neither words nor close meaning with the question. Sweep mode covers every interview, at minutes per question.
- Below 12 GB of GPU memory answer quality drops, and CPU-only use takes minutes per answer.

## Open questions

1. **Offline installation.** May the installer download models from the internet once (assumed), or must installation work without any connection?
2. **Seed themes (optional).** Categories you already use, to seed the codebook.
3. **Audio.** Should the Reader play the recording from any turn, with the audio file uploaded next to its transcript?

## Sources

RAG methods
- [Anthropic, Contextual Retrieval](https://www.anthropic.com/news/contextual-retrieval)
- [When to use Graphs in RAG (GraphRAG-Bench, ICLR 2026)](https://arxiv.org/html/2506.05690v3)
- [GraphRAG vs vector RAG indexing and query cost, LightRAG, LazyGraphRAG](https://www.beri.net/article/graphrag-vs-vector-rag-indexing-query-cost-lightrag-lazygraphrag-2026)
- [GraphRAG in production](https://tianpan.co/blog/2026-04-09-graphrag-production-when-vector-search-hits-ceiling)
- [RAG techniques compared, 2026](https://blog.starmorph.com/blog/rag-techniques-compared-best-practices-guide)
- [RAG best practices 2026](https://www.callmissed.com/blog/rag-best-practices-2026)
- [Advanced RAG techniques (Neo4j)](https://neo4j.com/blog/genai/advanced-rag-techniques/)
- [Survey on reasoning agentic RAG](https://arxiv.org/pdf/2506.10408)
- [Long context vs RAG (IntuitionLabs)](https://intuitionlabs.ai/articles/long-context-ai-vs-retrieval-rag)
- [RAG vs long context in 2026](https://alexcloudstar.com/md/blog/rag-vs-long-context-2026/)

Local models and runtimes
- [Ollama model library](https://ollama.com/library)
- [Best local LLM for RAG, October 2026 (vdf.ai)](https://vdf.ai/blog/best-local-llm-for-rag/)
- [Best local LLMs for RAG in 2026 (InsiderLLM)](https://insiderllm.com/guides/best-local-llms-rag/)
- [Open-source LLMs to run locally in 2026 (Hugging Face blog)](https://huggingface.co/blog/daya-shankar/open-source-llm-models-to-run-locally)
- [Best open-weight embedding models 2026](https://presenc.ai/research/best-open-weight-embedding-models-2026)
- [Self-hosted vs API embeddings](https://particula.tech/blog/self-hosted-vs-api-embeddings-qwen3-embeddinggemma-gemini-voyage)
- [Qwen3 embedding and reranker on Ollama](https://www.glukhov.org/post/2025/06/qwen3-embedding-qwen3-reranker-on-ollama/)
- [Ollama rerank feature request](https://github.com/ollama/ollama/issues/4510)
- [llama-server HTTP endpoints](https://mvysny.github.io/llama-server-endpoints/)
- [Qwen3-Reranker-8B GGUF, note on broken conversions](https://huggingface.co/ethicalabs/Qwen3-Reranker-8B-GGUF)

Citations and qualitative analysis
- [LLM intrinsics for RAG, including a citation adapter (IBM)](https://arxiv.org/pdf/2504.11704)
- [How to verify local LLM answers](https://macmyths.com/how-to-verify-local-llm-answers-and-fix-hallucinations/)
- [TALLMesh, AI-assisted thematic analysis](https://lab.operas-eu.org/2025/07/25/introducing-tallmesh-our-tool-for-ai-powered-thematic-analysis/)
- [LLMCode, researcher–AI alignment in qualitative analysis](https://arxiv.org/html/2504.16671v1)
- [DeTAILS, deep thematic analysis with iterative LLM support](https://www.themoonlight.io/review/details-deep-thematic-analysis-with-iterative-llm-support)
