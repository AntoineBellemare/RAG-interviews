import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { api, pullModel, type ModelTestResult, type SystemInfo } from "../api";
import { Badge, Button, Card, ErrorNote, PageHeader, Progress, Spinner } from "../components/ui";
import { bytes } from "../lib/format";

const EMBED_PATTERN = /embed|bge|e5-|gte|minilm|nomic/i;

/** The moment a flag turned on, for elapsed times; null while it is off. */
function useStartTime(on: boolean): number | null {
  const [start, setStart] = useState<number | null>(null);
  useEffect(() => setStart(on ? Date.now() : null), [on]);
  return start;
}
const selectClass =
  "rounded-md border-0 bg-white py-1.5 pl-2 text-sm ring-1 ring-stone-300 dark:bg-stone-950 dark:ring-stone-700";

export function Settings() {
  const system = useQuery({ queryKey: ["system"], queryFn: api.system });
  const info = system.data;

  return (
    <div>
      <PageHeader title="Settings" subtitle="Hardware, model runtime and the model used for each task" />
      <div className="max-w-3xl space-y-5 px-6 py-6 sm:px-8">
        <ErrorNote error={system.error} />
        {!info ? (
          !system.error && <Spinner className="text-stone-400" />
        ) : (
          <>
            <Hardware info={info} />
            <LocalModelCard role="embedder" info={info} />
            <LocalModelCard role="reranker" info={info} />
            <Runtime info={info} />
            {info.ollama.running && <GeneratorCard info={info} />}
          </>
        )}
      </div>
    </div>
  );
}

function Hardware({ info }: { info: SystemInfo }) {
  const rec = info.recommendation;
  return (
    <Card className="p-5">
      <h2 className="text-sm font-semibold">Hardware</h2>
      {info.gpus.length ? (
        <ul className="mt-2 space-y-1 text-sm">
          {info.gpus.map((g, i) => (
            <li key={i}>
              {g.name} · {(g.vram_mb / 1024).toFixed(0)} GB of {g.shared ? "memory shared with the GPU" : "GPU memory"}
              {g.unresponsive ? " · not answering" : ""}
            </li>
          ))}
        </ul>
      ) : (
        <p className="mt-2 text-sm text-stone-600 dark:text-stone-400">
          No NVIDIA GPU detected. Models run on the CPU, which is slower.
        </p>
      )}
      {info.gpu_problem && (
        <p className="mt-3 rounded-md bg-amber-50 px-3 py-2 text-sm text-amber-900 dark:bg-amber-500/10 dark:text-amber-200">
          {info.gpu_problem}
        </p>
      )}
      <p className="mt-3 text-sm text-stone-600 dark:text-stone-400">
        The recommended answer model for this computer is <code className="font-mono text-xs">{rec.generator}</code>.{" "}
        {rec.note} Each model below follows this recommendation while it is set to Automatic.
      </p>
      <p className="mt-2 text-sm">
        <Link to="/setup" className="text-teal-700 underline underline-offset-2 dark:text-teal-400">
          Open Setup
        </Link>{" "}
        <span className="text-stone-600 dark:text-stone-400">to download and test every model in one step.</span>
      </p>
      {info.system_disk_free_gb != null && info.system_disk_free_gb < info.low_disk_gb && (
        <p className="mt-3 rounded-md bg-amber-50 px-3 py-2 text-sm text-amber-900 dark:bg-amber-500/10 dark:text-amber-200">
          The system drive has only {info.system_disk_free_gb} GB free. Large answer models also use memory on disk (the
          page file), so they can fail to load. Free {info.low_disk_gb} GB or more there.
        </p>
      )}
    </Card>
  );
}

function TestResult({ result }: { result: ModelTestResult }) {
  if (!result.ok)
    return (
      <div className="mt-3">
        <ErrorNote error={result.error ?? "Test failed"} />
      </div>
    );
  const parts = [`Loaded in ${result.load_s} s`];
  if (result.tokens_per_s != null) parts.push(`${result.tokens_per_s} tokens per second`);
  if (result.per_second != null) parts.push(`${result.per_second} passages per second`);
  if (result.dimensions != null) parts.push(`${result.dimensions} dimensions`);
  if (result.device) parts.push(`on ${result.device === "cuda" ? "the GPU" : result.device}`);
  return (
    <div className="mt-3 rounded-md bg-stone-100 px-3 py-2 text-sm dark:bg-stone-800/60">
      <div className="text-xs text-stone-500">{parts.join(" · ")}</div>
      {result.reply && <p className="mt-1 text-stone-700 dark:text-stone-300">{result.reply}</p>}
    </div>
  );
}

// Embedding and reranking models: Hugging Face models run inside the app ------------------------

const LOCAL_INFO = {
  embedder: {
    title: "Embedding model",
    description: "Turns passages and questions into vectors for meaning-based search. Changing it needs an index rebuild.",
  },
  reranker: {
    title: "Reranking model",
    description: "Reads each candidate passage against the question and reorders the best ones.",
  },
} as const;

function LocalModelCard({ role, info }: { role: "embedder" | "reranker"; info: SystemInfo }) {
  const qc = useQueryClient();
  const catalog = useQuery({
    queryKey: ["local-models"],
    queryFn: api.localModels,
    refetchInterval: (q) =>
      q.state.data && [...q.state.data.embedders, ...q.state.data.rerankers].some((m) => m.download === "running")
        ? 2000
        : false,
  });
  const current = info.settings.models[role];
  const auto = !info.settings.chosen[role];
  const recommended = info.settings.recommended[role];
  const list = (role === "embedder" ? catalog.data?.embedders : catalog.data?.rerankers) ?? [];
  const model = list.find((m) => m.repo === current);
  const [test, setTest] = useState<ModelTestResult | null>(null);

  const save = useMutation({
    mutationFn: (repo: string) => api.saveModels({ [role]: repo }),
    onSuccess: () => {
      setTest(null);
      qc.invalidateQueries({ queryKey: ["system"] });
    },
  });
  const download = useMutation({
    mutationFn: () => api.downloadLocalModel(current),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["local-models"] }),
  });
  const runTest = useMutation({ mutationFn: () => api.testModel(current, role), onSuccess: setTest });
  const downloading = model?.download === "running";
  const downloadStarted = useStartTime(downloading);
  const testStarted = useStartTime(runTest.isPending);

  return (
    <Card className="p-5">
      <div className="flex items-start justify-between gap-3">
        <div className="min-w-0 flex-1">
          <h2 className="text-sm font-semibold">{LOCAL_INFO[role].title}</h2>
          <p className="mt-0.5 text-sm text-stone-600 dark:text-stone-400">{LOCAL_INFO[role].description}</p>
        </div>
        {catalog.isLoading ? (
          <Spinner className="text-stone-400" />
        ) : model?.installed ? (
          <Badge tone="good">On this computer · {bytes(model.size)}</Badge>
        ) : (
          <Badge tone="warn">Needs download</Badge>
        )}
      </div>
      <div className="mt-4 flex flex-wrap items-center gap-2">
        <select value={auto ? "" : current} onChange={(e) => save.mutate(e.target.value)} className={selectClass}>
          <option value="">
            Automatic · {recommended}
            {list.find((m) => m.repo === recommended)?.installed === false ? " · not downloaded" : ""}
          </option>
          {list
            .filter((m) => m.repo !== recommended)
            .map((m) => (
              <option key={m.repo} value={m.repo}>
                {m.repo}
                {m.installed ? "" : " · not downloaded"}
              </option>
            ))}
        </select>
        {model && !model.installed && (
          <Button variant="primary" onClick={() => download.mutate()} disabled={downloading || download.isPending}>
            {downloading ? <Spinner /> : null} {downloading ? "Downloading" : "Download"}
          </Button>
        )}
        {model?.installed && (
          <Button onClick={() => runTest.mutate()} disabled={runTest.isPending}>
            {runTest.isPending ? <Spinner /> : null} Test
          </Button>
        )}
      </div>
      {downloading && (
        <Progress
          className="mt-3"
          label={`Downloading ${current}`}
          detail={model?.download_total ? `${bytes(model.downloaded ?? 0)} of ${bytes(model.download_total)}` : undefined}
          value={model?.download_total ? Math.min(1, (model.downloaded ?? 0) / model.download_total) : null}
          since={downloadStarted}
        />
      )}
      {runTest.isPending && <Progress className="mt-3" label="Loading the model and timing it" value={null} since={testStarted} />}
      {model?.download === "error" && <ErrorNote error={model.error} />}
      <ErrorNote error={runTest.error ?? save.error ?? download.error} />
      {test && <TestResult result={test} />}
    </Card>
  );
}

// Answer model: served by Ollama --------------------------------------------------------------

function Runtime({ info }: { info: SystemInfo }) {
  const o = info.ollama;
  const withoutFiles = o.models.filter((m) => m.usable === false).length;
  return (
    <Card className="p-5">
      <div className="flex items-center justify-between">
        <h2 className="text-sm font-semibold">Model runtime for answers</h2>
        {o.running ? <Badge tone="good">Ollama {o.version} running</Badge> : <Badge tone="bad">Ollama unreachable</Badge>}
      </div>
      {o.running ? (
        <p className="mt-2 text-sm text-stone-600 dark:text-stone-400">
          {o.models.length} model{o.models.length === 1 ? "" : "s"} listed
          {withoutFiles ? `, ${withoutFiles} of them without their files on disk` : ""}. The app reaches Ollama at{" "}
          <code className="font-mono text-xs">{o.url}</code>, on this computer.
        </p>
      ) : (
        <p className="mt-2 text-sm text-stone-600 dark:text-stone-400">
          Install Ollama from ollama.com, start it, then reload this page. The app expects it at{" "}
          <code className="font-mono text-xs">{o.url}</code>. Search works without it.
        </p>
      )}
    </Card>
  );
}

type PullState = { status: string; fraction: number | null; error?: string; done?: boolean };

function GeneratorCard({ info }: { info: SystemInfo }) {
  const qc = useQueryClient();
  const current = info.settings.models.generator;
  const auto = !info.settings.chosen.generator;
  const rec = info.recommendation;
  const installed = new Map(info.ollama.models.map((m) => [m.name.replace(/:latest$/, ""), m]));
  const chatModels = [...installed.keys()].filter((n) => !EMBED_PATTERN.test(n));
  const options = [...new Set([current, ...rec.alternatives, ...chatModels])].filter((n) => n !== rec.generator);
  const model = installed.get(current);
  const fit = info.fits[current];
  /** How a model shows in the list: listed with its files, listed without them, or absent. */
  const availability = (name: string) => {
    const m = installed.get(name);
    if (!m) return " · not installed";
    return m.usable === false ? " · files missing" : "";
  };

  const [pull, setPull] = useState<PullState | null>(null);
  const [test, setTest] = useState<ModelTestResult | null>(null);

  const save = useMutation({
    mutationFn: (name: string) => api.saveModels({ generator: name }),
    onSuccess: () => {
      setTest(null);
      setPull(null);
      qc.invalidateQueries({ queryKey: ["system"] });
    },
  });
  const runTest = useMutation({ mutationFn: () => api.testModel(current, "generator"), onSuccess: setTest });
  const testStarted = useStartTime(runTest.isPending);
  const pullStarted = useStartTime(pull !== null && !pull.done && !pull.error);

  async function download() {
    const layers: Record<string, { total: number; completed: number }> = {};
    let failed = false;
    setPull({ status: "Starting", fraction: 0 });
    try {
      await pullModel(current, (e) => {
        if (e.error) {
          failed = true;
          setPull({ status: "Failed", fraction: null, error: e.error });
          return;
        }
        if (e.digest && e.total) layers[e.digest] = { total: e.total, completed: e.completed ?? 0 };
        const total = Object.values(layers).reduce((s, l) => s + l.total, 0);
        const done = Object.values(layers).reduce((s, l) => s + l.completed, 0);
        setPull({ status: e.status ?? "", fraction: total ? done / total : null, done: e.status === "success" });
      });
    } catch (err) {
      failed = true;
      setPull({ status: "Failed", fraction: null, error: err instanceof Error ? err.message : String(err) });
    } finally {
      if (!failed) qc.invalidateQueries({ queryKey: ["system"] });
    }
  }

  const pulling = pull !== null && !pull.done && !pull.error;
  // Ollama can list a model whose weight files are gone from disk. Its status and the test reveal it.
  const filesMissing = model?.usable === false || (!!test && !test.ok && /not found|pull/i.test(test.error ?? ""));
  const showDownload = !model || filesMissing;

  return (
    <Card className="p-5">
      <div className="flex items-start justify-between gap-3">
        <div className="min-w-0 flex-1">
          <h2 className="text-sm font-semibold">Answer model</h2>
          <p className="mt-0.5 text-sm text-stone-600 dark:text-stone-400">
            Writes search plans, answers with citations, interview sweeps and passage headers.
          </p>
        </div>
        {model && model.usable !== false ? (
          <Badge tone="good">On this computer · {bytes(model.size)}</Badge>
        ) : (
          <Badge tone="warn">{model ? "Files missing" : "Needs download"}</Badge>
        )}
      </div>

      <div className="mt-4 flex flex-wrap items-center gap-2">
        <select value={auto ? "" : current} onChange={(e) => save.mutate(e.target.value)} disabled={pulling} className={selectClass}>
          <option value="">
            Automatic · {rec.generator}
            {availability(rec.generator)}
          </option>
          {options.map((name) => (
            <option key={name} value={name}>
              {name}
              {availability(name)}
              {info.fits[name] && info.fits[name] !== "gpu" && installed.get(name)?.usable !== false
                ? ` · ${info.fits[name] === "too-large" ? "too large" : "partly on the processor"}`
                : ""}
            </option>
          ))}
        </select>
        {showDownload && (
          <Button variant="primary" onClick={download} disabled={pulling}>
            {pulling ? <Spinner /> : null} {filesMissing ? "Download again" : "Download"}
          </Button>
        )}
        {model && !filesMissing && (
          <Button onClick={() => runTest.mutate()} disabled={runTest.isPending}>
            {runTest.isPending ? <Spinner /> : null} Test
          </Button>
        )}
      </div>

      <p className="mt-3 text-sm text-stone-600 dark:text-stone-400">
        {auto ? (
          <>Automatic, chosen for this computer ({info.hardware}).</>
        ) : (
          <>
            You chose this model. The recommended one for this computer is{" "}
            <code className="font-mono text-xs">{rec.generator}</code>.
          </>
        )}
      </p>
      {!auto && (fit === "partial" || fit === "too-large") && (
        <div className="mt-2 rounded-md bg-amber-50 px-3 py-2 text-sm text-amber-900 dark:bg-amber-500/10 dark:text-amber-200">
          On this computer, {current} {info.fit_labels[fit]}.{" "}
          {fit === "partial"
            ? "Questions take longer, and loading can fail when other programs use the memory."
            : "Loading it will fail."}
          <div className="mt-2">
            <Button onClick={() => save.mutate("")} disabled={save.isPending}>
              Use {rec.generator}
            </Button>
          </div>
        </div>
      )}

      {pull && (
        <div className="mt-3 text-sm">
          {pull.error ? (
            <ErrorNote error={pull.error} />
          ) : (
            <Progress
              label={pull.done ? `${current} downloaded` : `Downloading ${current}`}
              detail={pull.done ? undefined : pull.status}
              value={pull.done ? 1 : pull.fraction}
              since={pull.done ? null : pullStarted}
            />
          )}
        </div>
      )}

      {runTest.isPending && (
        <Progress
          className="mt-3"
          label={`Loading ${current} into memory and timing it`}
          detail="up to a minute"
          value={null}
          since={testStarted}
        />
      )}
      <ErrorNote error={runTest.error ?? save.error} />
      {filesMissing && (
        <p className="mt-3 text-sm text-amber-800 dark:text-amber-300">
          Ollama lists this model, but its weight files are missing on disk. Download it again to use it.
        </p>
      )}
      {test && !filesMissing && <TestResult result={test} />}
    </Card>
  );
}
