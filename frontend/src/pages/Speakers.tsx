import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useMemo, useState } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";
import { api, type Role } from "../api";
import { Button, Card, ErrorNote, PageHeader, Spinner } from "../components/ui";
import { num } from "../lib/format";
import { ROLE_LABEL, speakerStyles } from "../lib/speakers";

type Draft = Record<string, { role: Role; pseudonym: string }>;

export function Speakers() {
  const { projectId = "", interviewId = "" } = useParams();
  const id = Number(interviewId);
  const navigate = useNavigate();
  const qc = useQueryClient();
  const interview = useQuery({ queryKey: ["interview", projectId, id], queryFn: () => api.interview(projectId, id) });
  const [draft, setDraft] = useState<Draft>({});

  useEffect(() => {
    if (interview.data) {
      setDraft(Object.fromEntries(interview.data.speakers.map((s) => [s.label, { role: s.role, pseudonym: s.pseudonym }])));
    }
  }, [interview.data]);

  const save = useMutation({
    mutationFn: () =>
      api.setSpeakers(
        projectId,
        id,
        Object.entries(draft).map(([label, v]) => ({ label, role: v.role, pseudonym: v.pseudonym })),
      ),
    onSuccess: (data) => {
      qc.setQueryData(["interview", projectId, id], data);
      qc.invalidateQueries({ queryKey: ["interviews", projectId] });
      navigate(`/p/${projectId}/i/${id}`);
    },
  });

  const data = interview.data;
  const styles = useMemo(
    () => speakerStyles((data?.speakers ?? []).map((s) => ({ ...s, role: draft[s.label]?.role ?? s.role }))),
    [data, draft],
  );

  if (!data) {
    return <div className="p-8">{interview.error ? <ErrorNote error={interview.error} /> : <Spinner className="text-stone-400" />}</div>;
  }

  const emptyName = Object.values(draft).some((v) => !v.pseudonym.trim());
  const noParticipant = !Object.values(draft).some((v) => v.role === "participant");

  return (
    <div>
      <PageHeader title="Check speakers" subtitle={`${data.code} · ${data.title}`} />
      <div className="max-w-4xl space-y-5 px-6 py-6 sm:px-8">
        <p className="max-w-2xl text-sm text-stone-600 dark:text-stone-400">
          Speech recognition gives each voice a label. Set the role of each label and the pseudonym that will appear in
          answers, quotes and exports. The guess below puts the speaker who asks the most questions as interviewer.
        </p>

        <div className="grid gap-4 lg:grid-cols-2">
          {data.speakers.map((s) => {
            const value = draft[s.label] ?? { role: s.role, pseudonym: s.pseudonym };
            const set = (patch: Partial<Draft[string]>) => setDraft((d) => ({ ...d, [s.label]: { ...value, ...patch } }));
            return (
              <Card key={s.label} className="flex flex-col p-5">
                <div className="flex items-center gap-2">
                  <span className={`size-2.5 rounded-full ${styles[s.label]?.dot}`} />
                  <span className="font-mono text-xs text-stone-500">{s.label}</span>
                </div>
                {s.stats && (
                  <div className="mt-1 text-xs text-stone-500">
                    {num(s.stats.turns)} turns · {num(s.stats.words)} words · {Math.round(s.stats.question_share * 100)}% of
                    turns contain a question
                  </div>
                )}

                <ul className="mt-3 flex-1 space-y-2">
                  {s.stats?.samples.map((sample, i) => (
                    <li key={i} className="border-l-2 border-stone-200 pl-3 text-sm text-stone-700 dark:border-stone-700 dark:text-stone-300">
                      {sample}
                    </li>
                  ))}
                </ul>

                <div className="mt-4 flex flex-wrap items-end gap-3">
                  <div role="radiogroup" aria-label={`Role of ${s.label}`} className="inline-flex rounded-md ring-1 ring-stone-300 dark:ring-stone-700">
                    {(Object.keys(ROLE_LABEL) as Role[]).map((role) => (
                      <button
                        key={role}
                        role="radio"
                        aria-checked={value.role === role}
                        onClick={() => set({ role })}
                        className={`px-3 py-1.5 text-sm first:rounded-l-md last:rounded-r-md ${
                          value.role === role
                            ? "bg-stone-800 text-white dark:bg-stone-200 dark:text-stone-900"
                            : "text-stone-600 hover:bg-stone-100 dark:text-stone-400 dark:hover:bg-stone-800"
                        }`}
                      >
                        {ROLE_LABEL[role]}
                      </button>
                    ))}
                  </div>
                  <label className="flex flex-col text-xs text-stone-500">
                    Pseudonym
                    <input
                      value={value.pseudonym}
                      onChange={(e) => set({ pseudonym: e.target.value })}
                      className="mt-1 w-32 rounded-md border-0 bg-white px-2 py-1.5 text-sm text-stone-900 ring-1 ring-stone-300 dark:bg-stone-950 dark:text-stone-100 dark:ring-stone-700"
                    />
                  </label>
                </div>
              </Card>
            );
          })}
        </div>

        {noParticipant && (
          <p className="text-sm text-amber-800 dark:text-amber-300">Set at least one participant, since answers come from participants.</p>
        )}
        <ErrorNote error={save.error} />
        <div className="flex gap-2">
          <Button variant="primary" disabled={emptyName || noParticipant || save.isPending} onClick={() => save.mutate()}>
            Save and open transcript
          </Button>
          <Link to={`/p/${projectId}/i/${id}`}>
            <Button variant="ghost">Cancel</Button>
          </Link>
        </div>
      </div>
    </div>
  );
}
