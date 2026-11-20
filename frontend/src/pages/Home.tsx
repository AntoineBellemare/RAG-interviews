import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { Link, Navigate, useNavigate, useSearchParams } from "react-router-dom";
import { api } from "../api";
import { Button, Card, ErrorNote, PageHeader } from "../components/ui";
import { storageGet, storageSet } from "../lib/format";

export function Home() {
  const [params] = useSearchParams();
  const navigate = useNavigate();
  const qc = useQueryClient();
  const projects = useQuery({ queryKey: ["projects"], queryFn: api.projects });
  const [name, setName] = useState("");
  const create = useMutation({
    mutationFn: api.createProject,
    onSuccess: (project) => {
      qc.invalidateQueries({ queryKey: ["projects"] });
      storageSet("lastProject", project.id);
      navigate(`/p/${project.id}`);
    },
  });

  const last = storageGet("lastProject");
  if (!params.get("new") && last && projects.data?.some((p) => p.id === last)) {
    return <Navigate to={`/p/${last}`} replace />;
  }

  return (
    <div>
      <PageHeader title="Projects" subtitle="A project holds one set of interviews with its search index, saved questions and lexicon." />
      <div className="max-w-3xl space-y-6 px-6 py-6 sm:px-8">
        {projects.data && projects.data.length > 0 && (
          <ul className="grid gap-3 sm:grid-cols-2">
            {projects.data.map((p) => (
              <li key={p.id}>
                <Link
                  to={`/p/${p.id}`}
                  className="block rounded-xl bg-white p-4 ring-1 ring-stone-200 transition hover:ring-teal-600 dark:bg-stone-900 dark:ring-stone-800"
                >
                  <div className="font-medium">{p.name}</div>
                  <div className="mt-1 text-sm text-stone-500">
                    {p.interviews} interview{p.interviews === 1 ? "" : "s"}
                  </div>
                </Link>
              </li>
            ))}
          </ul>
        )}

        <Card className="p-5">
          <form
            onSubmit={(e) => {
              e.preventDefault();
              if (name.trim()) create.mutate(name.trim());
            }}
            className="space-y-3"
          >
            <label htmlFor="name" className="block text-sm font-medium">
              New project
            </label>
            <div className="flex gap-2">
              <input
                id="name"
                value={name}
                onChange={(e) => setName(e.target.value)}
                placeholder="Lakota symbols interviews"
                className="min-w-0 flex-1 rounded-md border-0 bg-white px-3 py-1.5 text-sm ring-1 ring-stone-300 placeholder:text-stone-400 dark:bg-stone-950 dark:ring-stone-700"
              />
              <Button variant="primary" type="submit" disabled={!name.trim() || create.isPending}>
                Create
              </Button>
            </div>
            <ErrorNote error={create.error} />
          </form>
        </Card>
      </div>
    </div>
  );
}
