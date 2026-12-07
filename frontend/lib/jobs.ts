import { apiFetch } from "./api";

export interface Job<T = unknown> {
  id: string;
  kind: string;
  status: "queued" | "running" | "done" | "failed";
  done: number;
  total: number;
  result: T | null;
  error: string | null;
}

export function getJob<T = unknown>(jobId: string) {
  return apiFetch<Job<T>>(`/jobs/${jobId}`);
}