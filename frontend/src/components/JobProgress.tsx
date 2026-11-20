import type { JobState } from "../api";
import { Progress } from "./ui";

/** Progress of a background job (index build, passage context, themes) polled from the server. */
export function JobProgress({ job, unit, className = "" }: { job: NonNullable<JobState>; unit?: string; className?: string }) {
  const value = job.total ? job.done / job.total : null;
  const detail = job.total ? `${job.done} of ${job.total}${unit ? ` ${unit}` : ""}` : undefined;
  return (
    <Progress
      className={className}
      label={job.step}
      detail={detail}
      value={value}
      since={job.started ? job.started * 1000 : null}
    />
  );
}
