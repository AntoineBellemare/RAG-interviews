import { useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { Link } from "react-router-dom";
import { api, type ConcordanceLine } from "../api";
import { clock } from "../lib/format";
import { Spinner } from "./ui";

type Sort = "interview" | "left" | "right";

const lastWord = (s: string) => (s.split(" ").pop() ?? "").toLowerCase();
const firstWord = (s: string) => (s.split(" ")[0] ?? "").toLowerCase();

function sortLines(lines: ConcordanceLine[], sort: Sort): ConcordanceLine[] {
  if (sort === "interview") return lines;
  const keyOf = sort === "left" ? (l: ConcordanceLine) => lastWord(l.left) : (l: ConcordanceLine) => firstWord(l.right);
  return [...lines].sort((a, b) => keyOf(a).localeCompare(keyOf(b)));
}

/** Keyword in context: every occurrence of a lexicon term (all spellings) or of any word. */
export function Concordance({ projectId, target }: { projectId: string; target: { term?: string; entryId?: number } }) {
  const [sort, setSort] = useState<Sort>("interview");
  const data = useQuery({
    queryKey: ["concordance", projectId, target],
    queryFn: () => api.concordance(projectId, target),
    enabled: target.entryId != null || !!target.term?.trim(),
  });
  if (data.isLoading) return <Spinner className="text-stone-400" />;
  if (!data.data) return null;
  const lines = sortLines(data.data.lines, sort);
  return (
    <div>
      <div className="flex flex-wrap items-center gap-3 text-sm">
        <span className="font-medium">
          {data.data.total} occurrence{data.data.total === 1 ? "" : "s"} of {data.data.term}
        </span>
        <span className="text-xs text-stone-500">Sort by</span>
        {(["interview", "left", "right"] as Sort[]).map((s) => (
          <button
            key={s}
            onClick={() => setSort(s)}
            className={`rounded-full px-2.5 py-0.5 text-xs ring-1 ring-inset ${
              sort === s ? "bg-stone-800 text-white ring-stone-800 dark:bg-stone-200 dark:text-stone-900" : "text-stone-600 ring-stone-300 dark:text-stone-400 dark:ring-stone-700"
            }`}
          >
            {s === "interview" ? "interview" : s === "left" ? "word before" : "word after"}
          </button>
        ))}
      </div>
      <div className="mt-3 overflow-x-auto rounded-xl bg-white ring-1 ring-stone-200 dark:bg-stone-900 dark:ring-stone-800">
        <table className="w-full text-sm">
          <tbody className="divide-y divide-stone-100 dark:divide-stone-800">
            {lines.map((l, i) => (
              <tr key={`${l.passage_id}-${i}`} className="hover:bg-stone-50 dark:hover:bg-stone-800/40">
                <td className="px-3 py-1.5 font-mono text-xs whitespace-nowrap text-stone-500">{l.code}</td>
                <td className="px-2 py-1.5 text-xs whitespace-nowrap text-stone-500">{l.pseudonym}</td>
                <td className="w-[45%] max-w-0 truncate px-2 py-1.5 text-right text-stone-600 [direction:rtl] dark:text-stone-400">
                  <span className="[direction:ltr] [unicode-bidi:plaintext]">{l.left}</span>
                </td>
                <td className="px-1 py-1.5 font-semibold whitespace-nowrap text-teal-800 dark:text-teal-300">{l.match}</td>
                <td className="w-[45%] max-w-0 truncate px-2 py-1.5 text-stone-600 dark:text-stone-400">{l.right}</td>
                <td className="px-3 py-1.5 text-right whitespace-nowrap">
                  <Link
                    to={`/p/${projectId}/i/${l.interview_id}?turn=${l.turn_first}${l.turn_last !== l.turn_first ? `&to=${l.turn_last}` : ""}`}
                    className="font-mono text-xs text-teal-700 hover:underline dark:text-teal-400"
                    title="Open in transcript"
                  >
                    {clock(l.start_s) || "open"} →
                  </Link>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      {data.data.total > lines.length && <p className="mt-2 text-xs text-stone-500">Showing the first {lines.length}.</p>}
    </div>
  );
}
