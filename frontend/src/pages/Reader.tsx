import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useMemo, useState } from "react";
import { Link, useParams, useSearchParams } from "react-router-dom";
import { api, type InterviewDetail, type Turn } from "../api";
import { Button, ErrorNote, Spinner } from "../components/ui";
import { clock, duration, num } from "../lib/format";
import { speakerStyles, type SpeakerStyle } from "../lib/speakers";

function escapeRegExp(s: string) {
  return s.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
}

function Highlight({ text, query }: { text: string; query: string }) {
  if (query.length < 2) return <>{text}</>;
  const parts = text.split(new RegExp(`(${escapeRegExp(query)})`, "i"));
  return <>{parts.map((part, i) => (i % 2 ? <mark key={i}>{part}</mark> : part))}</>;
}

export function Reader() {
  const { projectId = "", interviewId = "" } = useParams();
  const id = Number(interviewId);
  const qc = useQueryClient();
  const key = ["interview", projectId, id];
  const interview = useQuery({ queryKey: key, queryFn: () => api.interview(projectId, id) });

  const [query, setQuery] = useState("");
  const [hidden, setHidden] = useState<Set<string>>(new Set());
  const [editing, setEditing] = useState<number | null>(null);

  const update = useMutation({
    mutationFn: (fields: { title?: string; date?: string }) => api.updateInterview(projectId, id, fields),
    onSuccess: (data) => {
      qc.setQueryData(key, data);
      qc.invalidateQueries({ queryKey: ["interviews", projectId] });
    },
  });
  const reassign = useMutation({
    mutationFn: ({ turnId, label }: { turnId: number; label: string }) => api.reassignTurn(projectId, id, turnId, label),
    onSuccess: () => {
      setEditing(null);
      qc.invalidateQueries({ queryKey: key });
    },
  });

  const data = interview.data;
  const styles = useMemo(() => speakerStyles(data?.speakers ?? []), [data]);

  // Links from search results open the transcript on the cited turns (?turn=first&to=last).
  const [params] = useSearchParams();
  const focusFrom = Number(params.get("turn")) || null;
  const focusTo = Number(params.get("to")) || focusFrom;
  useEffect(() => {
    if (data && focusFrom) document.getElementById(`turn-${focusFrom}`)?.scrollIntoView({ block: "center" });
  }, [data, focusFrom]);

  if (!data) {
    return <div className="p-8">{interview.error ? <ErrorNote error={interview.error} /> : <Spinner className="text-stone-400" />}</div>;
  }

  const names = Object.fromEntries(data.speakers.map((s) => [s.label, s.pseudonym]));
  const roles = Object.fromEntries(data.speakers.map((s) => [s.label, s.role]));
  const q = query.trim();
  const visible = data.turns.filter((t) => !hidden.has(t.speaker_label));
  const matches = q.length >= 2 ? visible.filter((t) => t.text.toLowerCase().includes(q.toLowerCase())).length : null;

  return (
    <div>
      <header className="border-b border-stone-200 px-6 pt-5 pb-4 sm:px-8 dark:border-stone-800">
        <Link to={`/p/${projectId}`} className="text-xs text-stone-500 hover:text-teal-700 dark:hover:text-teal-400">
          ← Library
        </Link>
        <div className="mt-2 flex flex-wrap items-baseline gap-x-3">
          <span className="font-mono text-sm text-stone-500">{data.code}</span>
          <TitleInput data={data} onSave={(title) => update.mutate({ title })} />
        </div>
        <div className="mt-1 flex flex-wrap items-center gap-x-3 gap-y-1 text-sm text-stone-500 dark:text-stone-400">
          <span>{duration(data.duration_s)}</span>
          <span>{num(data.turn_count)} turns</span>
          <span>{num(data.word_count)} words</span>
          <label className="inline-flex items-center gap-1.5">
            Date
            <input
              type="date"
              defaultValue={data.date ?? ""}
              onBlur={(e) => e.target.value !== (data.date ?? "") && update.mutate({ date: e.target.value })}
              className="rounded border-0 bg-transparent px-1 py-0.5 text-sm ring-1 ring-stone-200 dark:ring-stone-700"
            />
          </label>
          <span className="truncate text-xs">{data.source_file}</span>
          <Link to={`/p/${projectId}/i/${id}/speakers`} className="text-teal-700 hover:underline dark:text-teal-400">
            Edit speakers
          </Link>
        </div>
        <ErrorNote error={update.error ?? reassign.error} />
      </header>

      {data.status === "needs_speakers" && (
        <div className="border-b border-amber-200 bg-amber-50 px-6 py-2.5 text-sm text-amber-900 sm:px-8 dark:border-amber-500/20 dark:bg-amber-500/10 dark:text-amber-200">
          Speaker roles come from an automatic guess.{" "}
          <Link to={`/p/${projectId}/i/${id}/speakers`} className="font-medium underline">
            Check speakers
          </Link>
        </div>
      )}

      <div className="sticky top-0 z-10 flex flex-wrap items-center gap-3 border-b border-stone-200 bg-stone-50/90 px-6 py-3 backdrop-blur sm:px-8 dark:border-stone-800 dark:bg-stone-950/90">
        <div className="relative">
          <input
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            placeholder="Find in transcript"
            className="w-64 rounded-md border-0 bg-white px-3 py-1.5 text-sm ring-1 ring-stone-300 placeholder:text-stone-400 dark:bg-stone-900 dark:ring-stone-700"
          />
          {matches !== null && (
            <span className="absolute top-1/2 right-2 -translate-y-1/2 text-xs text-stone-400">
              {matches} turn{matches === 1 ? "" : "s"}
            </span>
          )}
        </div>
        <div className="flex flex-wrap gap-1.5">
          {data.speakers.map((s) => {
            const off = hidden.has(s.label);
            return (
              <button
                key={s.label}
                onClick={() =>
                  setHidden((h) => {
                    const next = new Set(h);
                    if (off) next.delete(s.label);
                    else next.add(s.label);
                    return next;
                  })
                }
                aria-pressed={!off}
                title={off ? "Show this speaker" : "Hide this speaker"}
                className={`inline-flex items-center gap-1.5 rounded-full px-2.5 py-1 text-xs ring-1 ring-inset transition ${
                  off ? "text-stone-400 ring-stone-200 line-through dark:ring-stone-700" : styles[s.label].chip
                }`}
              >
                <span className={`size-1.5 rounded-full ${off ? "bg-stone-300" : styles[s.label].dot}`} />
                {s.pseudonym}
              </button>
            );
          })}
        </div>
      </div>

      <ol className="max-w-4xl px-3 py-4 sm:px-5">
        {visible.map((turn) => (
          <TurnRow
            key={turn.id}
            turn={turn}
            name={names[turn.speaker_label] ?? turn.speaker_label}
            style={styles[turn.speaker_label]}
            muted={roles[turn.speaker_label] === "interviewer"}
            focused={focusFrom != null && focusTo != null && turn.id >= focusFrom && turn.id <= focusTo}
            query={q}
            editing={editing === turn.id}
            speakers={data.speakers.map((s) => ({ label: s.label, name: s.pseudonym }))}
            onEdit={() => setEditing(turn.id)}
            onCancel={() => setEditing(null)}
            onReassign={(label) => reassign.mutate({ turnId: turn.id, label })}
          />
        ))}
      </ol>
    </div>
  );
}

function TitleInput({ data, onSave }: { data: InterviewDetail; onSave: (title: string) => void }) {
  return (
    <input
      key={data.title}
      defaultValue={data.title}
      aria-label="Interview title"
      onBlur={(e) => {
        const value = e.target.value.trim();
        if (value && value !== data.title) onSave(value);
      }}
      onKeyDown={(e) => e.key === "Enter" && e.currentTarget.blur()}
      className="min-w-0 flex-1 rounded border-0 bg-transparent px-1 text-xl font-semibold tracking-tight hover:ring-1 hover:ring-stone-200 focus:ring-1 focus:ring-teal-600 dark:hover:ring-stone-700"
    />
  );
}

function TurnRow(props: {
  turn: Turn;
  name: string;
  style: SpeakerStyle | undefined;
  muted: boolean;
  focused: boolean;
  query: string;
  editing: boolean;
  speakers: { label: string; name: string }[];
  onEdit: () => void;
  onCancel: () => void;
  onReassign: (label: string) => void;
}) {
  const { turn, style } = props;
  return (
    <li
      id={`turn-${turn.id}`}
      className={`grid scroll-mt-24 grid-cols-[3.5rem_1fr] gap-x-3 rounded-lg px-3 py-2.5 sm:grid-cols-[4rem_8rem_1fr] ${
        props.focused
          ? "bg-amber-50 ring-1 ring-amber-300 dark:bg-amber-500/10 dark:ring-amber-500/40"
          : "hover:bg-white dark:hover:bg-stone-900"
      }`}
    >
      <div className="pt-0.5 font-mono text-xs text-stone-400 tabular-nums">{clock(turn.start_s)}</div>
      <div className="sm:pt-0">
        {props.editing ? (
          <select
            autoFocus
            value={turn.speaker_label}
            onChange={(e) => props.onReassign(e.target.value)}
            onBlur={props.onCancel}
            className="rounded-md border-0 bg-white py-0.5 pl-2 text-xs ring-1 ring-teal-600 dark:bg-stone-900"
          >
            {props.speakers.map((s) => (
              <option key={s.label} value={s.label}>
                {s.name} ({s.label})
              </option>
            ))}
          </select>
        ) : (
          <Button
            variant="ghost"
            onClick={props.onEdit}
            title="Change the speaker of this turn"
            aria-label={`${props.name}, change the speaker of this turn`}
            className={`!rounded-full !px-2.5 !py-0.5 text-xs ring-1 ring-inset ${style?.chip ?? ""}`}
          >
            {props.name}
          </Button>
        )}
      </div>
      <p
        className={`col-span-2 mt-1 text-[15px] leading-relaxed sm:col-span-1 sm:mt-0 ${
          props.muted ? "text-stone-500 dark:text-stone-400" : ""
        }`}
      >
        <Highlight text={turn.text} query={props.query} />
      </p>
    </li>
  );
}
