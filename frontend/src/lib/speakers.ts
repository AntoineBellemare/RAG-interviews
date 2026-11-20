import type { Role, Speaker } from "../api";

export type SpeakerStyle = { dot: string; chip: string; text: string };

// Full class strings so Tailwind keeps them in the build.
const PARTICIPANT: SpeakerStyle[] = [
  {
    dot: "bg-indigo-500",
    chip: "bg-indigo-50 text-indigo-800 ring-indigo-200 dark:bg-indigo-500/15 dark:text-indigo-200 dark:ring-indigo-400/30",
    text: "text-indigo-700 dark:text-indigo-300",
  },
  {
    dot: "bg-amber-500",
    chip: "bg-amber-50 text-amber-900 ring-amber-200 dark:bg-amber-500/15 dark:text-amber-200 dark:ring-amber-400/30",
    text: "text-amber-700 dark:text-amber-300",
  },
  {
    dot: "bg-emerald-500",
    chip: "bg-emerald-50 text-emerald-800 ring-emerald-200 dark:bg-emerald-500/15 dark:text-emerald-200 dark:ring-emerald-400/30",
    text: "text-emerald-700 dark:text-emerald-300",
  },
  {
    dot: "bg-rose-500",
    chip: "bg-rose-50 text-rose-800 ring-rose-200 dark:bg-rose-500/15 dark:text-rose-200 dark:ring-rose-400/30",
    text: "text-rose-700 dark:text-rose-300",
  },
  {
    dot: "bg-sky-500",
    chip: "bg-sky-50 text-sky-800 ring-sky-200 dark:bg-sky-500/15 dark:text-sky-200 dark:ring-sky-400/30",
    text: "text-sky-700 dark:text-sky-300",
  },
];

const INTERVIEWER: SpeakerStyle = {
  dot: "bg-stone-400",
  chip: "bg-stone-100 text-stone-700 ring-stone-200 dark:bg-stone-800 dark:text-stone-300 dark:ring-stone-700",
  text: "text-stone-600 dark:text-stone-400",
};

const OTHER: SpeakerStyle = {
  dot: "bg-violet-400",
  chip: "bg-violet-50 text-violet-800 ring-violet-200 dark:bg-violet-500/15 dark:text-violet-200 dark:ring-violet-400/30",
  text: "text-violet-700 dark:text-violet-300",
};

export function speakerStyles(speakers: Pick<Speaker, "label" | "role" | "ord">[]): Record<string, SpeakerStyle> {
  const styles: Record<string, SpeakerStyle> = {};
  let p = 0;
  for (const s of [...speakers].sort((a, b) => a.ord - b.ord)) {
    styles[s.label] = s.role === "interviewer" ? INTERVIEWER : s.role === "other" ? OTHER : PARTICIPANT[p++ % PARTICIPANT.length];
  }
  return styles;
}

export const ROLE_LABEL: Record<Role, string> = {
  interviewer: "Interviewer",
  participant: "Participant",
  other: "Other",
};
