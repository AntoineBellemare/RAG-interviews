import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useState } from "react";
import { Link, useParams, useSearchParams } from "react-router-dom";
import { api, type LexiconEntry, type LexiconInput } from "../api";
import { Concordance } from "../components/Concordance";
import { Button, Card, ErrorNote, PageHeader, Spinner } from "../components/ui";

const EMPTY: LexiconInput = { canonical: "", variants: [], gloss: "", category: "", notes: "" };
const field =
  "rounded-md border-0 bg-white px-2 py-1.5 text-sm ring-1 ring-stone-300 placeholder:text-stone-400 dark:bg-stone-950 dark:ring-stone-700";

function splitList(value: string): string[] {
  return value
    .split(/[,;\n]/)
    .map((v) => v.trim())
    .filter(Boolean);
}

export function Lexicon() {
  const { projectId = "" } = useParams();
  const qc = useQueryClient();
  const entries = useQuery({ queryKey: ["lexicon", projectId], queryFn: () => api.lexicon(projectId) });
  const indexState = useQuery({ queryKey: ["index", projectId], queryFn: () => api.indexState(projectId) });
  const candidates = useQuery({ queryKey: ["candidates", projectId], queryFn: () => api.candidates(projectId) });
  const [form, setForm] = useState<LexiconInput>(EMPTY);
  const [variantsText, setVariantsText] = useState("");
  const [editing, setEditing] = useState<number | null>(null);
  const [finding, setFinding] = useState<number | null>(null);
  const [kwicDraft, setKwicDraft] = useState("");
  const [kwic, setKwic] = useState<{ term?: string; entryId?: number } | null>(null);
  const showContexts = (target: { term?: string; entryId?: number }) => {
    setKwic(target);
    setTimeout(() => document.getElementById("concordance")?.scrollIntoView({ behavior: "smooth", block: "start" }), 50);
  };
  // Other pages link here with ?contexts=<term> to open the concordance directly.
  const [params] = useSearchParams();
  const linked = params.get("contexts");
  useEffect(() => {
    if (linked) {
      setKwicDraft(linked);
      showContexts({ term: linked });
    }
  }, [linked]); // eslint-disable-line react-hooks/exhaustive-deps

  const done = (data: LexiconEntry[]) => {
    qc.setQueryData(["lexicon", projectId], data);
    qc.invalidateQueries({ queryKey: ["candidates", projectId] });
    qc.invalidateQueries({ queryKey: ["search", projectId] });
  };
  const add = useMutation({
    mutationFn: (entry: LexiconInput) => api.addTerm(projectId, entry),
    onSuccess: (data) => {
      done(data);
      setForm(EMPTY);
      setVariantsText("");
    },
  });
  const update = useMutation({
    mutationFn: ({ id, entry }: { id: number; entry: LexiconInput }) => api.updateTerm(projectId, id, entry),
    onSuccess: (data) => {
      done(data);
      setEditing(null);
    },
  });
  const remove = useMutation({ mutationFn: (id: number) => api.deleteTerm(projectId, id), onSuccess: done });

  const indexed = (indexState.data?.index.passages ?? 0) > 0;

  return (
    <div>
      <PageHeader
        title="Lexicon"
        subtitle="Lakota terms with their spellings and glosses. A question that names a term or its gloss searches every spelling."
      />
      <div className="max-w-5xl space-y-6 px-6 py-6 sm:px-8">
        {!indexed && (
          <p className="rounded-md bg-amber-50 px-3 py-2 text-sm text-amber-900 dark:bg-amber-500/10 dark:text-amber-200">
            Counts and spelling suggestions come from the search index.{" "}
            <Link to={`/p/${projectId}`} className="font-medium underline">
              Build it in the Library
            </Link>
          </p>
        )}

        <Card className="p-5">
          <form
            onSubmit={(e) => {
              e.preventDefault();
              add.mutate({ ...form, variants: splitList(variantsText) });
            }}
            className="grid gap-3 sm:grid-cols-[1fr_1.4fr_1.2fr_0.8fr_auto] sm:items-end"
          >
            <label className="flex flex-col gap-1 text-xs text-stone-500">
              Term
              <input className={field} value={form.canonical} onChange={(e) => setForm({ ...form, canonical: e.target.value })} placeholder="Wakȟáŋ Tȟáŋka" />
            </label>
            <label className="flex flex-col gap-1 text-xs text-stone-500">
              Other spellings, comma separated
              <input className={field} value={variantsText} onChange={(e) => setVariantsText(e.target.value)} placeholder="Wakan Tanka, Wakantanka" />
            </label>
            <label className="flex flex-col gap-1 text-xs text-stone-500">
              Gloss
              <input className={field} value={form.gloss} onChange={(e) => setForm({ ...form, gloss: e.target.value })} />
            </label>
            <label className="flex flex-col gap-1 text-xs text-stone-500">
              Category
              <input className={field} value={form.category} onChange={(e) => setForm({ ...form, category: e.target.value })} />
            </label>
            <Button variant="primary" type="submit" disabled={!form.canonical.trim() || add.isPending}>
              Add
            </Button>
          </form>
          <div className="mt-2">
            <ErrorNote error={add.error} />
          </div>
        </Card>

        <ErrorNote error={entries.error ?? update.error ?? remove.error} />
        {entries.data && entries.data.length > 0 && (
          <div className="overflow-x-auto rounded-xl bg-white ring-1 ring-stone-200 dark:bg-stone-900 dark:ring-stone-800">
            <table className="w-full text-left text-sm">
              <thead className="border-b border-stone-200 text-xs text-stone-500 dark:border-stone-800">
                <tr>
                  <th className="px-4 py-2.5 font-medium">Term</th>
                  <th className="px-4 py-2.5 font-medium">Other spellings</th>
                  <th className="px-4 py-2.5 font-medium">Gloss</th>
                  <th className="px-4 py-2.5 font-medium">Category</th>
                  <th className="px-4 py-2.5 text-right font-medium">Found</th>
                  <th className="px-2 py-2.5" />
                </tr>
              </thead>
              <tbody className="divide-y divide-stone-100 dark:divide-stone-800">
                {entries.data.map((e) =>
                  editing === e.id ? (
                    <EditRow key={e.id} entry={e} onCancel={() => setEditing(null)} onSave={(entry) => update.mutate({ id: e.id, entry })} />
                  ) : (
                    <EntryRows
                      key={e.id}
                      projectId={projectId}
                      entry={e}
                      finding={finding === e.id}
                      onFind={() => setFinding(finding === e.id ? null : e.id)}
                      onContexts={() => showContexts({ entryId: e.id })}
                      onEdit={() => setEditing(e.id)}
                      onDelete={() => window.confirm(`Remove “${e.canonical}” from the lexicon?`) && remove.mutate(e.id)}
                      onAddVariant={(v) => update.mutate({ id: e.id, entry: { ...e, variants: [...e.variants, v] } })}
                    />
                  ),
                )}
              </tbody>
            </table>
          </div>
        )}

        <section id="concordance" className="scroll-mt-4">
          <h2 className="text-sm font-semibold">Concordance</h2>
          <p className="mt-0.5 text-sm text-stone-500">
            Every occurrence of a word or phrase with the words around it. A lexicon term includes all its spellings.
          </p>
          <form
            onSubmit={(e) => {
              e.preventDefault();
              if (kwicDraft.trim()) showContexts({ term: kwicDraft.trim() });
            }}
            className="mt-3 flex gap-2"
          >
            <input className={`${field} w-72`} value={kwicDraft} onChange={(e) => setKwicDraft(e.target.value)} placeholder="spelling, grandmother, wakan…" />
            <Button type="submit" disabled={!kwicDraft.trim()}>
              Show contexts
            </Button>
          </form>
          {kwic && (
            <div className="mt-4">
              <Concordance projectId={projectId} target={kwic} />
            </div>
          )}
        </section>

        {candidates.data && candidates.data.length > 0 && (
          <section>
            <h2 className="text-sm font-semibold">Words written with Lakota letters</h2>
            <p className="mt-0.5 text-sm text-stone-500">Found in the transcripts and missing from the lexicon.</p>
            <div className="mt-3 flex flex-wrap gap-2">
              {candidates.data.map((c) => (
                <button
                  key={c.folded}
                  onClick={() => {
                    setForm({ ...EMPTY, canonical: c.surfaces[0] });
                    setVariantsText(c.surfaces.slice(1).join(", "));
                    window.scrollTo({ top: 0, behavior: "smooth" });
                  }}
                  title="Add to the lexicon"
                  className="rounded-full bg-white px-3 py-1 text-sm ring-1 ring-stone-200 hover:ring-teal-600 dark:bg-stone-900 dark:ring-stone-700"
                >
                  {c.surfaces[0]} <span className="text-xs text-stone-400">{c.count}</span>
                </button>
              ))}
            </div>
          </section>
        )}
      </div>
    </div>
  );
}

function EntryRows(props: {
  projectId: string;
  entry: LexiconEntry;
  finding: boolean;
  onFind: () => void;
  onContexts: () => void;
  onEdit: () => void;
  onDelete: () => void;
  onAddVariant: (v: string) => void;
}) {
  const { entry: e } = props;
  return (
    <>
      <tr>
        <td className="px-4 py-3 font-medium">{e.canonical}</td>
        <td className="px-4 py-3 text-stone-600 dark:text-stone-400">
          {e.variants.join(" · ") || "–"}
          {e.seen.length > 0 && (
            <div className="mt-0.5 text-xs text-stone-500">
              Found as {e.seen.map(([s, n]) => `${s} ×${n}`).join(" · ")}
            </div>
          )}
        </td>
        <td className="px-4 py-3">{e.gloss}</td>
        <td className="px-4 py-3 text-stone-600 dark:text-stone-400">{e.category}</td>
        <td className="px-4 py-3 text-right whitespace-nowrap tabular-nums">
          {e.hits} <span className="text-xs text-stone-400">in {e.interviews} interview{e.interviews === 1 ? "" : "s"}</span>
        </td>
        <td className="px-2 py-3 text-right whitespace-nowrap">
          <Button variant="ghost" className="px-2 text-xs" onClick={props.onContexts} disabled={!e.hits}>
            Contexts
          </Button>
          <Button variant="ghost" className="px-2 text-xs" onClick={props.onFind}>
            {props.finding ? "Close" : "Find spellings"}
          </Button>
          <Button variant="ghost" className="px-2 text-xs" onClick={props.onEdit}>
            Edit
          </Button>
          <Button variant="danger" className="px-2 text-xs" onClick={props.onDelete}>
            Remove
          </Button>
        </td>
      </tr>
      {props.finding && (
        <tr>
          <td colSpan={6} className="bg-stone-50 px-4 py-3 dark:bg-stone-950/50">
            <VariantFinder projectId={props.projectId} entry={e} onAdd={props.onAddVariant} />
          </td>
        </tr>
      )}
    </>
  );
}

function VariantFinder({ projectId, entry, onAdd }: { projectId: string; entry: LexiconEntry; onAdd: (v: string) => void }) {
  const matches = useQuery({ queryKey: ["variants", projectId, entry.canonical], queryFn: () => api.variants(projectId, entry.canonical) });
  const known = new Set([entry.canonical, ...entry.variants].map((s) => s.toLowerCase()));
  if (matches.isLoading) return <Spinner className="text-stone-400" />;
  if (!matches.data?.length) return <p className="text-sm text-stone-500">No close spelling found in the transcripts.</p>;
  return (
    <div>
      <p className="mb-2 text-xs text-stone-500">
        Phrases in the transcripts that look like this term, including speech-recognition spellings. Add the ones that
        are the same word.
      </p>
      <ul className="space-y-1">
        {matches.data.map((m) => (
          <li key={m.folded} className="flex flex-wrap items-center gap-2 text-sm">
            <span className="w-10 text-right text-xs text-stone-400 tabular-nums">{m.score}%</span>
            <span className="font-medium">{m.surfaces[0]}</span>
            {m.surfaces.slice(1).map((s) => (
              <span key={s} className="text-stone-500">
                {s}
              </span>
            ))}
            <span className="text-xs text-stone-400">{m.count}×</span>
            {m.surfaces.some((s) => !known.has(s.toLowerCase())) && !m.exact && (
              <Button variant="ghost" className="px-2 py-0.5 text-xs" onClick={() => onAdd(m.surfaces[0])}>
                Add as spelling
              </Button>
            )}
            {m.exact && <span className="text-xs text-emerald-700 dark:text-emerald-400">already matched</span>}
          </li>
        ))}
      </ul>
    </div>
  );
}

function EditRow({ entry, onSave, onCancel }: { entry: LexiconEntry; onSave: (e: LexiconInput) => void; onCancel: () => void }) {
  const [draft, setDraft] = useState({ ...entry, variantsText: entry.variants.join(", ") });
  return (
    <tr className="bg-stone-50 dark:bg-stone-950/50">
      <td className="px-4 py-2">
        <input aria-label="Term" className={`${field} w-full`} value={draft.canonical} onChange={(e) => setDraft({ ...draft, canonical: e.target.value })} />
      </td>
      <td className="px-4 py-2">
        <input aria-label="Other spellings, comma separated" className={`${field} w-full`} value={draft.variantsText} onChange={(e) => setDraft({ ...draft, variantsText: e.target.value })} />
      </td>
      <td className="px-4 py-2">
        <input aria-label="Gloss" className={`${field} w-full`} value={draft.gloss} onChange={(e) => setDraft({ ...draft, gloss: e.target.value })} />
      </td>
      <td className="px-4 py-2">
        <input aria-label="Category" className={`${field} w-full`} value={draft.category} onChange={(e) => setDraft({ ...draft, category: e.target.value })} />
      </td>
      <td />
      <td className="px-2 py-2 text-right whitespace-nowrap">
        <Button
          variant="primary"
          className="px-2 text-xs"
          onClick={() =>
            onSave({ canonical: draft.canonical, variants: splitList(draft.variantsText), gloss: draft.gloss, category: draft.category, notes: draft.notes })
          }
        >
          Save
        </Button>
        <Button variant="ghost" className="px-2 text-xs" onClick={onCancel}>
          Cancel
        </Button>
      </td>
    </tr>
  );
}
