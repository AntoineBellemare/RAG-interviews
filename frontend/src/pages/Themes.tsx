import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useRef, useState } from "react";
import { Link, useParams, useSearchParams } from "react-router-dom";
import { api, type ThemeCode, type ThemesOverview } from "../api";
import { JobProgress } from "../components/JobProgress";
import { Badge, Button, Card, ErrorNote, PageHeader, Spinner } from "../components/ui";
import { clock } from "../lib/format";

const field =
  "rounded-md border-0 bg-white px-2 py-1.5 text-sm ring-1 ring-stone-300 placeholder:text-stone-400 dark:bg-stone-950 dark:ring-stone-700";

type Selection = { codeId: number; interviewId?: number } | null;

export function Themes() {
  const { projectId = "" } = useParams();
  const qc = useQueryClient();
  const key = ["themes", projectId];
  const themes = useQuery({
    queryKey: key,
    queryFn: () => api.themes(projectId),
    refetchInterval: (q) => (q.state.data?.job?.state === "running" ? 2000 : false),
  });
  // The selected theme (and interview) live in the address, so a view can be linked.
  const [params, setParams] = useSearchParams();
  const selection: Selection = params.get("theme")
    ? { codeId: Number(params.get("theme")), interviewId: params.get("interview") ? Number(params.get("interview")) : undefined }
    : null;
  const setSelection = (s: Selection) =>
    setParams(s ? { theme: String(s.codeId), ...(s.interviewId != null ? { interview: String(s.interviewId) } : {}) } : {});
  const set = (data: Partial<ThemesOverview>) =>
    qc.setQueryData(key, (old: ThemesOverview | undefined) => (old ? { ...old, ...data } : old));
  const run = useMutation({
    mutationFn: (step: "propose" | "apply" | "approve-all") => api.runThemes(projectId, step),
    onSuccess: set,
  });

  const jobState = themes.data?.job?.state;
  const previous = useRef(jobState);
  useEffect(() => {
    if (previous.current === "running" && jobState === "done") qc.invalidateQueries({ queryKey: ["code-passages", projectId] });
    previous.current = jobState;
  }, [jobState, projectId, qc]);

  const data = themes.data;
  if (!data) {
    return (
      <div className="p-8">
        <ErrorNote error={themes.error} />
        {!themes.error && <Spinner className="text-stone-400" />}
      </div>
    );
  }
  const job = data.job;
  const running = job?.state === "running";
  const approved = data.codes.filter((c) => c.status === "approved").length;

  return (
    <div>
      <PageHeader
        title="Themes"
        subtitle="The model proposes codes from the passages, you review the codebook, then the approved codes are applied to every passage."
      />
      <div className="space-y-6 px-6 py-6 sm:px-8">
        <div className="grid gap-3 lg:grid-cols-3">
          <Step
            n={1}
            title="Propose codes"
            text={
              data.open_codes
                ? `${data.open_codes} first-pass codes grouped into themes. Proposing again keeps your approved and added codes.`
                : "The model codes each participant passage, then groups the codes into 8 to 15 themes. About 2 seconds per passage."
            }
            action={
              <Button variant={data.codes.length ? "secondary" : "primary"} disabled={running || run.isPending} onClick={() => run.mutate("propose")}>
                {data.codes.length ? "Propose again" : "Propose codes"}
              </Button>
            }
          />
          <Step
            n={2}
            title="Review the codebook"
            text={`${data.codes.length} codes, ${approved} approved. Rename, define, merge, delete or add codes below, then approve them.`}
            action={
              <Button disabled={running || !data.codes.length || approved === data.codes.length} onClick={() => run.mutate("approve-all")}>
                Approve all
              </Button>
            }
          />
          <Step
            n={3}
            title="Apply the codebook"
            text={
              data.applied
                ? "The heatmap shows the approved codes applied to every passage, plus your own decisions."
                : "The heatmap shows first-pass codes. Applying codes every passage again against the approved definitions."
            }
            action={
              <Button variant={approved && !data.applied ? "primary" : "secondary"} disabled={running || !approved} onClick={() => run.mutate("apply")}>
                {data.applied ? "Apply again" : "Apply approved codes"}
              </Button>
            }
          />
        </div>

        {job && job.state !== "done" && (
          <div className="rounded-lg bg-white p-4 text-sm ring-1 ring-stone-200 dark:bg-stone-900 dark:ring-stone-800">
            {running && <JobProgress job={job} unit={job.step.startsWith("Assigning") ? "codes" : "passages"} />}
            {job.state === "error" && <ErrorNote error={job.error} />}
          </div>
        )}
        <ErrorNote error={run.error} />

        {data.codes.length > 0 && (
          <Heatmap data={data} selection={selection} onSelect={setSelection} />
        )}
        {selection && (
          <Detail
            projectId={projectId}
            code={data.codes.find((c) => c.id === selection.codeId)}
            interview={data.interviews.find((i) => i.id === selection.interviewId)}
            onClose={() => setSelection(null)}
            onChanged={() => themes.refetch()}
          />
        )}
        <Codebook projectId={projectId} codes={data.codes} onData={set} disabled={running} />
      </div>
    </div>
  );
}

function Step({ n, title, text, action }: { n: number; title: string; text: string; action: React.ReactNode }) {
  return (
    <Card className="flex flex-col p-4">
      <div className="flex items-center gap-2">
        <span className="inline-flex size-6 items-center justify-center rounded-full bg-stone-200 text-xs font-semibold dark:bg-stone-800">{n}</span>
        <h2 className="text-sm font-semibold">{title}</h2>
      </div>
      <p className="mt-2 flex-1 text-sm text-stone-600 dark:text-stone-400">{text}</p>
      <div className="mt-3">{action}</div>
    </Card>
  );
}

function Heatmap({ data, selection, onSelect }: { data: ThemesOverview; selection: Selection; onSelect: (s: Selection) => void }) {
  const codes = [...data.codes].sort((a, b) => b.total - a.total);
  return (
    <section>
      <div className="flex flex-wrap items-baseline justify-between gap-2">
        <h2 className="text-sm font-semibold">Themes across interviews</h2>
        <p className="text-xs text-stone-500">
          Number of passages per theme and interview. Shade shows the share of that interview's passages. {data.coded} of{" "}
          {data.passages} participant passages carry at least one theme.
        </p>
      </div>
      <div className="mt-3 overflow-x-auto rounded-xl bg-white ring-1 ring-stone-200 dark:bg-stone-900 dark:ring-stone-800">
        <table className="w-full text-sm">
          <thead>
            <tr className="border-b border-stone-200 text-xs text-stone-500 dark:border-stone-800">
              <th className="px-4 py-2 text-left font-medium">Theme</th>
              {data.interviews.map((i) => (
                <th key={i.id} title={i.title} className="px-1 py-2 text-center font-mono font-medium">
                  {i.code}
                </th>
              ))}
              <th className="px-3 py-2 text-right font-medium">All</th>
            </tr>
          </thead>
          <tbody>
            {codes.map((c) => (
              <tr key={c.id} className="border-b border-stone-100 last:border-0 dark:border-stone-800">
                <td className="px-4 py-1.5">
                  <button onClick={() => onSelect({ codeId: c.id })} className="text-left hover:text-teal-700 dark:hover:text-teal-400" title={c.definition}>
                    {c.name}
                  </button>
                  {c.status === "proposed" && <span className="ml-2 text-[11px] text-amber-700 dark:text-amber-400">proposed</span>}
                </td>
                {data.interviews.map((i) => {
                  const n = c.by_interview[String(i.id)] ?? 0;
                  const share = i.passages ? n / i.passages : 0;
                  const alpha = n ? Math.min(0.95, 0.12 + share * 3) : 0;
                  const active = selection?.codeId === c.id && selection?.interviewId === i.id;
                  return (
                    <td key={i.id} className="p-0.5">
                      <button
                        onClick={() => n && onSelect({ codeId: c.id, interviewId: i.id })}
                        disabled={!n}
                        title={`${c.name} · ${i.code}: ${n} passage${n === 1 ? "" : "s"}`}
                        className={`h-8 w-full min-w-10 rounded text-xs tabular-nums ${active ? "ring-2 ring-amber-400" : ""} ${n ? "cursor-pointer" : "cursor-default text-stone-300 dark:text-stone-700"}`}
                        style={{ backgroundColor: n ? `rgba(13, 148, 136, ${alpha})` : undefined, color: alpha > 0.55 ? "white" : undefined }}
                      >
                        {n || "·"}
                      </button>
                    </td>
                  );
                })}
                <td className="px-3 py-1.5 text-right font-medium tabular-nums">{c.total}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </section>
  );
}

function Detail(props: {
  projectId: string;
  code: ThemeCode | undefined;
  interview: { id: number; code: string } | undefined;
  onClose: () => void;
  onChanged: () => void;
}) {
  const { projectId, code, interview } = props;
  const qc = useQueryClient();
  const key = ["code-passages", projectId, code?.id, interview?.id];
  const detail = useQuery({
    queryKey: key,
    queryFn: () => api.codePassages(projectId, code!.id, interview?.id),
    enabled: !!code,
  });
  const decide = useMutation({
    mutationFn: ({ passageId, accepted }: { passageId: number; accepted: boolean }) => api.setAssignment(projectId, code!.id, passageId, accepted),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ["code-passages", projectId] });
      props.onChanged();
    },
  });
  if (!code) return null;
  const SOURCE: Record<string, string> = { open: "first pass", applied: "applied", researcher: "your decision" };
  return (
    <Card className="p-5">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div className="min-w-0 flex-1">
          <h2 className="font-semibold">
            {code.name}
            {interview && <span className="ml-2 font-mono text-sm font-normal text-stone-500">{interview.code}</span>}
          </h2>
          <p className="mt-0.5 text-sm text-stone-600 dark:text-stone-400">{code.definition}</p>
        </div>
        <Button variant="ghost" onClick={props.onClose}>
          Close
        </Button>
      </div>
      {detail.data && detail.data.terms.length > 0 && (
        <div className="mt-3 flex flex-wrap items-center gap-1.5 text-xs">
          <span className="text-stone-500">Lakota terms in these passages</span>
          {detail.data.terms.map(([t, n]) => (
            <Link
              key={t}
              to={`/p/${projectId}/lexicon?contexts=${encodeURIComponent(t)}`}
              title="Show every occurrence in context"
              className="rounded-full bg-stone-100 px-2 py-0.5 hover:bg-teal-100 dark:bg-stone-800 dark:hover:bg-teal-500/20"
            >
              {t} <span className="text-stone-400">{n}</span>
            </Link>
          ))}
        </div>
      )}
      {detail.isLoading && <Spinner className="mt-3 text-stone-400" />}
      <ul className="mt-3 space-y-2">
        {detail.data?.passages.map((p) => (
          <li key={p.id} className={`rounded-lg p-3 text-sm ring-1 ring-stone-200 dark:ring-stone-800 ${p.accepted === 0 ? "opacity-50" : ""}`}>
            <div className="flex flex-wrap items-center gap-x-2 gap-y-1 text-xs">
              <span className="font-medium">{p.pseudonym}</span>
              <span className="font-mono text-stone-500">{p.code}</span>
              <span className="font-mono text-stone-400">{clock(p.start_s)}</span>
              <Badge tone={p.source === "researcher" ? (p.accepted === 0 ? "bad" : "good") : "neutral"}>
                {p.accepted === 0 ? "rejected" : SOURCE[p.source]}
              </Badge>
              <span className="ml-auto flex items-center gap-1">
                {p.accepted !== 1 && (
                  <Button variant="ghost" className="px-2 py-0.5 text-xs" onClick={() => decide.mutate({ passageId: p.id, accepted: true })}>
                    {p.accepted === 0 ? "Restore" : "Accept"}
                  </Button>
                )}
                {p.accepted !== 0 && (
                  <Button variant="danger" className="px-2 py-0.5 text-xs" onClick={() => decide.mutate({ passageId: p.id, accepted: false })}>
                    Reject
                  </Button>
                )}
                <Link
                  to={`/p/${projectId}/i/${p.interview_id}?turn=${p.turn_first}${p.turn_last !== p.turn_first ? `&to=${p.turn_last}` : ""}`}
                  className="text-teal-700 hover:underline dark:text-teal-400"
                >
                  Transcript →
                </Link>
              </span>
            </div>
            {p.question && <p className="mt-1.5 line-clamp-1 text-xs text-stone-500 italic">Q. {p.question}</p>}
            <p className="mt-1 line-clamp-4 leading-relaxed">{p.text}</p>
          </li>
        ))}
      </ul>
    </Card>
  );
}

function Codebook({ projectId, codes, onData, disabled }: { projectId: string; codes: ThemeCode[]; onData: (d: ThemesOverview) => void; disabled: boolean }) {
  const [draft, setDraft] = useState({ name: "", definition: "" });
  const [editing, setEditing] = useState<number | null>(null);
  const add = useMutation({
    mutationFn: () => api.addCode(projectId, draft),
    onSuccess: (d) => {
      onData(d);
      setDraft({ name: "", definition: "" });
    },
  });
  const update = useMutation({
    mutationFn: ({ id, ...c }: { id: number; name: string; definition: string; status?: string }) => api.updateCode(projectId, id, c),
    onSuccess: (d) => {
      onData(d);
      setEditing(null);
    },
  });
  const remove = useMutation({ mutationFn: (id: number) => api.deleteCode(projectId, id), onSuccess: onData });
  const merge = useMutation({ mutationFn: ({ id, into }: { id: number; into: number }) => api.mergeCode(projectId, id, into), onSuccess: onData });
  const sorted = [...codes].sort((a, b) => a.name.localeCompare(b.name));

  return (
    <section>
      <h2 className="text-sm font-semibold">Codebook</h2>
      <p className="mt-0.5 text-sm text-stone-500">
        Codes you add before proposing guide the model, which keeps them as themes. Approved codes are the ones applied in step 3.
      </p>
      <ErrorNote error={add.error ?? update.error ?? remove.error ?? merge.error} />
      <div className="mt-3 divide-y divide-stone-100 rounded-xl bg-white ring-1 ring-stone-200 dark:divide-stone-800 dark:bg-stone-900 dark:ring-stone-800">
        {sorted.map((c) =>
          editing === c.id ? (
            <EditCode key={c.id} code={c} onCancel={() => setEditing(null)} onSave={(v) => update.mutate({ id: c.id, ...v })} />
          ) : (
            <div key={c.id} className="flex flex-wrap items-start gap-3 px-4 py-3">
              <div className="min-w-0 flex-1">
                <div className="flex items-center gap-2 text-sm font-medium">
                  {c.name}
                  {c.status === "approved" ? <Badge tone="good">approved</Badge> : <Badge tone="warn">proposed</Badge>}
                  {c.seed ? <Badge>yours</Badge> : null}
                  <span className="text-xs font-normal text-stone-400">{c.total} passages</span>
                </div>
                <p className="mt-0.5 text-sm text-stone-600 dark:text-stone-400">{c.definition || "No definition yet."}</p>
              </div>
              <div className="flex flex-wrap items-center gap-1">
                {c.status === "proposed" && (
                  <Button variant="ghost" className="px-2 text-xs" disabled={disabled} onClick={() => update.mutate({ id: c.id, name: c.name, definition: c.definition, status: "approved" })}>
                    Approve
                  </Button>
                )}
                <Button variant="ghost" className="px-2 text-xs" disabled={disabled} onClick={() => setEditing(c.id)}>
                  Edit
                </Button>
                <select
                  value=""
                  disabled={disabled}
                  onChange={(e) => e.target.value && merge.mutate({ id: c.id, into: Number(e.target.value) })}
                  className="rounded-md border-0 bg-transparent py-1 pl-2 text-xs text-stone-600 ring-1 ring-stone-200 dark:text-stone-400 dark:ring-stone-700"
                  aria-label={`Merge ${c.name} into another code`}
                >
                  <option value="">Merge into…</option>
                  {sorted
                    .filter((o) => o.id !== c.id)
                    .map((o) => (
                      <option key={o.id} value={o.id}>
                        {o.name}
                      </option>
                    ))}
                </select>
                <Button
                  variant="danger"
                  className="px-2 text-xs"
                  disabled={disabled}
                  onClick={() => window.confirm(`Delete the code “${c.name}” and its assignments?`) && remove.mutate(c.id)}
                >
                  Delete
                </Button>
              </div>
            </div>
          ),
        )}
        <form
          onSubmit={(e) => {
            e.preventDefault();
            if (draft.name.trim()) add.mutate();
          }}
          className="flex flex-wrap items-center gap-2 px-4 py-3"
        >
          <input className={`${field} w-56`} placeholder="New code" value={draft.name} onChange={(e) => setDraft({ ...draft, name: e.target.value })} />
          <input className={`${field} min-w-0 flex-1`} placeholder="Definition: which passages it covers" value={draft.definition} onChange={(e) => setDraft({ ...draft, definition: e.target.value })} />
          <Button type="submit" disabled={!draft.name.trim() || disabled}>
            Add code
          </Button>
        </form>
      </div>
    </section>
  );
}

function EditCode({ code, onSave, onCancel }: { code: ThemeCode; onSave: (v: { name: string; definition: string }) => void; onCancel: () => void }) {
  const [v, setV] = useState({ name: code.name, definition: code.definition });
  return (
    <div className="flex flex-wrap items-center gap-2 bg-stone-50 px-4 py-3 dark:bg-stone-950/50">
      <input className={`${field} w-56`} value={v.name} onChange={(e) => setV({ ...v, name: e.target.value })} />
      <input className={`${field} min-w-0 flex-1`} value={v.definition} onChange={(e) => setV({ ...v, definition: e.target.value })} />
      <Button variant="primary" className="text-xs" onClick={() => onSave(v)}>
        Save
      </Button>
      <Button variant="ghost" className="text-xs" onClick={onCancel}>
        Cancel
      </Button>
    </div>
  );
}
