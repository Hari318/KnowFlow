import { apiFetch } from "./api";

export function startResearch(workspaceId: string, task: string) {
  return apiFetch<{ job_id: string }>(`/workspaces/${workspaceId}/agent/research`, {
    method: "POST",
    body: JSON.stringify({ task }),
  });
}