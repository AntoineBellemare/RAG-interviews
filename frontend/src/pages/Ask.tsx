import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { Link, useParams, useSearchParams } from "react-router-dom";
import { api, askStream, sweepStream, type AskEvent, type AskPassage, type AskStats, type Coverage, type Verification } from "../api";
import { Button, ErrorNote, PageHeader, Progress, seconds, Spinner, StageProgress, useElapsed } from "../components/ui";
import { clock } from "../lib/format";

type Mode = "ask" | "sweep";

const STAGES: Record<Mode, { key: string; label: string }[]> = {
  ask: [
    { key: "load", label: "Load the model" },
    { key: "plan", label: "Plan searches" },
    { key: "search", label: "Search" },
    { key: "answer", label: "Write the answer" },
  ],
  sweep: [
    { key: "load", label: "Load the model" },
    { key: "read", label: "Read each interview" },
    { key: "answer", label: "Write the synthesis" },
  ],
};

type SweepCard = { code: string; title: string; state: "waiting" | "reading" | "done"; points: number; cached: boolean };

type Run = {
  question: string;
  mode: Mode;
  sweep: SweepCard[] | null;
  status: string | null;
  stage: string | null;
  startedAt: number | null;
  plan: { queries: string[]; question_type: string } | null;
  passages: AskPassage[];
  coverage: Coverage[];
  answer: string;
  verification: Verification | null;
  stats: AskStats | null;
  error: string | null;
  queryId: number | null;
  running: boolean;
};

const EMPTY_RUN: Run = {
  question: "",
  mode: "ask",
  sweep: null,
  status: null,
  stage: null,
  startedAt: null,
  plan: null,
  passages: [],
  coverage: [],
  answer: "",
  verification: null,
  stats: null,
  error: null,
  queryId: null,
  running: false,
};

const QUESTION_TYPE: Record<string, string> = {
  local: "Specific question",
  comparative: "Comparison",
  global: "Theme across interviews",
  sweep: "Interview sweep",
};

const MODE_INFO: Record<Mode, string> = {
  ask: "Searches the passages most related to the question. Answers in seconds.",
  sweep:
    "Reads every interview in full, notes what each one says, then writes a synthesis. Takes about 15 seconds per interview the first time, and is instant when asked again.",
};

function escapeRegExp(s: string) {
  return s.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
}

function markerNumbers(marker: string): number[] {
  const out: number[] = [];
  for (const part of marker.slice(1, -1).split(/\s*,\s*/)) {
    const range = part.split(/\s*[–-]\s*/).map(Number);
    if (range.length === 2 && range[1] > range[0] && range[1] - range[0] < 20) {
      for (let k = range[0]; k <= range[1]; k++) out.push(k);
    } else if (!Number.isNaN(range[0])) out.push(range[0]);
  }
  return out;
}

/** **bold** and *italic* from the model's light markdown. */
function Inline({ text }: { text: string }) {
  const parts = text.split(/(\*\*[^*\n]+\*\*|\*[^*\s][^*\n]*?\*)/g);
  return (
    <>
      {parts.map((p, i) =>
        p.startsWith("**") && p.endsWith("**") && p.length > 4 ? (
          <strong key={i}>{p.slice(2, -2)}</strong>
        ) : p.startsWith("*") && p.endsWith("*") && p.length > 2 ? (
          <em key={i}>{p.slice(1, -1)}</em>
        ) : (
          p
        ),
      )}
    </>
  );
}

/** Answer text with citation chips and flagged quotes: red when the words are in no passage,
 * amber when they are the interviewer's words from the turn given with the passage. */
function AnswerText({
  text,
  failed,
  asked,
  count,
  onCite,
}: {
  text: string;
  failed: string[];
  asked: string[];
  count: number;
  onCite: (n: number) => void;
}) {
  const marker = String.raw`\[\d+(?:\s*(?:,|–|-)\s*\d+)*\]`;
  const flagged = [...asked, ...failed];
  const fromInterviewer = new Set(asked);
  const pattern = new RegExp(flagged.length ? `(${marker}|${flagged.map(escapeRegExp).join("|")})` : `(${marker})`, "g");
  return (
    <div className="space-y-3 text-[15px] leading-relaxed">
      {text.split(/\n{2,}/).map((para, pi) => (
        <p key={pi} className="whitespace-pre-line">
          {para.split(pattern).map((part, i): ReactNode => {
            if (i % 2 === 0) return <Inline key={i} text={part} />;
            if (part.startsWith("[")) {
              return markerNumbers(part).map((n) => (
                <button
                  key={`${i}-${n}`}
                  onClick={() => onCite(n)}
                  title={n > count ? "This number matches no passage" : `Show passage ${n}`}
                  className={`mx-0.5 inline-flex h-5 min-w-5 items-center justify-center rounded px-1 align-[1px] text-[11px] font-semibold ${
                    n > count
                      ? "bg-rose-100 text-rose-800 dark:bg-rose-500/20 dark:text-rose-300"
                      : "bg-teal-100 text-teal-900 hover:bg-teal-200 dark:bg-teal-500/20 dark:text-teal-200"
                  }`}
                >
                  {n}
                </button>
              ));
            }
            const interviewer = fromInterviewer.has(part);
            return (
              <span
                key={i}
                title={interviewer ? "These words are the interviewer's, from the turn before the passage" : "These words differ from the transcript"}
                className={`underline decoration-wavy decoration-1 underline-offset-4 ${interviewer ? "decoration-amber-500" : "decoration-rose-500"}`}
              >
                <Inline text={part} />
              </span>
            );
          })}
        </p>
      ))}
    </div>
  );
}

export function Ask() {
  const { projectId = "" } = useParams();
  const [params, setParams] = useSearchParams();
  const savedId = Number(params.get("id")) || null;
  const qc = useQueryClient();
  const [draft, setDraft] = useState("");
  const [selected, setSelected] = useState<number[]>([]);
  const [includeInterviewer, setIncludeInterviewer] = useState(false);
  const [mode, setMode] = useState<Mode>("ask");
  const [run, setRun] = useState<Run>(EMPTY_RUN);
  const [active, setActive] = useState<number | null>(null);
  const abort = useRef<AbortController | null>(null);

  const interviews = useQuery({ queryKey: ["interviews", projectId], queryFn: () => api.interviews(projectId) });
  const history = useQuery({ queryKey: ["queries", projectId], queryFn: () => api.queries(projectId) });
  const saved = useQuery({
    queryKey: ["query", projectId, savedId],
    queryFn: () => api.query(projectId, savedId!),
    enabled: savedId != null && savedId !== run.queryId,
  });

  useEffect(() => {
    const q = saved.data;
    if (!q || run.running) return;
    const savedMode: Mode = q.mode === "sweep" ? "sweep" : "ask";
    setMode(savedMode);
    setRun({
      ...EMPTY_RUN,
      question: q.question,
      mode: savedMode,
      sweep:
        q.plan?.interviews?.map((i) => ({ code: i.code, title: "", state: "done" as const, points: i.points, cached: false })) ?? null,
      plan: q.plan ?? null,
      passages: q.passages ?? [],
      coverage: q.coverage ?? [],
      answer: q.answer ?? "",
      verification: q.verification ?? null,
      stats: q.stats ?? null,
      queryId: q.id,
    });
    setDraft(q.question);
  }, [saved.data]); // eslint-disable-line react-hooks/exhaustive-deps

  const pin = useMutation({
    mutationFn: ({ id, pinned }: { id: number; pinned: boolean }) => api.pinQuery(projectId, id, pinned),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["queries", projectId] }),
  });
  const remove = useMutation({
    mutationFn: (id: number) => api.deleteQuery(projectId, id),
    onSuccess: (_, id) => {
      qc.invalidateQueries({ queryKey: ["queries", projectId] });
      if (id === run.queryId) {
        setRun(EMPTY_RUN);
        setParams({});
      }
    },
  });

  async function submit() {
    const question = draft.trim();
    if (!question || run.running) return;
    abort.current?.abort();
    const controller = new AbortController();
    abort.current = controller;
    setActive(null);
    setParams({});
    setRun({ ...EMPTY_RUN, question, mode, running: true, status: "Starting", startedAt: Date.now() });
    const update = (patch: Partial<Run> | ((r: Run) => Partial<Run>)) =>
      setRun((r) => ({ ...r, ...(typeof patch === "function" ? patch(r) : patch) }));
    const setCard = (code: string, patch: Partial<SweepCard>) =>
      update((r) => ({ sweep: r.sweep?.map((c) => (c.code === code ? { ...c, ...patch } : c)) ?? null }));
    const interview_ids = selected.length ? selected : undefined;
    const stream = (onEvent: (e: AskEvent) => void) =>
      mode === "sweep"
        ? sweepStream(projectId, { question, interview_ids }, onEvent, controller.signal)
        : askStream(projectId, { question, interview_ids, include_interviewer: includeInterviewer }, onEvent, controller.signal);
    try {
      await stream(
        (e) => {
          if (e.type === "status") {
            update({ status: e.text, stage: e.stage ?? null });
            if (e.stage === "read" && e.code) setCard(e.code, { state: "reading" });
          } else if (e.type === "sweep_start")
            update({
              plan: { queries: [], question_type: "sweep" },
              sweep: e.interviews.map((i) => ({ code: i.code, title: i.title, state: "waiting", points: 0, cached: false })),
            });
          else if (e.type === "finding") setCard(e.code, { state: "done", points: e.points.length, cached: e.cached });
          else if (e.type === "plan") update({ plan: { queries: e.queries, question_type: e.question_type } });
          else if (e.type === "sources") update({ passages: e.passages, coverage: e.coverage });
          else if (e.type === "token") update((r) => ({ answer: r.answer + e.text }));
          else if (e.type === "done") {
            update({ verification: e.verification, stats: e.stats, queryId: e.query_id, status: null });
            qc.invalidateQueries({ queryKey: ["queries", projectId] });
            setParams({ id: String(e.query_id) });
          } else if (e.type === "error") update({ error: e.message, status: null });
        },
      );
    } catch (err) {
      if (!controller.signal.aborted) update({ error: err instanceof Error ? err.message : String(err) });
    } finally {
      update({ running: false, status: null });
      qc.invalidateQueries({ queryKey: ["answer-model"] });
    }
  }

  function cite(n: number) {
    setActive(n);
    document.getElementById(`source-${n}`)?.scrollIntoView({ block: "nearest", behavior: "smooth" });
  }

  const failed = run.verification?.quotes.filter((q) => !q.ok && !q.interviewer).map((q) => q.text) ?? [];
  const asked = run.verification?.quotes.filter((q) => !q.ok && q.interviewer).map((q) => q.text) ?? [];
  const used = run.coverage.filter((c) => c.results > 0);
  const silent = run.coverage.filter((c) => c.candidates === 0);

  return (
    <div>
      <PageHeader title="Ask" subtitle="Answers written from the interview passages, with every claim linked to its source" />
      <div className="grid gap-6 px-6 py-5 sm:px-8 xl:grid-cols-[minmax(0,1fr)_24rem]">
        <div className="min-w-0 space-y-5">
          <form
            onSubmit={(e) => {
              e.preventDefault();
              submit();
            }}
            className="space-y-3"
          >
            <div className="flex flex-wrap items-center gap-3">
              <div role="radiogroup" aria-label="Mode" className="inline-flex rounded-md ring-1 ring-stone-300 dark:ring-stone-700">
                {(["ask", "sweep"] as Mode[]).map((m) => (
                  <button
                    type="button"
                    key={m}
                    role="radio"
                    aria-checked={mode === m}
                    onClick={() => setMode(m)}
                    className={`px-3 py-1.5 text-sm first:rounded-l-md last:rounded-r-md ${
                      mode === m
                        ? "bg-stone-800 text-white dark:bg-stone-200 dark:text-stone-900"
                        : "text-stone-600 hover:bg-stone-100 dark:text-stone-400 dark:hover:bg-stone-800"
                    }`}
                  >
                    {m === "ask" ? "Ask" : "Sweep every interview"}
                  </button>
                ))}
              </div>
              <span className="max-w-xl text-xs text-stone-500">{MODE_INFO[mode]}</span>
            </div>
            <textarea
              value={draft}
              onChange={(e) => setDraft(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === "Enter" && (e.metaKey || e.ctrlKey)) submit();
              }}
              rows={3}
              placeholder="How do participants explain the meaning of the colours associated with the four directions?"
              className="w-full resize-y rounded-lg border-0 bg-white px-4 py-3 text-[15px] ring-1 ring-stone-300 placeholder:text-stone-400 focus:ring-2 focus:ring-teal-600 dark:bg-stone-900 dark:ring-stone-700"
            />
            <div className="flex flex-wrap items-center gap-3">
              <Button variant="primary" type="submit" disabled={!draft.trim() || run.running}>
                {run.running ? <Spinner /> : null} {mode === "sweep" ? "Sweep" : "Ask"}
              </Button>
              {run.running && (
                <Button variant="ghost" onClick={() => abort.current?.abort()}>
                  Stop
                </Button>
              )}
              {mode === "ask" && (
                <label className="inline-flex items-center gap-1.5 text-sm text-stone-600 dark:text-stone-400">
                  <input
                    type="checkbox"
                    checked={includeInterviewer}
                    onChange={(e) => setIncludeInterviewer(e.target.checked)}
                    className="accent-teal-700"
                  />
                  Include interviewer turns
                </label>
              )}
              <span className="text-xs text-stone-400">Ctrl+Enter to ask</span>
            </div>
            {!run.running && <AnswerModelStatus />}
            {interviews.data && interviews.data.length > 1 && (
              <div className="flex flex-wrap items-center gap-1.5">
                <span className="mr-1 text-xs text-stone-500">Interviews</span>
                {interviews.data.map((i) => {
                  const on = selected.includes(i.id);
                  return (
                    <button
                      type="button"
                      key={i.id}
                      title={i.title}
                      onClick={() => setSelected((s) => (on ? s.filter((x) => x !== i.id) : [...s, i.id]))}
                      className={`rounded-full px-2.5 py-0.5 font-mono text-xs ring-1 ring-inset ${
                        on
                          ? "bg-teal-700 text-white ring-teal-700 dark:bg-teal-600"
                          : "text-stone-600 ring-stone-300 hover:bg-stone-100 dark:text-stone-400 dark:ring-stone-700 dark:hover:bg-stone-800"
                      }`}
                    >
                      {i.code}
                    </button>
                  );
                })}
                {selected.length > 0 && (
                  <button type="button" onClick={() => setSelected([])} className="ml-1 text-xs text-teal-700 hover:underline dark:text-teal-400">
                    All interviews
                  </button>
                )}
              </div>
            )}
          </form>

          {(run.question || run.running) && (
            <section className="rounded-xl bg-white p-5 ring-1 ring-stone-200 dark:bg-stone-900 dark:ring-stone-800">
              <h2 className="text-base font-semibold">{run.question}</h2>
              {run.plan && (
                <div className="mt-2 flex flex-wrap items-center gap-1.5 text-xs text-stone-500">
                  <span>
                    {QUESTION_TYPE[run.plan.question_type] ?? run.plan.question_type}
                    {run.plan.queries.length > 0 && ". Searched"}
                  </span>
                  {run.plan.queries.map((q) => (
                    <span key={q} className="rounded-full bg-stone-100 px-2 py-0.5 text-stone-700 dark:bg-stone-800 dark:text-stone-300">
                      {q}
                    </span>
                  ))}
                </div>
              )}
              {run.sweep && (
                <div className="mt-3 flex flex-wrap gap-1.5">
                  {run.sweep.map((c) => (
                    <span
                      key={c.code}
                      title={c.title}
                      className={`inline-flex items-center gap-1.5 rounded-md px-2 py-1 font-mono text-xs ring-1 ring-inset ${
                        c.state === "reading"
                          ? "bg-amber-50 text-amber-900 ring-amber-300 dark:bg-amber-500/10 dark:text-amber-200 dark:ring-amber-500/40"
                          : c.state === "done" && c.points
                            ? "bg-teal-50 text-teal-900 ring-teal-200 dark:bg-teal-500/15 dark:text-teal-200 dark:ring-teal-500/30"
                            : "text-stone-500 ring-stone-200 dark:ring-stone-700"
                      }`}
                    >
                      {c.state === "reading" && <Spinner className="size-3" />}
                      {c.code}
                      {c.state === "done" && (c.points ? ` · ${c.points} point${c.points === 1 ? "" : "s"}` : " · nothing")}
                      {c.cached && <span className="text-[10px] opacity-60">cached</span>}
                    </span>
                  ))}
                </div>
              )}
              {run.running && !run.error && <RunProgress run={run} />}
              <div className="mt-4">
                {run.answer && <AnswerText text={run.answer} failed={failed} asked={asked} count={run.passages.length} onCite={cite} />}
              </div>
              <ErrorNote error={run.error} />
              {run.verification && <VerificationNote v={run.verification} stats={run.stats} />}
            </section>
          )}

          <History
            items={history.data ?? []}
            current={run.queryId}
            onOpen={(id) => setParams({ id: String(id) })}
            onPin={(id, pinned) => pin.mutate({ id, pinned })}
            onDelete={(id) => window.confirm("Remove this question and its answer from the history?") && remove.mutate(id)}
          />
        </div>

        {run.passages.length > 0 && (
          <aside className="space-y-4">
            <div>
              <h2 className="text-xs font-medium tracking-wider text-stone-500 uppercase">Sources</h2>
              <p className="mt-1 text-sm text-stone-600 dark:text-stone-400">
                {run.passages.length} passages from {used.length} of {run.coverage.length} interviews
                {silent.length > 0 && `. No relevant passage found in ${silent.map((c) => c.code).join(", ")}`}.
              </p>
              <div className="mt-2 flex flex-wrap gap-1">
                {used.map((c) => (
                  <span key={c.interview_id} title={c.title} className="rounded bg-teal-50 px-1.5 py-0.5 font-mono text-[11px] text-teal-900 dark:bg-teal-500/15 dark:text-teal-200">
                    {c.code} · {c.results}
                  </span>
                ))}
              </div>
            </div>
            <ol className="space-y-2">
              {run.passages.map((p) => {
                const cited = run.verification ? run.verification.cited.includes(p.n) : true;
                return (
                  <li
                    key={p.n}
                    id={`source-${p.n}`}
                    className={`scroll-mt-4 rounded-lg p-3 text-sm ring-1 transition ${
                      active === p.n
                        ? "bg-amber-50 ring-amber-300 dark:bg-amber-500/10 dark:ring-amber-500/40"
                        : "bg-white ring-stone-200 dark:bg-stone-900 dark:ring-stone-800"
                    } ${cited ? "" : "opacity-60"}`}
                  >
                    <div className="flex flex-wrap items-center gap-x-2 gap-y-0.5 text-xs">
                      <span className="inline-flex h-5 min-w-5 items-center justify-center rounded bg-teal-100 px-1 font-semibold text-teal-900 dark:bg-teal-500/20 dark:text-teal-200">
                        {p.n}
                      </span>
                      <span className="font-medium">{p.pseudonym}</span>
                      <span className="font-mono text-stone-500">{p.code}</span>
                      <span className="font-mono text-stone-400">{clock(p.start_s)}</span>
                      {!cited && <span className="text-stone-400">not cited</span>}
                      <Link
                        to={`/p/${projectId}/i/${p.interview_id}?turn=${p.turn_first}${p.turn_last !== p.turn_first ? `&to=${p.turn_last}` : ""}`}
                        className="ml-auto text-teal-700 hover:underline dark:text-teal-400"
                      >
                        Transcript →
                      </Link>
                    </div>
                    {p.question && <p className="mt-1.5 line-clamp-2 text-xs text-stone-500 italic">Q. {p.question}</p>}
                    {p.summary && <p className="mt-1.5 text-xs text-stone-500 italic">{p.summary}</p>}
                    <p className={`mt-1 leading-relaxed ${active === p.n ? "" : "line-clamp-6"}`}>
                      {p.quote && active !== p.n ? `“${p.quote}”` : p.text}
                    </p>
                  </li>
                );
              })}
            </ol>
          </aside>
        )}
      </div>
    </div>
  );
}

/** Stages of the running question, with the interviews read during a sweep. */
function RunProgress({ run }: { run: Run }) {
  const stages = STAGES[run.mode];
  const current = Math.max(0, stages.findIndex((s) => s.key === run.stage));
  const elapsed = useElapsed(run.startedAt);
  const cards = run.sweep ?? [];
  const read = cards.filter((c) => c.state === "done").length;
  const reading = run.stage === "read" && cards.length > 0;
  return (
    <div className="mt-4">
      <StageProgress stages={stages.map((s) => s.label)} current={current} value={reading ? read / cards.length : null} />
      <p className="mt-2 text-sm text-stone-500 tabular-nums">
        {run.status}
        {reading && ` · ${read} of ${cards.length} interviews read`}
        {elapsed != null && elapsed >= 1 && ` · ${seconds(elapsed)}`}
      </p>
      {run.stage === "load" && (
        <p className="mt-1 text-xs text-stone-400">
          The model stays in memory for 30 minutes after the last question, so later questions skip this step.
        </p>
      )}
    </div>
  );
}

/** Whether the answer model sits in memory, and why this model. Opening the page starts loading it. */
function AnswerModelStatus() {
  const qc = useQueryClient();
  const state = useQuery({
    queryKey: ["answer-model"],
    queryFn: api.answerModel,
    refetchInterval: (q) => (q.state.data?.state === "loading" ? 2000 : false),
  });
  const load = useMutation({
    mutationFn: api.loadAnswerModel,
    onSuccess: (data) => qc.setQueryData(["answer-model"], data),
  });
  const toRecommended = useMutation({
    mutationFn: () => api.saveModels({ generator: "" }),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ["system"] });
      load.mutate();
    },
  });
  useEffect(() => {
    load.mutate();
  }, []); // eslint-disable-line react-hooks/exhaustive-deps
  const s = state.data;
  const since = useMemo(() => (s?.elapsed != null ? Date.now() - s.elapsed * 1000 : null), [s?.state, s?.model]); // eslint-disable-line react-hooks/exhaustive-deps

  if (!s) return null;
  const why = s.auto
    ? `chosen for this computer (${s.hardware})`
    : `chosen in Settings. The recommended one for this computer is ${s.recommended}`;
  const switchButton = !s.auto && s.recommended !== s.model && (
    <Button onClick={() => toRecommended.mutate()} disabled={toRecommended.isPending}>
      Use {s.recommended}
    </Button>
  );
  if (s.state === "missing")
    return (
      <p className="text-sm text-amber-800 dark:text-amber-300">
        The answer model {s.model} is not on this computer yet.{" "}
        <Link to="/setup" className="font-medium underline underline-offset-2">
          Open Setup
        </Link>{" "}
        to download it.
      </p>
    );
  if (s.state === "loading")
    return (
      <Progress
        className="max-w-md"
        label={`Loading ${s.model} into memory`}
        detail="the first question waits for it"
        value={null}
        since={since}
      />
    );
  if (s.state === "ready")
    return (
      <p className="flex items-start gap-1.5 text-xs text-stone-500">
        <span className="mt-1 size-2 shrink-0 rounded-full bg-emerald-500" aria-hidden />
        <span>
          {s.model} is in memory
          {s.context < 32768 && ` with a ${Math.round(s.context / 1024)}K context window, the size that fitted the free memory`}
          , {why}.
        </span>
      </p>
    );
  if (s.state === "error")
    return (
      <div className="space-y-2">
        <ErrorNote error={s.error} />
        <div className="flex flex-wrap gap-2">
          <Button onClick={() => load.mutate()} disabled={load.isPending}>
            Load again
          </Button>
          {switchButton}
        </div>
      </div>
    );
  return (
    <p className="text-xs text-stone-500">
      Answer model {s.model}, {why}.
    </p>
  );
}

function VerificationNote({ v, stats }: { v: Verification; stats: AskStats | null }) {
  const parts: string[] = [];
  const total = v.quotes.length;
  const asked = v.quotes_interviewer ?? 0;
  const differ = v.quotes_failed - asked;
  if (total) {
    if (!v.quotes_failed) parts.push(`All ${total} quotes match the transcripts`);
    if (asked) parts.push(`${asked} of ${total} quotes ${asked === 1 ? "is" : "are"} the interviewer's words (amber underline)`);
    if (differ) parts.push(`${differ} of ${total} quotes ${differ === 1 ? "differs" : "differ"} from the transcripts (red underline)`);
  }
  parts.push(`${v.cited.length} passage${v.cited.length === 1 ? "" : "s"} cited`);
  if (v.invalid_markers.length) parts.push(`citation numbers ${v.invalid_markers.join(", ")} match no passage`);
  const s = stats?.seconds;
  return (
    <p
      className={`mt-4 border-t border-stone-100 pt-3 text-xs dark:border-stone-800 ${
        differ || v.invalid_markers.length
          ? "text-rose-700 dark:text-rose-400"
          : asked
            ? "text-amber-700 dark:text-amber-400"
            : "text-stone-500"
      }`}
    >
      {parts.join(" · ")}
      {s && (
        <span className="text-stone-400">
          {" "}
          · {s.total} s ({stats?.tokens_per_s ? `${stats.tokens_per_s} tokens per second` : "answer"})
        </span>
      )}
    </p>
  );
}

function History(props: {
  items: { id: number; question: string; created_at: string; pinned: number }[];
  current: number | null;
  onOpen: (id: number) => void;
  onPin: (id: number, pinned: boolean) => void;
  onDelete: (id: number) => void;
}) {
  if (!props.items.length) return null;
  return (
    <section>
      <h2 className="text-xs font-medium tracking-wider text-stone-500 uppercase">Previous questions</h2>
      <ul className="mt-2 divide-y divide-stone-100 rounded-xl bg-white ring-1 ring-stone-200 dark:divide-stone-800 dark:bg-stone-900 dark:ring-stone-800">
        {props.items.map((q) => (
          <li key={q.id} className={`group flex items-center gap-2 px-4 py-2 text-sm ${q.id === props.current ? "bg-stone-50 dark:bg-stone-800/50" : ""}`}>
            <button onClick={() => props.onOpen(q.id)} className="min-w-0 flex-1 truncate text-left hover:text-teal-700 dark:hover:text-teal-400">
              {q.pinned ? "★ " : ""}
              {q.question}
            </button>
            <span className="shrink-0 text-xs text-stone-400">{new Date(q.created_at + "Z").toLocaleDateString()}</span>
            <Button variant="ghost" className="px-1.5 py-0.5 text-xs opacity-0 group-hover:opacity-100 focus:opacity-100" onClick={() => props.onPin(q.id, !q.pinned)}>
              {q.pinned ? "Unpin" : "Pin"}
            </Button>
            <Button variant="danger" className="px-1.5 py-0.5 text-xs opacity-0 group-hover:opacity-100 focus:opacity-100" onClick={() => props.onDelete(q.id)}>
              Remove
            </Button>
          </li>
        ))}
      </ul>
    </section>
  );
}
