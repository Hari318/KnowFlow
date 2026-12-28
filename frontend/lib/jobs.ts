import { apiFetch } from "./api";

export interface Job<T = unknown> {
  id: string;
  kind: string;
  status: "queued" | "running" | "done" | "failed";
  done: number;
  total: number;
  result: T | null;
  error: string | null;
  message: string | null;
}

export function getJob<T = unknown>(jobId: string) {
  return apiFetch<Job<T>>(`/jobs/${jobId}`);
}

export async function waitForJob<T>(
  jobId: string,
  onProgress: (done: number, total: number, message?: string | null) => void,
  isActive: () => boolean,
  timeoutMs = 15 * 60 * 1000
): Promise<T | null> {
  const startedAt = Date.now();
  while (isActive()) {
    await new Promise((resolve) => setTimeout(resolve, 2000));
    const job = await getJob<T>(jobId);
    onProgress(job.done, job.total, job.message);
    if (job.status === "done" && job.result) return job.result;
    if (job.status === "failed") throw new Error(job.error || "The job failed");
    if (Date.now() - startedAt > timeoutMs) {
      throw new Error("This is taking too long. Please try again.");
    }
  }
  return null; // the user left the page
}