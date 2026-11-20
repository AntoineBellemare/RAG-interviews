import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useRef, useState } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";
import { api, type InterviewSummary, type UploadResult } from "../api";
import { JobProgress } from "../components/JobProgress";
import { Badge, Button, ErrorNote, PageHeader, Progress, Spinner } from "../components/ui";
import { duration, num, storageSet } from "../lib/format";
import { speakerStyles } from "../lib/speakers";

const ACCEPT = ".json,.srt,.vtt,.txt,.md,.docx,.html,.htm";

export function Library() {
  const { projectId = "" } = useParams();
  const qc = useQueryClient();
  const [results, setResults] = useState<UploadResult[]>([]);
  const [importing, setImporting] = useState<{ done: number; total: number; name: string; since: number } | null>(null);

  useEffect(() => storageSet("lastProject", projectId), [projectId]);

  const project = useQuery({ queryKey: ["project", projectId], queryFn: () => api.project(projectId) });
  const interviews = useQuery({ queryKey: ["interviews", projectId], queryFn: () => api.interviews(projectId) });

  const refresh = () => {
    qc.invalidateQueries({ queryKey: ["interviews", projectId] });
    qc.invalidateQueries({ queryKey: ["project", projectId] });
    qc.invalidateQueries({ queryKey: ["projects"] });
  };
  const upload = useMutation({
    // One file per request, so the page can count them and each file shows up as soon as it is read.
    mutationFn: async (files: File[]) => {
      const out: UploadResult[] = [];
      const since = Date.now();
      try {
        for (const [i, file] of files.entries()) {
          setImporting({ done: i, total: files.length, name: file.name, since });
          out.push(...(await api.upload(projectId, [file])).results);
          refresh();
        }
      } finally {
        setImporting(null);
      }
      return { results: out };
    },
    onSuccess: (data) => {
      setResults(data.results);
      refresh();
    },
  });
  const remove = useMutation({ mutationFn: (id: number) => api.deleteInterview(projectId, id), onSuccess: refresh });

  const list = interviews.data ?? [];
  const totalSeconds = list.reduce((s, i) => s + (i.duration_s ?? 0), 0);
  const totalWords = list.reduce((s, i) => s + i.word_count, 0);
  const unchecked = list.filter((i) => i.status === "needs_speakers").length;

  return (
    <div>
      <PageHeader
        title={project.data?.name ?? " "}
        subtitle={
          list.length
            ? `${list.length} interview${list.length === 1 ? "" : "s"} · ${duration(totalSeconds)} · ${num(totalWords)} words`
            : "Upload transcripts to start"
        }
      />
      <div className="space-y-6 px-6 py-6 sm:px-8">
        <ErrorNote error={project.error ?? interviews.error} />
        {list.length > 0 && <IndexPanel projectId={projectId} />}
        <UploadZone busy={upload.isPending} onFiles={(files) => upload.mutate(files)} />
        {importing && importing.total > 1 && (
          <Progress
            label={`Reading ${importing.name}`}
            detail={`file ${importing.done + 1} of ${importing.total}`}
            value={importing.done / importing.total}
            since={importing.since}
          />
        )}
        <ErrorNote error={upload.error} />
        {results.length > 0 && <UploadResults results={results} onDismiss={() => setResults([])} />}

        {unchecked > 0 && (
          <p className="rounded-md bg-amber-50 px-3 py-2 text-sm text-amber-900 dark:bg-amber-500/10 dark:text-amber-200">
            {unchecked} interview{unchecked === 1 ? "" : "s"} still need{unchecked === 1 ? "s" : ""} a speaker check.
            Speaker roles decide whose words count as answers.
          </p>
        )}

        {interviews.isLoading ? (
          <Spinner className="text-stone-400" />
        ) : (
          list.length > 0 && (
            <InterviewTable
              projectId={projectId}
              interviews={list}
              onDelete={(i) => {
                if (window.confirm(`Remove ${i.code} "${i.title}" from this project? Its uploaded file is deleted too.`)) {
                  remove.mutate(i.id);
                }
              }}
            />
          )
        )}
        <ErrorNote error={remove.error} />
      </div>
    </div>
  );
}

function IndexPanel({ projectId }: { projectId: string }) {
  const qc = useQueryClient();
  const state = useQuery({
    queryKey: ["index", projectId],
    queryFn: () => api.indexState(projectId),
    refetchInterval: (q) => (q.state.data?.job?.state === "running" ? 1000 : false),
  });
  const build = useMutation({
    mutationFn: () => api.buildIndex(projectId),
    onSuccess: (data) => qc.setQueryData(["index", projectId], data),
  });
  const context = useMutation({
    mutationFn: () => api.writeContext(projectId),
    onSuccess: (data) => qc.setQueryData(["index", projectId], data),
  });
  const jobState = state.data?.job?.state;
  const previous = useRef(jobState);
  useEffect(() => {
    if (previous.current === "running" && jobState === "done") {
      for (const key of ["interviews", "lexicon", "candidates", "search"]) qc.invalidateQueries({ queryKey: [key, projectId] });
    }
    previous.current = jobState;
  }, [jobState, projectId, qc]);

  const idx = state.data?.index;
  const job = state.data?.job;
  const running = job?.state === "running";
  let status = "";
  if (running) status = "";
  else if (!idx?.passages) status = "Build the search index to search these interviews.";
  else if (idx.stale) status = `Out of date since the last change. The current index holds ${idx.passages} passages.`;
  else
    status = `Up to date · ${idx.passages} passages · ${idx.embedder} · built ${
      idx.built_at ? new Date(idx.built_at).toLocaleString() : ""
    }`;

  return (
    <div className="flex flex-wrap items-center gap-4 rounded-xl bg-white px-4 py-3 ring-1 ring-stone-200 dark:bg-stone-900 dark:ring-stone-800">
      <div className="min-w-0 flex-1">
        <div className="flex items-center gap-2 text-sm font-medium">
          Search index
          {idx && !running && (idx.passages && !idx.stale ? <Badge tone="good">Ready</Badge> : <Badge tone="warn">Needs a build</Badge>)}
        </div>
        {status && <div className="mt-0.5 text-sm text-stone-500 dark:text-stone-400">{status}</div>}
        {running && <JobProgress job={job} unit="passages" className="mt-2" />}
        {job?.state === "error" && <ErrorNote error={job.error} />}
        <ErrorNote error={build.error ?? context.error} />
        {!running && idx && idx.passages > 0 && !idx.stale && (
          <div className="mt-2 text-xs text-stone-500 dark:text-stone-400">
            Passage context: {idx.with_context} of {idx.passages} passages.{" "}
            {idx.with_context < idx.passages &&
              "The answer model writes one sentence per passage situating it in its interview, which sharpens search. It takes a few seconds per passage."}
          </div>
        )}
      </div>
      <div className="flex flex-col gap-2">
        <Button variant={idx?.stale || !idx?.passages ? "primary" : "secondary"} onClick={() => build.mutate()} disabled={running || build.isPending}>
          {running ? <Spinner /> : null} {idx?.passages ? "Rebuild index" : "Build index"}
        </Button>
        {idx && idx.passages > 0 && !idx.stale && idx.with_context < idx.passages && (
          <Button onClick={() => context.mutate()} disabled={running || context.isPending}>
            Write passage context
          </Button>
        )}
      </div>
    </div>
  );
}

function UploadZone({ busy, onFiles }: { busy: boolean; onFiles: (files: File[]) => void }) {
  const [over, setOver] = useState(false);
  const input = useRef<HTMLInputElement>(null);
  return (
    <div
      onDragOver={(e) => {
        e.preventDefault();
        setOver(true);
      }}
      onDragLeave={() => setOver(false)}
      onDrop={(e) => {
        e.preventDefault();
        setOver(false);
        const files = Array.from(e.dataTransfer.files);
        if (files.length && !busy) onFiles(files);
      }}
      className={`rounded-xl border-2 border-dashed px-6 py-8 text-center transition-colors ${
        over ? "border-teal-600 bg-teal-50/70 dark:bg-teal-500/10" : "border-stone-300 dark:border-stone-700"
      }`}
    >
      <p className="flex items-center justify-center gap-2 text-sm font-medium">
        {busy ? (
          <>
            <Spinner className="text-teal-700" /> Reading transcripts…
          </>
        ) : (
          "Drop transcript files here"
        )}
      </p>
      <p className="mx-auto mt-1 max-w-md text-xs text-stone-500 dark:text-stone-400">
        WhisperX JSON and noScribe HTML exports give the best results. The app also reads .srt, .vtt, .txt, .md,
        .docx and other .html files with “Speaker: text” lines.
      </p>
      <Button className="mt-4" onClick={() => input.current?.click()} disabled={busy}>
        Choose files
      </Button>
      <input
        ref={input}
        type="file"
        multiple
        hidden
        accept={ACCEPT}
        onChange={(e) => {
          const files = Array.from(e.target.files ?? []);
          e.target.value = "";
          if (files.length) onFiles(files);
        }}
      />
    </div>
  );
}

function UploadResults({ results, onDismiss }: { results: UploadResult[]; onDismiss: () => void }) {
  const ok = results.filter((r) => r.ok).length;
  return (
    <div className="rounded-lg bg-white p-4 text-sm ring-1 ring-stone-200 dark:bg-stone-900 dark:ring-stone-800">
      <div className="flex items-center justify-between">
        <span className="font-medium">
          {ok} of {results.length} file{results.length === 1 ? "" : "s"} imported
        </span>
        <Button variant="ghost" onClick={onDismiss}>
          Close
        </Button>
      </div>
      <ul className="mt-2 space-y-1">
        {results
          .filter((r) => !r.ok)
          .map((r) => (
            <li key={r.file} className="text-rose-700 dark:text-rose-400">
              <span className="font-medium">{r.file}</span> · {r.error}
            </li>
          ))}
      </ul>
    </div>
  );
}

function InterviewTable({
  projectId,
  interviews,
  onDelete,
}: {
  projectId: string;
  interviews: InterviewSummary[];
  onDelete: (i: InterviewSummary) => void;
}) {
  const navigate = useNavigate();
  return (
    <div className="overflow-x-auto rounded-xl bg-white ring-1 ring-stone-200 dark:bg-stone-900 dark:ring-stone-800">
      <table className="w-full text-left text-sm">
        <thead className="border-b border-stone-200 text-xs text-stone-500 dark:border-stone-800">
          <tr>
            <th className="px-4 py-2.5 font-medium">Code</th>
            <th className="px-4 py-2.5 font-medium">Interview</th>
            <th className="px-4 py-2.5 font-medium">Speakers</th>
            <th className="px-4 py-2.5 text-right font-medium">Length</th>
            <th className="px-4 py-2.5 text-right font-medium">Words</th>
            <th className="px-4 py-2.5 font-medium">Status</th>
            <th className="px-2 py-2.5" />
          </tr>
        </thead>
        <tbody className="divide-y divide-stone-100 dark:divide-stone-800">
          {interviews.map((i) => {
            const styles = speakerStyles(i.speakers);
            return (
              <tr
                key={i.id}
                onClick={() => navigate(`/p/${projectId}/i/${i.id}`)}
                className="cursor-pointer hover:bg-stone-50 dark:hover:bg-stone-800/50"
              >
                <td className="px-4 py-3 font-mono text-xs text-stone-500">{i.code}</td>
                <td className="max-w-xs px-4 py-3">
                  <Link
                    to={`/p/${projectId}/i/${i.id}`}
                    onClick={(e) => e.stopPropagation()}
                    className="font-medium hover:text-teal-700 dark:hover:text-teal-400"
                  >
                    {i.title}
                  </Link>
                  <div className="truncate text-xs text-stone-400">
                    {i.source_file} · {i.turn_count} turns
                    {i.passage_count ? ` · ${i.passage_count} passages` : ""}
                  </div>
                </td>
                <td className="px-4 py-3">
                  <div className="flex flex-wrap gap-x-3 gap-y-1">
                    {i.speakers.map((s) => (
                      <span key={s.label} className="inline-flex items-center gap-1.5 text-xs">
                        <span className={`size-2 rounded-full ${styles[s.label].dot}`} />
                        {s.pseudonym}
                      </span>
                    ))}
                  </div>
                </td>
                <td className="px-4 py-3 text-right tabular-nums">{duration(i.duration_s)}</td>
                <td className="px-4 py-3 text-right tabular-nums">{num(i.word_count)}</td>
                <td className="px-4 py-3">
                  {i.status === "needs_speakers" ? (
                    <Link to={`/p/${projectId}/i/${i.id}/speakers`} onClick={(e) => e.stopPropagation()}>
                      <Badge tone="warn">Check speakers</Badge>
                    </Link>
                  ) : (
                    <Badge tone="good">Ready</Badge>
                  )}
                </td>
                <td className="px-2 py-3 text-right">
                  <Button
                    variant="danger"
                    className="px-2 text-xs"
                    onClick={(e) => {
                      e.stopPropagation();
                      onDelete(i);
                    }}
                  >
                    Remove
                  </Button>
                </td>
              </tr>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}
