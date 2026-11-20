import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useState } from "react";
import { useNavigate } from "react-router-dom";
import { api, type SetupChoice, type SetupItem, type SetupJob, type SetupOverview } from "../api";
import { Badge, Button, Card, ErrorNote, PageHeader, Progress, ProgressBar, Spinner } from "../components/ui";
import { bytes } from "../lib/format";

const ROLE_INFO: Record<string, string> = {
  generator: "Writes answers with citations, interview sweeps and passage context.",
  embedder: "Finds passages by meaning, in any wording.",
  reranker: "Reads the candidate passages against the question and puts the best first.",
};

/** First-run setup: the models for this computer, their download and a test of each. */
export function Setup() {
  const qc = useQueryClient();
  const navigate = useNavigate();
  const overview = useQuery({ queryKey: ["setup"], queryFn: api.setup });
  const job = useQuery({
    queryKey: ["setup-job"],
    queryFn: api.setupJob,
    refetchInterval: (q) => (q.state.data?.state === "running" ? 1000 : false),
  });
  const start = useMutation({
    mutationFn: () => api.startSetup(),
    onSuccess: (data) => qc.setQueryData(["setup-job"], data),
  });
  const run = job.data ?? null;
  const finished = run && run.state !== "running";

  function refresh() {
    qc.invalidateQueries({ queryKey: ["setup"] });
    qc.invalidateQueries({ queryKey: ["setup-status"] });
    qc.invalidateQueries({ queryKey: ["system"] });
    qc.invalidateQueries({ queryKey: ["answer-model"] });
  }

  // Once a run ends, the overview shows the downloaded models as present.
  useEffect(() => {
    if (finished) refresh();
  }, [finished, run?.finished]); // eslint-disable-line react-hooks/exhaustive-deps

  const info = overview.data;
  return (
    <div>
      <PageHeader
        title="Set up Interview Explorer"
        subtitle="The app picks the models that suit this computer, downloads them and checks that they run."
      />
      <div className="max-w-3xl space-y-5 px-6 py-6 sm:px-8">
        <ErrorNote error={overview.error} />
        {!info ? (
          !overview.error && (
            <p className="flex items-center gap-2 text-sm text-stone-500">
              <Spinner /> Looking at this computer and the models it needs
            </p>
          )
        ) : (
          <>
            <Computer info={info} onCheck={refresh} />
            <Models info={info} locked={run?.state === "running"} onChange={refresh} />
            <Disk info={info} />
            {run && <Run run={run} />}
            {run?.state === "done" && run.ok ? (
              <Card className="p-5">
                <h2 className="text-sm font-semibold text-emerald-800 dark:text-emerald-300">Interview Explorer is ready</h2>
                <p className="mt-1 text-sm text-stone-600 dark:text-stone-400">
                  Every model is on this computer and passed its test. You can change the models later in Settings.
                </p>
                <Button variant="primary" className="mt-4" onClick={() => navigate("/")}>
                  Start using Interview Explorer
                </Button>
              </Card>
            ) : (
              run?.state !== "running" && <StartButton info={info} run={run} pending={start.isPending} onStart={() => start.mutate()} />
            )}
            <ErrorNote error={start.error} />
          </>
        )}
      </div>
    </div>
  );
}

function Computer({ info, onCheck }: { info: SetupOverview; onCheck: () => void }) {
  const c = info.computer;
  return (
    <Card className="p-5">
      <h2 className="text-sm font-semibold">This computer</h2>
      <p className="mt-2 text-sm">
        {c.gpu[0].toUpperCase() + c.gpu.slice(1)}. The computer has {c.ram_gb} GB of memory
        {c.system_disk_free_gb != null ? ` and ${c.system_disk_free_gb} GB free on the system drive.` : "."}
      </p>
      {c.gpu_problem && (
        <p className="mt-3 rounded-md bg-amber-50 px-3 py-2 text-sm text-amber-900 dark:bg-amber-500/10 dark:text-amber-200">
          {c.gpu_problem}
        </p>
      )}
      {info.ollama.running ? (
        <p className="mt-2 text-sm text-stone-600 dark:text-stone-400">Ollama {info.ollama.version} runs the answer model.</p>
      ) : (
        <div className="mt-3 rounded-md bg-amber-50 px-3 py-2 text-sm text-amber-900 dark:bg-amber-500/10 dark:text-amber-200">
          Ollama, the program that runs the answer model, is not answering. Open the Ollama app (from the Start menu on
          Windows, from Applications on a Mac), wait a few seconds, then check again.
          <div className="mt-2">
            <Button onClick={onCheck}>Check again</Button>
          </div>
        </div>
      )}
    </Card>
  );
}

function Models({ info, locked, onChange }: { info: SetupOverview; locked: boolean; onChange: () => void }) {
  return (
    <Card className="divide-y divide-stone-100 dark:divide-stone-800">
      <div className="p-5 pb-4">
        <h2 className="text-sm font-semibold">Models for this computer</h2>
        <p className="mt-0.5 text-sm text-stone-600 dark:text-stone-400">
          Three models do the work, all on this computer. The interviews stay here.
        </p>
      </div>
      {info.items.map((item) => (
        <div key={item.role} className="p-5">
          <ModelRow item={item} />
          {item.role === "generator" && (
            <>
              <p className="mt-2 text-sm text-stone-600 dark:text-stone-400">
                {item.auto ? (
                  <>Chosen for this computer. {info.computer.note}</>
                ) : (
                  <>
                    You chose this model. The recommended one for this computer is{" "}
                    <code className="font-mono text-xs">{info.choices.find((c) => c.recommended)?.name}</code>.
                  </>
                )}
              </p>
              {!item.auto && (item.fit === "partial" || item.fit === "too-large") && (
                <p className="mt-2 rounded-md bg-amber-50 px-3 py-2 text-sm text-amber-900 dark:bg-amber-500/10 dark:text-amber-200">
                  On this computer, {item.name} {info.choices.find((c) => c.name === item.name)?.fit_label ?? "needs more memory than the GPU has"}.
                  {item.fit === "partial"
                    ? " Questions take longer, and loading can fail when other programs use the memory."
                    : " Loading it will fail."}
                </p>
              )}
              <AnswerChoices info={info} current={item.name} locked={locked} onChange={onChange} />
            </>
          )}
        </div>
      ))}
    </Card>
  );
}

function ModelRow({ item }: { item: SetupItem }) {
  return (
    <div className="flex flex-wrap items-start justify-between gap-3">
      <div className="min-w-0 flex-1">
        <div className="text-xs font-medium tracking-wider text-stone-500 uppercase">{item.label}</div>
        <div className="mt-0.5 font-mono text-sm">{item.name}</div>
        <div className="mt-0.5 text-sm text-stone-600 dark:text-stone-400">{ROLE_INFO[item.role]}</div>
      </div>
      {item.present ? (
        <Badge tone="good">On this computer{item.size ? ` · ${bytes(item.size)}` : ""}</Badge>
      ) : (
        <Badge tone="warn">To download{item.size ? ` · ${bytes(item.size)}` : ""}</Badge>
      )}
    </div>
  );
}

function fitTone(c: SetupChoice) {
  return c.fit === "too-large" ? "text-rose-700 dark:text-rose-400" : c.fit === "partial" ? "text-amber-800 dark:text-amber-300" : "text-stone-500";
}

function AnswerChoices({ info, current, locked, onChange }: { info: SetupOverview; current: string; locked: boolean; onChange: () => void }) {
  const [open, setOpen] = useState(false);
  const save = useMutation({
    mutationFn: (choice: SetupChoice) => api.saveModels({ generator: choice.recommended ? "" : choice.name }),
    onSuccess: onChange,
  });
  return (
    <div className="mt-3">
      <Button variant="ghost" className="-ml-3 text-xs" onClick={() => setOpen(!open)} aria-expanded={open}>
        {open ? "Hide the other answer models" : "Choose another answer model"}
      </Button>
      {open && (
        <fieldset className="mt-2 space-y-1" disabled={locked || save.isPending}>
          <legend className="sr-only">Answer model</legend>
          {info.choices.map((c) => (
            <label
              key={c.name}
              className="flex cursor-pointer items-start gap-2.5 rounded-md px-2 py-1.5 text-sm hover:bg-stone-50 dark:hover:bg-stone-800/50"
            >
              <input
                type="radio"
                name="answer-model"
                className="mt-1 accent-teal-700"
                checked={c.name === current}
                onChange={() => save.mutate(c)}
              />
              <span className="min-w-0 flex-1">
                <span className="font-mono">{c.name}</span>
                {c.recommended && <span className="ml-2 text-xs font-medium text-teal-700 dark:text-teal-400">recommended</span>}
                <span className="block text-xs text-stone-500">
                  {[c.size ? bytes(c.size) : "size unknown", c.installed ? "on this computer" : "to download"].join(" · ")}
                  {c.fit_label && <span className={fitTone(c)}> · {c.fit_label}</span>}
                </span>
              </span>
            </label>
          ))}
        </fieldset>
      )}
      <ErrorNote error={save.error} />
    </div>
  );
}

function Disk({ info }: { info: SetupOverview }) {
  if (!info.disk.length) return null;
  return (
    <>
      {info.disk.map((d) =>
        d.short ? (
          <p key={d.paths[0]} className="rounded-md bg-amber-50 px-3 py-2 text-sm text-amber-900 dark:bg-amber-500/10 dark:text-amber-200">
            The downloads need {bytes(d.need)} and the drive that holds them has {bytes(d.free) || "almost nothing"} free.
            Free some space there (empty the Recycle Bin or the Trash, or move large files), or choose a smaller answer
            model, then reload this page.
          </p>
        ) : null,
      )}
    </>
  );
}

function StartButton({ info, run, pending, onStart }: { info: SetupOverview; run: SetupJob | null; pending: boolean; onStart: () => void }) {
  const toDownload = info.items.filter((i) => !i.present);
  const size = toDownload.reduce((s, i) => s + (i.size ?? 0), 0);
  const blocked = !info.ollama.running || info.disk.some((d) => d.short);
  const label = run?.state === "error" ? "Try again" : toDownload.length ? `Download ${bytes(size) || "the models"} and test` : "Test the models";
  return (
    <div className="flex flex-wrap items-center gap-3">
      <Button variant="primary" onClick={onStart} disabled={blocked || pending}>
        {pending && <Spinner />} {label}
      </Button>
      {toDownload.length > 0 && !blocked && (
        <span className="text-sm text-stone-500">
          {toDownload.length === 1 ? "One model" : `${toDownload.length} models`} to download. Keep this page and the app
          window open until the end.
        </span>
      )}
    </div>
  );
}

function Run({ run }: { run: SetupJob }) {
  const since = run.started * 1000;
  const downloading = run.items.some((i) => i.status === "downloading");
  const downloads = run.items.filter((i) => i.download);
  return (
    <Card className="space-y-4 p-5">
      {run.state === "running" &&
        (downloading ? (
          <Progress
            label={run.step}
            value={run.total_bytes ? run.done_bytes / run.total_bytes : null}
            detail={run.total_bytes ? `${bytes(run.done_bytes) || "0 MB"} of ${bytes(run.total_bytes)}` : undefined}
            since={since}
          />
        ) : (
          <Progress label={run.step} value={null} detail="up to a minute per model" since={since} />
        ))}
      {downloads.length > 0 && (
        <ul className="space-y-2 text-sm">
          {downloads.map((i) => (
            <li key={i.role}>
              <div className="flex items-baseline justify-between gap-3">
                <span className="font-mono">{i.name}</span>
                <span className="text-xs text-stone-500 tabular-nums">
                  {i.status === "done"
                    ? "downloaded"
                    : i.status === "error"
                      ? "stopped"
                      : i.status === "waiting"
                        ? "waiting"
                        : i.total
                          ? `${bytes(i.done) || "0 MB"} of ${bytes(i.total)}`
                          : "starting"}
                </span>
              </div>
              {i.status === "downloading" && <ProgressBar className="mt-1" value={i.total ? i.done / i.total : null} />}
            </li>
          ))}
        </ul>
      )}
      {run.tests.length > 0 && (
        <ul className="space-y-1.5 text-sm">
          {run.tests.map((t) => (
            <li key={t.role}>
              <span className={t.ok ? "text-emerald-700 dark:text-emerald-400" : "text-rose-700 dark:text-rose-400"}>
                {t.ok ? "✓" : "✗"}
              </span>{" "}
              {t.label} <span className="font-mono text-xs">{t.name}</span>
              {t.ok ? <span className="text-stone-500"> · {t.detail}</span> : <ErrorNote error={t.error} />}
            </li>
          ))}
        </ul>
      )}
      {run.state === "error" && <ErrorNote error={run.error} />}
      {run.state === "done" && !run.ok && (
        <p className="text-sm text-stone-600 dark:text-stone-400">
          The downloads finished, and a model failed its test. The message above says why. Close other programs and press
          Test the models again, or choose another model.
        </p>
      )}
    </Card>
  );
}
