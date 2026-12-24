import { apiFetch } from "./api";

export interface Document {
  id: string;
  collection_id: string;
  uploaded_by: string;
  name: string;
  original_filename: string;
  file_type: string;
  mime_type: string;
  file_size: number;
  version_number: number;
  summary: string | null;
  summary_generated_at: string | null;
  created_at: string;
  updated_at: string;
  is_indexed: boolean;
}

export function listDocuments(workspaceId: string, collectionId: string, search?: string) {
  const query = search ? `?search=${encodeURIComponent(search)}` : "";
  return apiFetch<Document[]>(
    `/workspaces/${workspaceId}/collections/${collectionId}/documents${query}`
  );
}

export async function uploadDocument(
  workspaceId: string,
  collectionId: string,
  file: File
): Promise<Document> {
  const token =
    typeof window !== "undefined" ? localStorage.getItem("access_token") : null;

  const formData = new FormData();
  formData.append("file", file);

  const res = await fetch(
    `${process.env.NEXT_PUBLIC_API_URL}/workspaces/${workspaceId}/collections/${collectionId}/documents`,
    {
      method: "POST",
      headers: token ? { Authorization: `Bearer ${token}` } : {},
      body: formData,
    }
  );

  if (!res.ok) {
    const error = await res.json().catch(() => ({ detail: "Upload failed" }));
    throw new Error(error.detail || "Upload failed");
  }

  return res.json();
}

export function getDownloadUrl(workspaceId: string, collectionId: string, documentId: string) {
  return apiFetch<{ download_url: string }>(
    `/workspaces/${workspaceId}/collections/${collectionId}/documents/${documentId}/download`
  );
}

export function deleteDocument(workspaceId: string, collectionId: string, documentId: string) {
  return apiFetch<void>(
    `/workspaces/${workspaceId}/collections/${collectionId}/documents/${documentId}`,
    { method: "DELETE" }
  );
}

export function summarizeDocument(workspaceId: string, collectionId: string, documentId: string) {
  return apiFetch<Document>(
    `/workspaces/${workspaceId}/collections/${collectionId}/documents/${documentId}/summarize`,
    { method: "POST" }
  );
}

export interface DocumentVersion {
  id: string;
  document_id: string;
  version_number: number;
  file_size: number;
  mime_type: string;
  uploaded_by: string;
  created_at: string;
}

export async function replaceDocument(
  workspaceId: string,
  collectionId: string,
  documentId: string,
  file: File
): Promise<Document> {
  const token = typeof window !== "undefined" ? localStorage.getItem("access_token") : null;
  const formData = new FormData();
  formData.append("file", file);

  const res = await fetch(
    `${process.env.NEXT_PUBLIC_API_URL}/workspaces/${workspaceId}/collections/${collectionId}/documents/${documentId}`,
    {
      method: "PUT",
      headers: token ? { Authorization: `Bearer ${token}` } : {},
      body: formData,
    }
  );

  if (!res.ok) {
    const error = await res.json().catch(() => ({ detail: "Replace failed" }));
    throw new Error(error.detail || "Replace failed");
  }
  return res.json();
}

export function listDocumentVersions(workspaceId: string, collectionId: string, documentId: string) {
  return apiFetch<DocumentVersion[]>(
    `/workspaces/${workspaceId}/collections/${collectionId}/documents/${documentId}/versions`
  );
}

export function getVersionDownloadUrl(
  workspaceId: string,
  collectionId: string,
  documentId: string,
  versionId: string
) {
  return apiFetch<{ download_url: string }>(
    `/workspaces/${workspaceId}/collections/${collectionId}/documents/${documentId}/versions/${versionId}/download`
  );
}

export function ingestDocument(workspaceId: string, collectionId: string, documentId: string) {
  return apiFetch<{ job_id: string }>(
    `/workspaces/${workspaceId}/collections/${collectionId}/documents/${documentId}/ingest`,
    { method: "POST" }
  );
}

export interface ExtractedTask {
  title: string;
  due_date: string | null;
  owner: string | null;
}

export interface ExtractedDate {
  date: string;
  description: string;
}

export interface ExtractedEntity {
  name: string;
  type: string;
  context: string | null;
}

export interface Extraction {
  tasks: ExtractedTask[];
  requirements: string[];
  key_dates: ExtractedDate[];
  entities: ExtractedEntity[];
  markdown: string;
  truncated: boolean;
  analysed_chars: number;
  total_chars: number;
  sections_total: number;
  sections_failed: number;
  items_truncated: boolean;
}

export function extractDocument(workspaceId: string, collectionId: string, documentId: string) {
  return apiFetch<{ job_id: string }>(
    `/workspaces/${workspaceId}/collections/${collectionId}/documents/${documentId}/extract`,
    { method: "POST" }
  );
}

export function compareDocuments(workspaceId: string, collectionId: string, documentIds: string[]) {
  return apiFetch<{ job_id: string }>(
    `/workspaces/${workspaceId}/collections/${collectionId}/documents/compare`,
    { method: "POST", body: JSON.stringify({ document_ids: documentIds }) }
  );
}