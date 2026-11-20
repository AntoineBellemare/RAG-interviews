import { useQuery } from "@tanstack/react-query";
import { useEffect, useState } from "react";
import { Link, useParams, useSearchParams } from "react-router-dom";
import { api, type SearchOptions, type SearchResponse, type SearchResult } from "../api";
import { ErrorNote, PageHeader, Spinner } from "../components/ui";
import { clock } from "../lib/format";

function Marked({ text, spans }: { text: string; spans: [number, number][] }) {
  if (!spans.length) return <>{text}</>;
  const parts: React.ReactNode[] = [];
  let last = 0;
  spans.forEach(([a, b], i) => {
    if (a > last) parts.push(text.slice(last, a));
    parts.push(<mark key={i}>{text.slice(a, b)}</mark>);
    last = b;
  });
  parts.push(text.slice(last));
  return <>{parts}</>;
}

function Toggle({ checked, onChange, label }: { checked: boolean; onChange: (v: boolean) => void; label: string }) {
  return (
    <label className="inline-flex cursor-pointer items-center gap-1.5 text-sm text-stone-600 select-none dark:text-stone-400">
      <input type="checkbox" checked={checked} onChange={(e) => onChange(e.target.checked)} className="accent-teal-700" />
      {label}
    </label>
  );
}

export function Search() {
  const { projectId = "" } = useParams();
  const [params, setParams] = useSearchParams();
  const q = params.get("q") ?? "";
  const [draft, setDraft] = useState(q);
  const [selected, setSelected] = useState<number[]>([]);
  const [includeInterviewer, setIncludeInterviewer] = useState(false);
  const [useDense, setUseDense] = useState(true);
  const [useRerank, setUseRerank] = useState(true);
  const [inspect, setInspect] = useState(false);

  useEffect(() => setDraft(q), [q]);

  const interviews = useQuery({ queryKey: ["interviews", projectId], queryFn: () => api.interviews(projectId) });
  const indexState = useQuery({ queryKey: ["index", projectId], queryFn: () => api.indexState(projectId) });

  const options: SearchOptions = {
    query: q,
    interview_ids: selected.length ? selected : undefined,
    include_interviewer: includeInterviewer,
    use_dense: useDense,
    use_rerank: useRerank,
  };
  const search = useQuery({
    queryKey: ["search", projectId, options],
    queryFn: () => api.search(projectId, options),
    enabled: q.trim().length > 0,
    staleTime: 60_000,
  });

  const idx = indexState.data?.index;

  return (
    <div>
      <PageHeader
        title="Search"
        subtitle={
          idx?.passages
            ? `Keyword and meaning-based search over ${idx.passages} passages, reranked`
            : "Find passages across all interviews"
        }
      />
      <div className="space-y-4 px-6 py-5 sm:px-8">
        {idx && (idx.passages === 0 || idx.stale) && (
          <p className="rounded-md bg-amber-50 px-3 py-2 text-sm text-amber-900 dark:bg-amber-500/10 dark:text-amber-200">
            {idx.passages === 0 ? "The search index is empty." : "The search index is out of date."}{" "}
            <Link to={`/p/${projectId}`} className="font-medium underline">
              Build it in the Library
            </Link>
          </p>
        )}

        <form
          onSubmit={(e) => {
            e.preventDefault();
            if (draft.trim()) setParams({ q: draft.trim() });
          }}
          className="flex gap-2"
        >
          <input
            value={draft}
            onChange={(e) => setDraft(e.target.value)}
            placeholder="What do participants say about the colours of the four directions?"
            className="min-w-0 flex-1 rounded-lg border-0 bg-white px-4 py-2.5 text-[15px] ring-1 ring-stone-300 placeholder:text-stone-400 focus:ring-2 focus:ring-teal-600 dark:bg-stone-900 dark:ring-stone-700"
          />
          <button
            type="submit"
            className="rounded-lg bg-teal-700 px-5 text-sm font-medium text-white hover:bg-teal-800 dark:bg-teal-600 dark:hover:bg-teal-500"
          >
            Search
          </button>
        </form>

        <div className="flex flex-wrap items-center gap-x-5 gap-y-2">
          <Toggle checked={includeInterviewer} onChange={setIncludeInterviewer} label="Include interviewer turns" />
          <Toggle checked={useDense} onChange={setUseDense} label="Meaning-based search" />
          <Toggle checked={useRerank} onChange={setUseRerank} label="Rerank" />
          <Toggle checked={inspect} onChange={setInspect} label="Show ranking details" />
        </div>

        {interviews.data && interviews.data.length > 1 && (
          <div className="flex flex-wrap items-center gap-1.5">
            <span className="mr-1 text-xs text-stone-500">Interviews</span>
            {interviews.data.map((i) => {
              const on = selected.includes(i.id);
              return (
                <button
                  key={i.id}
                  title={i.title}
                  onClick={() => setSelected((s) => (on ? s.filter((x) => x !== i.id) : [...s, i.id]))}
                  className={`rounded-full px-2.5 py-0.5 font-mono text-xs ring-1 ring-inset transition ${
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
              <button onClick={() => setSelected([])} className="ml-1 text-xs text-teal-700 hover:underline dark:text-teal-400">
                All interviews
              </button>
            )}
          </div>
        )}

        <ErrorNote error={search.error} />
        {search.isFetching && (
          <p className="flex items-center gap-2 text-sm text-stone-500">
            <Spinner /> Searching. The first search loads the models, which takes a few seconds.
          </p>
        )}
        {search.data && !search.isFetching && (
          <Results projectId={projectId} data={search.data} inspect={inspect} />
        )}
      </div>
    </div>
  );
}

function Results({ projectId, data, inspect }: { projectId: string; data: SearchResponse; inspect: boolean }) {
  const maxCandidates = Math.max(1, ...data.coverage.map((c) => c.candidates));
  const silent = data.coverage.filter((c) => c.candidates === 0);
  const bridges = Object.entries(data.spelling_bridges);
  return (
    <div className="grid gap-6 lg:grid-cols-[minmax(0,1fr)_18rem]">
      <div className="space-y-3">
        {data.warnings.map((w) => (
          <p key={w} className="text-sm text-amber-800 dark:text-amber-300">
            {w}
          </p>
        ))}
        {data.results.length === 0 && <p className="text-sm text-stone-500">No passage matches this question.</p>}
        {data.results.map((r) => (
          <ResultCard key={r.id} projectId={projectId} r={r} inspect={inspect} />
        ))}
      </div>

      <aside className="space-y-5 text-sm">
        <section>
          <h2 className="text-xs font-medium tracking-wider text-stone-500 uppercase">Interviews</h2>
          <p className="mt-1 text-xs text-stone-500">Results shown, and candidates found before reranking.</p>
          <ul className="mt-2 space-y-1">
            {data.coverage
              .filter((c) => c.candidates > 0)
              .sort((a, b) => b.results - a.results || b.candidates - a.candidates)
              .map((c) => (
                <li key={c.interview_id} className="grid grid-cols-[3rem_1fr_2rem] items-center gap-2" title={c.title}>
                  <span className="font-mono text-xs text-stone-500">{c.code}</span>
                  <span className="relative h-2 rounded-full bg-stone-200 dark:bg-stone-800">
                    <span
                      className="absolute inset-y-0 left-0 rounded-full bg-teal-600/30"
                      style={{ width: `${(c.candidates / maxCandidates) * 100}%` }}
                    />
                    <span
                      className="absolute inset-y-0 left-0 rounded-full bg-teal-600"
                      style={{ width: `${(c.results / maxCandidates) * 100}%` }}
                    />
                  </span>
                  <span className="text-right text-xs tabular-nums">{c.results}</span>
                </li>
              ))}
          </ul>
          {silent.length > 0 && (
            <p className="mt-2 text-xs text-stone-500">
              No candidate in {silent.map((c) => c.code).join(", ")}
            </p>
          )}
        </section>

        {(data.expansions.length > 0 || bridges.length > 0) && (
          <section>
            <h2 className="text-xs font-medium tracking-wider text-stone-500 uppercase">Spellings searched</h2>
            <ul className="mt-2 space-y-1.5 text-xs">
              {data.expansions.map((e) => (
                <li key={e.id}>
                  <span className="font-medium">{e.canonical}</span>{" "}
                  <span className="text-stone-500">{e.forms.join(" · ")}</span>
                </li>
              ))}
              {bridges.map(([word, forms]) => (
                <li key={word}>
                  <span className="font-medium">{word}</span> <span className="text-stone-500">also {forms.join(" · ")}</span>
                </li>
              ))}
            </ul>
          </section>
        )}

        {inspect && (
          <section className="text-xs text-stone-500">
            <h2 className="font-medium tracking-wider uppercase">Pipeline</h2>
            <p className="mt-1">
              {data.counts.passages} passages searched · {data.counts.bm25} keyword hits · {data.counts.dense} meaning hits ·{" "}
              {data.counts.fused} candidates after fusion
            </p>
            <p className="mt-1">
              {Object.entries(data.timings)
                .map(([k, v]) => `${k} ${v} ms`)
                .join(" · ")}
            </p>
          </section>
        )}
      </aside>
    </div>
  );
}

function ResultCard({ projectId, r, inspect }: { projectId: string; r: SearchResult; inspect: boolean }) {
  const range = r.turn_last !== r.turn_first ? `&to=${r.turn_last}` : "";
  return (
    <article className="rounded-xl bg-white p-4 ring-1 ring-stone-200 dark:bg-stone-900 dark:ring-stone-800">
      <div className="flex flex-wrap items-center gap-x-2.5 gap-y-1 text-sm">
        <span className="w-5 text-xs text-stone-400 tabular-nums">{r.rank}</span>
        <span className="font-mono text-xs text-stone-500">{r.code}</span>
        <span className="max-w-[16rem] truncate text-stone-600 dark:text-stone-400">{r.title}</span>
        <span className="rounded-full bg-indigo-50 px-2 py-0.5 text-xs font-medium text-indigo-800 dark:bg-indigo-500/15 dark:text-indigo-200">
          {r.pseudonym}
          {r.role === "interviewer" ? " (interviewer)" : ""}
        </span>
        <span className="font-mono text-xs text-stone-400">{clock(r.start_s)}</span>
        <Link
          to={`/p/${projectId}/i/${r.interview_id}?turn=${r.turn_first}${range}`}
          className="ml-auto text-xs text-teal-700 hover:underline dark:text-teal-400"
        >
          Open in transcript →
        </Link>
      </div>
      {r.question && (
        <p className="mt-2 line-clamp-2 text-sm text-stone-500 italic dark:text-stone-400">Q. {r.question}</p>
      )}
      <p className="mt-1.5 text-[15px] leading-relaxed">
        <Marked text={r.text} spans={r.highlights} />
      </p>
      {inspect && (
        <p className="mt-2 font-mono text-[11px] text-stone-500">
          keyword {r.ranks.bm25 ? `#${r.ranks.bm25} (${r.ranks.bm25_score})` : "none"} · meaning{" "}
          {r.ranks.dense ? `#${r.ranks.dense} (${r.ranks.dense_score})` : "none"} · fused #{r.ranks.fused}
          {r.ranks.rerank_score != null && ` · rerank ${r.ranks.rerank_score}`}
        </p>
      )}
    </article>
  );
}
