export type Role = "interviewer" | "participant" | "other";

export type Project = { id: string; name: string; interviews: number };

export type SpeakerStats = {
  turns: number;
  words: number;
  questions: number;
  question_share: number;
  samples: string[];
};

export type Speaker = {
  label: string;
  role: Role;
  pseudonym: string;
  ord: number;
  stats?: SpeakerStats;
};

export type InterviewSummary = {
  id: number;
  number: number;
  code: string;
  title: string;
  date: string | null;
  notes: string | null;
  source_file: string;
  source_format: string;
  duration_s: number | null;
  status: "needs_speakers" | "ready";
  created_at: string;
  turn_count: number;
  word_count: number;
  passage_count?: number;
  speakers: Speaker[];
};

export type Turn = {
  id: number;
  idx: number;
  speaker_label: string;
  start_s: number | null;
  end_s: number | null;
  text: string;
  words: number;
};

export type InterviewDetail = InterviewSummary & { turns: Turn[] };

export type UploadResult = { file: string; ok: boolean; interview_id?: number; error?: string };

export type OllamaModel = {
  name: string;
  size: number | null;
  /** False when Ollama lists the model but its files are gone from disk. */
  usable?: boolean;
  family: string | null;
  parameters: string | null;
  quantization: string | null;
};

export type Recommendation = {
  label: string;
  generator: string;
  alternatives: string[];
  note: string;
  embedder: string;
  reranker: string;
};

export type ModelRole = "generator" | "embedder" | "reranker";

export type IndexState = {
  index: { built_at: string | null; embedder: string | null; passages: number; with_context: number; stale: boolean };
  job: JobState;
};

export type SearchResult = {
  id: number;
  rank: number;
  interview_id: number;
  code: string;
  title: string;
  speaker_label: string;
  pseudonym: string;
  role: string;
  turn_first: number;
  turn_last: number;
  start_s: number | null;
  end_s: number | null;
  question: string | null;
  text: string;
  highlights: [number, number][];
  ranks: {
    bm25: number | null;
    dense: number | null;
    fused: number | null;
    bm25_score: number;
    dense_score: number | null;
    rerank_score: number | null;
  };
};

export type SearchResponse = {
  query: string;
  results: SearchResult[];
  expansions: { id: number; canonical: string; forms: string[] }[];
  spelling_bridges: Record<string, string[]>;
  coverage: { interview_id: number; code: string; title: string; results: number; candidates: number }[];
  counts: { passages?: number; bm25?: number; dense?: number; fused?: number };
  timings: Record<string, number>;
  warnings: string[];
};

export type SearchOptions = {
  query: string;
  interview_ids?: number[];
  include_interviewer?: boolean;
  use_dense?: boolean;
  use_rerank?: boolean;
  k?: number;
};

export type LexiconEntry = {
  id: number;
  canonical: string;
  variants: string[];
  gloss: string;
  category: string;
  notes: string;
  hits: number;
  interviews: number;
  seen: [string, number][];
};

export type LexiconInput = Pick<LexiconEntry, "canonical" | "variants" | "gloss" | "category" | "notes">;

export type VariantMatch = { folded: string; score: number; count: number; surfaces: string[]; exact: boolean };
export type Candidate = { folded: string; count: number; surfaces: string[] };

/** A background job; started is in seconds since 1970. */
export type JobState = {
  state: "running" | "done" | "error";
  step: string;
  done: number;
  total: number;
  error: string | null;
  started?: number;
} | null;

/** Where a model runs on this computer. */
export type Fit = "gpu" | "partial" | "cpu" | "too-large";

export type AnswerModelState = {
  model: string;
  state: "idle" | "loading" | "ready" | "error" | "missing";
  error: string | null;
  elapsed: number | null;
  context: number;
  /** True when the model follows the hardware, false when someone picked it. */
  auto: boolean;
  recommended: string;
  hardware: string;
  installed: boolean;
  fit: Fit | null;
};

export type SetupItem = {
  role: ModelRole;
  label: string;
  kind: "ollama" | "hf";
  name: string;
  present: boolean;
  size: number | null;
  reason: string;
  auto: boolean;
  fit: Fit | null;
};

export type SetupChoice = {
  name: string;
  size: number | null;
  installed: boolean;
  recommended: boolean;
  fit: Fit | null;
  fit_label: string | null;
};

export type SetupJob = {
  state: "running" | "done" | "error";
  step: string;
  error: string | null;
  started: number;
  finished: number | null;
  ok: boolean;
  done_bytes: number;
  total_bytes: number;
  items: {
    role: ModelRole;
    label: string;
    kind: "ollama" | "hf";
    name: string;
    download: boolean;
    status: "waiting" | "downloading" | "done" | "error";
    done: number;
    total: number | null;
  }[];
  tests: { role: ModelRole; label: string; name: string; ok: boolean; detail: string | null; error: string | null }[];
};

export type SetupOverview = {
  computer: {
    gpu: string;
    ram_gb: number;
    os: string;
    tier: string;
    note: string;
    system_disk_free_gb: number | null;
    gpu_problem?: string | null;
  };
  ollama: { running: boolean; version: string | null };
  items: SetupItem[];
  choices: SetupChoice[];
  disk: { paths: string[]; need: number; free: number; short: boolean }[];
  job: SetupJob | null;
};

export type SetupStatus = { ready: boolean; ollama: boolean; missing: string[]; gpu_problem?: string | null };

export type ThemeCode = {
  id: number;
  name: string;
  definition: string;
  status: "proposed" | "approved";
  seed: number;
  by_interview: Record<string, number>;
  total: number;
};

export type ThemesOverview = {
  codes: ThemeCode[];
  interviews: { id: number; code: string; title: string; passages: number }[];
  applied: boolean;
  coded: number;
  passages: number;
  open_codes: number;
  job: JobState;
};

export type CodePassage = {
  id: number;
  interview_id: number;
  code: string;
  pseudonym: string;
  question: string | null;
  text: string;
  turn_first: number;
  turn_last: number;
  start_s: number | null;
  source: "open" | "applied" | "researcher";
  accepted: number | null;
};

export type ConcordanceLine = {
  passage_id: number;
  interview_id: number;
  code: string;
  title: string;
  pseudonym: string;
  role: string;
  turn_first: number;
  turn_last: number;
  start_s: number | null;
  left: string;
  match: string;
  right: string;
};
export type Concordance = { term: string; lines: ConcordanceLine[]; total: number };

export type AskPassage = {
  n: number;
  id: number;
  interview_id: number;
  code: string;
  title: string;
  pseudonym: string;
  role: string;
  turn_first: number;
  turn_last: number;
  start_s: number | null;
  question: string | null;
  text: string;
  summary?: string;
  quote?: string;
};

export type SweepPoint = { summary: string; quote: string; pseudonym: string; turn_id: number; start_s: number | null };

export type Coverage ={ interview_id: number; code: string; title: string; results: number; candidates: number };

export type Verification = {
  cited: number[];
  uncited: number[];
  invalid_markers: number[];
  /** interviewer: the words are in the interviewer's turn given with the passage, not in the participant's words. */
  quotes: { text: string; ok: boolean; score: number; passage: number | null; cited_elsewhere: boolean; interviewer?: boolean }[];
  quotes_ok: number;
  quotes_failed: number;
  quotes_interviewer?: number;
};

export type AskStats = {
  output_tokens?: number;
  tokens_per_s?: number | null;
  seconds?: Record<string, number>;
};

export type AskEvent =
  | { type: "status"; text: string; stage?: string; code?: string; done?: number; total?: number }
  | { type: "plan"; queries: string[]; question_type: string }
  | { type: "sources"; passages: AskPassage[]; coverage: Coverage[]; expansions: { canonical: string }[]; candidates: number; warnings: string[] }
  | { type: "token"; text: string }
  | { type: "sweep_start"; interviews: { interview_id: number; code: string; title: string }[] }
  | { type: "finding"; interview_id: number; code: string; relevant: boolean; points: SweepPoint[]; cached: boolean }
  | { type: "done"; query_id: number; verification: Verification; stats: AskStats }
  | { type: "error"; message: string };

export type SavedQuery = {
  id: number;
  created_at: string;
  question: string;
  mode: string;
  model: string;
  pinned: number;
  plan?: { queries: string[]; question_type: string; interviews?: { code: string; points: number; dropped: number }[] };
  passages?: AskPassage[];
  coverage?: Coverage[];
  answer?: string;
  verification?: Verification;
  stats?: AskStats;
};

export type LocalModel = {
  repo: string;
  installed: boolean;
  size: number | null;
  download: string | null;
  error: string | null;
  downloaded?: number | null;
  download_total?: number | null;
};
export type LocalCatalog = { device: string; embedders: LocalModel[]; rerankers: LocalModel[] };

export type SystemInfo = {
  system_disk_free_gb: number | null;
  low_disk_gb: number;
  gpus: { vendor: string; name: string; vram_mb: number; shared?: boolean; unresponsive?: boolean }[];
  gpu_problem?: string | null;
  hardware: string;
  recommendation: Recommendation;
  ollama: { running: boolean; version: string | null; url: string; models: OllamaModel[] };
  fits: Record<string, Fit | null>;
  fit_labels: Record<Fit, string>;
  settings: {
    models: Record<ModelRole, string>;
    chosen: Partial<Record<ModelRole, string>>;
    recommended: Record<ModelRole, string>;
  };
};

export type ModelTestResult = {
  ok: boolean;
  error?: string | null;
  reply?: string;
  load_s?: number;
  tokens_per_s?: number | null;
  dimensions?: number | null;
  per_second?: number;
  device?: string;
};

export type PullEvent = {
  status?: string;
  digest?: string;
  total?: number;
  completed?: number;
  error?: string;
};

async function request<T>(path: string, init: RequestInit = {}): Promise<T> {
  const headers =
    init.body && !(init.body instanceof FormData) ? { "Content-Type": "application/json" } : undefined;
  const res = await fetch(path, { ...init, headers });
  if (!res.ok) {
    let message = `${res.status} ${res.statusText}`;
    try {
      const body = await res.json();
      if (body.detail) message = typeof body.detail === "string" ? body.detail : JSON.stringify(body.detail);
    } catch {
      /* keep the status text */
    }
    throw new Error(message);
  }
  return res.status === 204 ? (undefined as T) : res.json();
}

const json = (body: unknown) => JSON.stringify(body);
const base = (projectId: string) => `/api/projects/${encodeURIComponent(projectId)}`;

export const api = {
  projects: () => request<Project[]>("/api/projects"),
  createProject: (name: string) => request<Project>("/api/projects", { method: "POST", body: json({ name }) }),
  project: (projectId: string) => request<Project>(base(projectId)),
  formats: () => request<{ extensions: string[] }>("/api/formats"),

  interviews: (projectId: string) => request<InterviewSummary[]>(`${base(projectId)}/interviews`),
  interview: (projectId: string, id: number) => request<InterviewDetail>(`${base(projectId)}/interviews/${id}`),
  upload: (projectId: string, files: File[]) => {
    const form = new FormData();
    files.forEach((f) => form.append("files", f));
    return request<{ results: UploadResult[] }>(`${base(projectId)}/interviews`, { method: "POST", body: form });
  },
  updateInterview: (projectId: string, id: number, fields: { title?: string; date?: string; notes?: string }) =>
    request<InterviewDetail>(`${base(projectId)}/interviews/${id}`, { method: "PATCH", body: json(fields) }),
  deleteInterview: (projectId: string, id: number) =>
    request<void>(`${base(projectId)}/interviews/${id}`, { method: "DELETE" }),
  setSpeakers: (projectId: string, id: number, speakers: Pick<Speaker, "label" | "role" | "pseudonym">[]) =>
    request<InterviewDetail>(`${base(projectId)}/interviews/${id}/speakers`, { method: "PUT", body: json(speakers) }),
  reassignTurn: (projectId: string, id: number, turnId: number, speakerLabel: string) =>
    request<{ ok: boolean }>(`${base(projectId)}/interviews/${id}/turns/${turnId}`, {
      method: "PATCH",
      body: json({ speaker_label: speakerLabel }),
    }),

  system: () => request<SystemInfo>("/api/system"),
  /** Pick models by role. An empty string returns the role to automatic. */
  saveModels: (models: Partial<Record<ModelRole, string>>) =>
    request<SystemInfo["settings"]>("/api/settings/models", { method: "PUT", body: json(models) }),
  setup: () => request<SetupOverview>("/api/setup"),
  setupStatus: () => request<SetupStatus>("/api/setup/status"),
  features: () => request<{ themes: boolean }>("/api/features"),
  setupJob: () => request<SetupJob | null>("/api/setup/job"),
  startSetup: (answerModel?: string) =>
    request<SetupJob>("/api/setup/start", { method: "POST", body: json({ answer_model: answerModel ?? null }) }),
  testModel: (name: string, role: ModelRole) =>
    request<ModelTestResult>("/api/models/test", { method: "POST", body: json({ name, role }) }),
  localModels: () => request<LocalCatalog>("/api/local-models"),
  answerModel: () => request<AnswerModelState>("/api/answer-model"),
  loadAnswerModel: () => request<AnswerModelState>("/api/answer-model/load", { method: "POST" }),
  downloadLocalModel: (repo: string) =>
    request<{ state: string }>("/api/local-models/download", { method: "POST", body: json({ repo }) }),

  indexState: (projectId: string) => request<IndexState>(`${base(projectId)}/index`),
  buildIndex: (projectId: string) => request<IndexState>(`${base(projectId)}/index`, { method: "POST" }),
  writeContext: (projectId: string) => request<IndexState>(`${base(projectId)}/index/context`, { method: "POST" }),
  search: (projectId: string, options: SearchOptions) =>
    request<SearchResponse>(`${base(projectId)}/search`, { method: "POST", body: json(options) }),

  lexicon: (projectId: string) => request<LexiconEntry[]>(`${base(projectId)}/lexicon`),
  addTerm: (projectId: string, entry: LexiconInput) =>
    request<LexiconEntry[]>(`${base(projectId)}/lexicon`, { method: "POST", body: json(entry) }),
  updateTerm: (projectId: string, id: number, entry: LexiconInput) =>
    request<LexiconEntry[]>(`${base(projectId)}/lexicon/${id}`, { method: "PUT", body: json(entry) }),
  deleteTerm: (projectId: string, id: number) =>
    request<LexiconEntry[]>(`${base(projectId)}/lexicon/${id}`, { method: "DELETE" }),
  termCounts: (projectId: string, id: number) =>
    request<{ by_interview: Record<string, number>; surfaces: [string, number][] }>(`${base(projectId)}/lexicon/${id}/counts`),
  variants: (projectId: string, term: string) =>
    request<VariantMatch[]>(`${base(projectId)}/lexicon-tools/variants?term=${encodeURIComponent(term)}`),
  candidates: (projectId: string) => request<Candidate[]>(`${base(projectId)}/lexicon-tools/candidates`),
  concordance: (projectId: string, by: { term?: string; entryId?: number }) =>
    request<Concordance>(
      `${base(projectId)}/concordance?${by.entryId != null ? `entry_id=${by.entryId}` : `term=${encodeURIComponent(by.term ?? "")}`}`,
    ),

  themes: (projectId: string) => request<ThemesOverview>(`${base(projectId)}/themes`),
  runThemes: (projectId: string, step: "propose" | "apply" | "approve-all") =>
    request<Partial<ThemesOverview>>(`${base(projectId)}/themes/${step}`, { method: "POST" }),
  addCode: (projectId: string, code: { name: string; definition: string }) =>
    request<ThemesOverview>(`${base(projectId)}/codes`, { method: "POST", body: json(code) }),
  updateCode: (projectId: string, id: number, code: { name: string; definition: string; status?: string }) =>
    request<ThemesOverview>(`${base(projectId)}/codes/${id}`, { method: "PUT", body: json(code) }),
  deleteCode: (projectId: string, id: number) => request<ThemesOverview>(`${base(projectId)}/codes/${id}`, { method: "DELETE" }),
  mergeCode: (projectId: string, id: number, into: number) =>
    request<ThemesOverview>(`${base(projectId)}/codes/${id}/merge`, { method: "POST", body: json({ into }) }),
  codePassages: (projectId: string, id: number, interviewId?: number) =>
    request<{ passages: CodePassage[]; terms: [string, number][] }>(
      `${base(projectId)}/codes/${id}/passages${interviewId != null ? `?interview_id=${interviewId}` : ""}`,
    ),
  setAssignment: (projectId: string, codeId: number, passageId: number, accepted: boolean) =>
    request<{ ok: boolean }>(`${base(projectId)}/codes/${codeId}/passages/${passageId}`, { method: "PUT", body: json({ accepted }) }),

  queries: (projectId: string) => request<SavedQuery[]>(`${base(projectId)}/queries`),
  query: (projectId: string, id: number) => request<SavedQuery>(`${base(projectId)}/queries/${id}`),
  pinQuery: (projectId: string, id: number, pinned: boolean) =>
    request<{ ok: boolean }>(`${base(projectId)}/queries/${id}`, { method: "PATCH", body: json({ pinned }) }),
  deleteQuery: (projectId: string, id: number) => request<void>(`${base(projectId)}/queries/${id}`, { method: "DELETE" }),
};

/** POST a JSON body and read a server-sent event stream, one parsed object per event. */
async function streamEvents<T>(url: string, body: unknown, onEvent: (event: T) => void, signal?: AbortSignal): Promise<void> {
  const res = await fetch(url, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: json(body),
    signal,
  });
  if (!res.ok || !res.body) {
    let message = `Request failed (${res.status})`;
    try {
      const data = await res.json();
      if (data.detail) message = String(data.detail);
    } catch {
      /* keep the status */
    }
    throw new Error(message);
  }
  const reader = res.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";
  for (;;) {
    const { value, done } = await reader.read();
    if (done) break;
    buffer += decoder.decode(value, { stream: true });
    let end: number;
    while ((end = buffer.indexOf("\n\n")) >= 0) {
      const chunk = buffer.slice(0, end);
      buffer = buffer.slice(end + 2);
      const line = chunk.split("\n").find((l) => l.startsWith("data: "));
      if (line) onEvent(JSON.parse(line.slice(6)));
    }
  }
}

export function askStream(
  projectId: string,
  body: { question: string; interview_ids?: number[]; include_interviewer?: boolean },
  onEvent: (event: AskEvent) => void,
  signal?: AbortSignal,
): Promise<void> {
  return streamEvents(`${base(projectId)}/ask`, body, onEvent, signal);
}

export function sweepStream(
  projectId: string,
  body: { question: string; interview_ids?: number[] },
  onEvent: (event: AskEvent) => void,
  signal?: AbortSignal,
): Promise<void> {
  return streamEvents(`${base(projectId)}/sweep`, body, onEvent, signal);
}

/** Download a model through Ollama, reporting each progress event. */
export function pullModel(name: string, onEvent: (event: PullEvent) => void): Promise<void> {
  return streamEvents("/api/models/pull", { name }, onEvent);
}
