import { useQuery } from "@tanstack/react-query";
import { Link, NavLink, Outlet, useLocation, useNavigate, useParams } from "react-router-dom";
import { api } from "../api";
import { storageGet } from "../lib/format";

function navClass({ isActive }: { isActive: boolean }) {
  return `rounded-md px-3 py-1.5 text-sm transition-colors ${
    isActive
      ? "bg-stone-200/70 font-medium text-stone-900 dark:bg-stone-800 dark:text-stone-100"
      : "text-stone-600 hover:bg-stone-100 hover:text-stone-900 dark:text-stone-400 dark:hover:bg-stone-800/60 dark:hover:text-stone-100"
  }`;
}

export function Layout() {
  const params = useParams();
  const navigate = useNavigate();
  const location = useLocation();
  const projects = useQuery({ queryKey: ["projects"], queryFn: api.projects });
  const setup = useQuery({ queryKey: ["setup-status"], queryFn: api.setupStatus, staleTime: 60_000 });
  const status = setup.data;
  const features = useQuery({ queryKey: ["features"], queryFn: api.features, staleTime: Infinity });
  const needsSetup = !!status && !status.ready;
  // Outside a project page (Settings), keep showing the last opened project.
  const last = storageGet("lastProject");
  const projectId = params.projectId ?? (projects.data?.some((p) => p.id === last) ? last ?? undefined : undefined);

  return (
    <div className="flex min-h-screen flex-col md:flex-row">
      <aside className="flex shrink-0 flex-col border-b border-stone-200 bg-stone-100/60 md:sticky md:top-0 md:h-screen md:w-60 md:border-r md:border-b-0 dark:border-stone-800 dark:bg-stone-900/40">
        <div className="px-5 pt-5 pb-4">
          <div className="text-[15px] font-semibold tracking-tight">Interview Explorer</div>
          <div className="mt-0.5 text-xs text-stone-500 dark:text-stone-400">Runs locally on this computer</div>
        </div>

        <div className="px-3">
          <label htmlFor="project" className="px-2 text-[11px] font-medium tracking-wider text-stone-500 uppercase">
            Project
          </label>
          <select
            id="project"
            value={projectId ?? ""}
            onChange={(e) => navigate(e.target.value === "__new" ? "/?new=1" : `/p/${e.target.value}`)}
            className="mt-1 w-full rounded-md border-0 bg-white px-2 py-1.5 text-sm ring-1 ring-stone-300 dark:bg-stone-900 dark:ring-stone-700"
          >
            {!projectId && <option value="">Choose a project</option>}
            {projects.data?.map((p) => (
              <option key={p.id} value={p.id}>
                {p.name}
              </option>
            ))}
            <option value="__new">New project…</option>
          </select>
        </div>

        <nav className="mt-4 flex gap-0.5 px-3 pb-3 md:flex-col">
          {projectId && (
            <>
              <NavLink to={`/p/${projectId}`} end className={navClass}>
                Library
              </NavLink>
              <NavLink to={`/p/${projectId}/ask`} className={navClass}>
                Ask
              </NavLink>
              <NavLink to={`/p/${projectId}/search`} className={navClass}>
                Search
              </NavLink>
              {features.data?.themes && (
                <NavLink to={`/p/${projectId}/themes`} className={navClass}>
                  Themes
                </NavLink>
              )}
              <NavLink to={`/p/${projectId}/lexicon`} className={navClass}>
                Lexicon
              </NavLink>
            </>
          )}
          <NavLink to="/settings" className={navClass}>
            Settings
          </NavLink>
          {needsSetup && (
            <NavLink to="/setup" className={navClass}>
              <span className="mr-1.5 inline-block size-2 rounded-full bg-amber-500" aria-hidden />
              Setup
            </NavLink>
          )}
        </nav>

      </aside>

      <main className="min-w-0 flex-1">
        {status?.gpu_problem && (
          <div className="border-b border-amber-200 bg-amber-50 px-6 py-2.5 text-sm text-amber-900 sm:px-8 dark:border-amber-500/20 dark:bg-amber-500/10 dark:text-amber-200">
            {status.gpu_problem}
          </div>
        )}
        {status && needsSetup && location.pathname !== "/setup" && (
          <div className="flex flex-wrap items-center gap-x-3 gap-y-1 border-b border-amber-200 bg-amber-50 px-6 py-2.5 text-sm text-amber-900 sm:px-8 dark:border-amber-500/20 dark:bg-amber-500/10 dark:text-amber-200">
            <span>
              {status.ollama
                ? `Setup is not finished. ${status.missing.join(", ")} still ${status.missing.length === 1 ? "needs" : "need"} downloading.`
                : "Ollama, the program that runs the answer model, is not answering."}
            </span>
            <Link to="/setup" className="font-medium underline underline-offset-2">
              Open Setup
            </Link>
          </div>
        )}
        <Outlet />
      </main>
    </div>
  );
}
