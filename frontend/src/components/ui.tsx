import { useEffect, useRef, useState, type ButtonHTMLAttributes, type ReactNode } from "react";

type Variant = "primary" | "secondary" | "ghost" | "danger";

const VARIANTS: Record<Variant, string> = {
  primary: "bg-teal-700 text-white hover:bg-teal-800 disabled:bg-teal-700/50 dark:bg-teal-600 dark:hover:bg-teal-500",
  secondary:
    "bg-white text-stone-800 ring-1 ring-stone-300 hover:bg-stone-50 disabled:opacity-50 dark:bg-stone-900 dark:text-stone-100 dark:ring-stone-700 dark:hover:bg-stone-800",
  ghost: "text-stone-600 hover:bg-stone-100 hover:text-stone-900 dark:text-stone-400 dark:hover:bg-stone-800 dark:hover:text-stone-100",
  danger: "text-rose-700 hover:bg-rose-50 dark:text-rose-400 dark:hover:bg-rose-500/10",
};

export function Button({
  variant = "secondary",
  className = "",
  ...props
}: ButtonHTMLAttributes<HTMLButtonElement> & { variant?: Variant }) {
  return (
    <button
      className={`inline-flex items-center justify-center gap-1.5 rounded-md px-3 py-1.5 text-sm font-medium transition-colors disabled:cursor-not-allowed ${VARIANTS[variant]} ${className}`}
      {...props}
    />
  );
}

export function Card({ children, className = "" }: { children: ReactNode; className?: string }) {
  return (
    <section
      className={`rounded-xl bg-white ring-1 ring-stone-200 dark:bg-stone-900 dark:ring-stone-800 ${className}`}
    >
      {children}
    </section>
  );
}

type Tone = "neutral" | "good" | "warn" | "bad";

const TONES: Record<Tone, string> = {
  neutral: "bg-stone-100 text-stone-700 dark:bg-stone-800 dark:text-stone-300",
  good: "bg-emerald-50 text-emerald-800 dark:bg-emerald-500/15 dark:text-emerald-300",
  warn: "bg-amber-50 text-amber-900 dark:bg-amber-500/15 dark:text-amber-300",
  bad: "bg-rose-50 text-rose-800 dark:bg-rose-500/15 dark:text-rose-300",
};

export function Badge({ tone = "neutral", children }: { tone?: Tone; children: ReactNode }) {
  return (
    <span className={`inline-flex shrink-0 items-center rounded-full px-2 py-0.5 text-xs font-medium whitespace-nowrap ${TONES[tone]}`}>
      {children}
    </span>
  );
}

export function Spinner({ className = "" }: { className?: string }) {
  return (
    <span
      aria-hidden
      className={`inline-block size-4 animate-spin rounded-full border-2 border-current border-r-transparent ${className}`}
    />
  );
}

export function PageHeader({ title, subtitle, actions }: { title: ReactNode; subtitle?: ReactNode; actions?: ReactNode }) {
  return (
    <header className="flex flex-wrap items-end justify-between gap-4 border-b border-stone-200 px-6 py-5 sm:px-8 dark:border-stone-800">
      <div className="min-w-0">
        <h1 className="truncate text-xl font-semibold tracking-tight">{title}</h1>
        {subtitle && <div className="mt-1 text-sm text-stone-500 dark:text-stone-400">{subtitle}</div>}
      </div>
      {actions && <div className="flex items-center gap-2">{actions}</div>}
    </header>
  );
}

// Progress ---------------------------------------------------------------------------------

/** "45 s", "3 min 10 s", "1 h 05 min". */
export function seconds(s: number): string {
  const t = Math.max(0, Math.round(s));
  if (t < 60) return `${t} s`;
  if (t < 3600) return `${Math.floor(t / 60)} min ${String(t % 60).padStart(2, "0")} s`;
  return `${Math.floor(t / 3600)} h ${String(Math.floor((t % 3600) / 60)).padStart(2, "0")} min`;
}

/** Seconds since a moment (milliseconds since 1970), refreshed every second. */
export function useElapsed(since: number | null | undefined): number | null {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    if (since == null) return;
    const timer = window.setInterval(() => setNow(Date.now()), 1000);
    return () => window.clearInterval(timer);
  }, [since]);
  return since == null ? null : Math.max(0, (now - since) / 1000);
}

/** Seconds left, from the pace observed since this step began on the page. */
export function useEta(step: string, value: number | null): number | null {
  const start = useRef<{ step: string; t: number; v: number } | null>(null);
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    const timer = window.setInterval(() => setNow(Date.now()), 1000);
    return () => window.clearInterval(timer);
  }, []);
  if (value == null) {
    start.current = null;
    return null;
  }
  if (!start.current || start.current.step !== step || value < start.current.v) {
    start.current = { step, t: Date.now(), v: value };
    return null;
  }
  const spent = (now - start.current.t) / 1000;
  const gained = value - start.current.v;
  if (spent < 8 || gained < 0.02 || value >= 1) return null;
  return (spent / gained) * (1 - value);
}

/** A thin bar: value from 0 to 1, or null while the amount of work is unknown. */
export function ProgressBar({ value, className = "" }: { value: number | null; className?: string }) {
  const pct = value == null ? undefined : Math.round(Math.min(1, Math.max(0, value)) * 100);
  return (
    <div
      role="progressbar"
      aria-valuemin={0}
      aria-valuemax={100}
      aria-valuenow={pct}
      className={`relative h-1.5 w-full overflow-hidden rounded-full bg-stone-200 dark:bg-stone-800 ${className}`}
    >
      {pct == null ? (
        <div className="progress-slide absolute inset-y-0 w-1/3 rounded-full bg-teal-600" />
      ) : (
        <div className="h-full rounded-full bg-teal-600 transition-[width] duration-500" style={{ width: `${Math.max(pct, 2)}%` }} />
      )}
    </div>
  );
}

/** A labelled progress bar with the elapsed time and, once the pace is known, the time left. */
export function Progress({
  label,
  value,
  detail,
  since,
  className = "",
}: {
  label: ReactNode;
  value: number | null;
  detail?: ReactNode;
  since?: number | null;
  className?: string;
}) {
  const elapsed = useElapsed(since);
  const eta = useEta(typeof label === "string" ? label : "", value);
  const parts: ReactNode[] = [];
  if (detail) parts.push(detail);
  if (value != null) parts.push(`${Math.round(value * 100)}%`);
  if (elapsed != null && elapsed >= 1) parts.push(seconds(elapsed));
  if (eta != null) parts.push(`about ${seconds(eta)} left`);
  return (
    <div className={className}>
      <div className="flex flex-wrap items-baseline justify-between gap-x-3 gap-y-0.5 text-sm">
        <span className="text-stone-700 dark:text-stone-300">{label}</span>
        <span className="text-xs text-stone-500 tabular-nums">
          {parts.map((p, i) => (
            <span key={i}>
              {i > 0 && " · "}
              {p}
            </span>
          ))}
        </span>
      </div>
      <ProgressBar value={value} className="mt-1.5" />
    </div>
  );
}

/** Steps of a run as segments: finished ones full, the current one filling or moving. */
export function StageProgress({ stages, current, value = null }: { stages: string[]; current: number; value?: number | null }) {
  return (
    <div>
      <div className="flex gap-1.5">
        {stages.map((s, i) => (
          <div key={s} className="min-w-0 flex-1">
            {i < current ? (
              <div className="h-1.5 rounded-full bg-teal-600" />
            ) : i === current ? (
              <ProgressBar value={value} />
            ) : (
              <div className="h-1.5 rounded-full bg-stone-200 dark:bg-stone-800" />
            )}
            <div
              className={`mt-1 truncate text-[11px] ${
                i === current ? "font-medium text-stone-700 dark:text-stone-200" : i < current ? "text-stone-500" : "text-stone-400"
              }`}
            >
              {s}
            </div>
          </div>
        ))}
      </div>
    </div>
  );
}

export function ErrorNote({ error }: { error: unknown }) {
  if (!error) return null;
  return (
    <p className="rounded-md bg-rose-50 px-3 py-2 text-sm text-rose-800 dark:bg-rose-500/10 dark:text-rose-300">
      {error instanceof Error ? error.message : String(error)}
    </p>
  );
}
