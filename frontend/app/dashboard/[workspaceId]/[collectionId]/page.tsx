"use client";

import {useEffect, useRef, useState} from "react";
import {useParams, useRouter} from "next/navigation";
import Link from "next/link";
import {getCollection, deleteCollection, Collection} from "@/lib/collections";
import {
    listDocuments,
    uploadDocument,
    getDownloadUrl,
    deleteDocument,
    Document,
} from "@/lib/documents";
import {replaceDocument, listDocumentVersions, getVersionDownloadUrl, DocumentVersion} from "@/lib/documents";
import {formatFileSize} from "@/lib/format";
import {Button} from "@/components/Button";
import {Card} from "@/components/Card";
import {getUploadLimits, UploadLimits} from "@/lib/config";
import {PreviewModal} from "@/components/PreviewModal";
import {Input} from "@/components/Input";
import {Modal} from "@/components/Modal";
import {Eye, Download, Pencil, RefreshCw, Sparkles, History, MessageSquare, Trash2, Database, CheckCircle2, ListChecks} from "lucide-react";
import {summarizeDocument, ingestDocument} from "@/lib/documents";
import {extractDocument} from "@/lib/documents";
import {getJob} from "@/lib/jobs";

export default function CollectionDetailPage() {
    const {workspaceId, collectionId} = useParams<{
        workspaceId: string;
        collectionId: string;
    }>();
    const router = useRouter();
    const fileInputRef = useRef<HTMLInputElement>(null);

    const [collection, setCollection] = useState<Collection | null>(null);
    const [documents, setDocuments] = useState<Document[]>([]);
    const [error, setError] = useState<string | null>(null);
    const [uploading, setUploading] = useState(false);
    const [uploadError, setUploadError] = useState<string | null>(null);
    const [uploadLimits, setUploadLimits] = useState<UploadLimits | null>(null);
    const [previewDoc, setPreviewDoc] = useState<Document | null>(null);
    const [previewUrl, setPreviewUrl] = useState<string | null>(null);
    const [previewLoading, setPreviewLoading] = useState(false);
    const [search, setSearch] = useState("");

    const [versionsDoc, setVersionsDoc] = useState<Document | null>(null);
    const [versions, setVersions] = useState<DocumentVersion[]>([]);
    const replaceInputRef = useRef<HTMLInputElement>(null);
    const [replacingDocId, setReplacingDocId] = useState<string | null>(null);

    const [summarizingId, setSummarizingId] = useState<string | null>(null);
    const [summaryDoc, setSummaryDoc] = useState<Document | null>(null);

    const [indexingId, setIndexingId] = useState<string | null>(null);
    const [indexMessage, setIndexMessage] = useState<string | null>(null);

    const [extractingId, setExtractingId] = useState<string | null>(null);

    const [extractProgress, setExtractProgress] = useState<{ done: number; total: number } | null>(null);
    const pageActive = useRef(true);

    const [extractNotice, setExtractNotice] = useState<{ noteId: string; docName: string } | null>(null);

    useEffect(() => {
        pageActive.current = true;
        return () => {
            pageActive.current = false; // stop polling if the user leaves the page
        };
    }, []);

    function loadDocuments(searchTerm?: string) {
        listDocuments(workspaceId, collectionId, searchTerm)
            .then(setDocuments)
            .catch((err) => setError(err.message));
    }

    useEffect(() => {
        getCollection(workspaceId, collectionId)
            .then(setCollection)
            .catch((err) => setError(err.message));
        getUploadLimits().then(setUploadLimits).catch(() => {
        });
    }, [workspaceId, collectionId]);

    useEffect(() => {
        const timeout = setTimeout(() => {
            loadDocuments(search || undefined);
        }, 400);
        return () => clearTimeout(timeout);
        // eslint-disable-next-line react-hooks/exhaustive-deps
    }, [search]);

    async function handleDeleteCollection() {
        if (!confirm("Delete this collection? This cannot be undone.")) return;
        try {
            await deleteCollection(workspaceId, collectionId);
            router.push(`/dashboard/${workspaceId}`);
        } catch (err) {
            setError(err instanceof Error ? err.message : "Delete failed");
        }
    }

    async function handleFileSelected(e: React.ChangeEvent<HTMLInputElement>) {
        const file = e.target.files?.[0];
        if (!file) return;

        setUploading(true);
        setUploadError(null);
        try {
            await uploadDocument(workspaceId, collectionId, file);
            loadDocuments();
        } catch (err) {
            setUploadError(err instanceof Error ? err.message : "Upload failed");
        } finally {
            setUploading(false);
            if (fileInputRef.current) fileInputRef.current.value = "";
        }
    }

    async function handleDownload(documentId: string, filename: string) {
        try {
            const {download_url} = await getDownloadUrl(workspaceId, collectionId, documentId);

            const fileRes = await fetch(download_url);
            const blob = await fileRes.blob();

            const blobUrl = window.URL.createObjectURL(blob);
            const link = document.createElement("a");
            link.href = blobUrl;
            link.download = filename;
            document.body.appendChild(link);
            link.click();
            document.body.removeChild(link);
            window.URL.revokeObjectURL(blobUrl);
        } catch (err) {
            setError(err instanceof Error ? err.message : "Download failed");
        }
    }

    async function handleDeleteDocument(documentId: string) {
        if (!confirm("Delete this document?")) return;
        try {
            await deleteDocument(workspaceId, collectionId, documentId);
            loadDocuments();
        } catch (err) {
            setError(err instanceof Error ? err.message : "Delete failed");
        }
    }

    async function handlePreview(doc: Document) {
        setPreviewDoc(doc);
        setPreviewLoading(true);
        setPreviewUrl(null);
        try {
            const {download_url} = await getDownloadUrl(workspaceId, collectionId, doc.id);
            setPreviewUrl(download_url);
        } catch (err) {
            setUploadError(err instanceof Error ? err.message : "Failed to load preview");
            setPreviewDoc(null);
        } finally {
            setPreviewLoading(false);
        }
    }

    async function handleReplaceSelected(e: React.ChangeEvent<HTMLInputElement>) {
        const file = e.target.files?.[0];
        if (!file || !replacingDocId) return;
        try {
            await replaceDocument(workspaceId, collectionId, replacingDocId, file);
            loadDocuments(search || undefined);
        } catch (err) {
            setUploadError(err instanceof Error ? err.message : "Replace failed");
        } finally {
            setReplacingDocId(null);
            if (replaceInputRef.current) replaceInputRef.current.value = "";
        }
    }

    async function handleShowVersions(doc: Document) {
        setVersionsDoc(doc);
        try {
            const v = await listDocumentVersions(workspaceId, collectionId, doc.id);
            setVersions(v);
        } catch (err) {
            setUploadError(err instanceof Error ? err.message : "Failed to load versions");
        }
    }

    async function handleDownloadVersion(versionId: string, versionNumber: number) {
        if (!versionsDoc) return;
        try {
            const {download_url} = await getVersionDownloadUrl(
                workspaceId, collectionId, versionsDoc.id, versionId
            );
            const fileRes = await fetch(download_url);
            const blob = await fileRes.blob();
            const blobUrl = window.URL.createObjectURL(blob);
            const link = document.createElement("a");
            link.href = blobUrl;
            link.download = `v${versionNumber}_${versionsDoc.original_filename}`;
            document.body.appendChild(link);
            link.click();
            document.body.removeChild(link);
            window.URL.revokeObjectURL(blobUrl);
        } catch (err) {
            setUploadError(err instanceof Error ? err.message : "Download failed");
        }
    }

    async function handleSummarize(doc: Document) {
        setSummarizingId(doc.id);
        setUploadError(null);
        try {
            const updated = await summarizeDocument(workspaceId, collectionId, doc.id);
            loadDocuments(search || undefined);
            setSummaryDoc(updated);
        } catch (err) {
            setUploadError(err instanceof Error ? err.message : "Summarization failed");
        } finally {
            setSummarizingId(null);
        }
    }

    async function handleIndex(doc: Document) {
        setIndexingId(doc.id);
        setUploadError(null);
        setIndexMessage(null);
        try {
            const {chunks_created} = await ingestDocument(workspaceId, collectionId, doc.id);
            setIndexMessage(`"${doc.name}" is ready for Ask AI (${chunks_created} chunks indexed).`);
            loadDocuments(search || undefined);
        } catch (err) {
            setUploadError(err instanceof Error ? err.message : "Indexing failed");
        } finally {
            setIndexingId(null);
        }
    }

    async function handleExtract(doc: Document) {
        setUploadError(null);
        setExtractNotice(null);
        setExtractingId(doc.id);
        setExtractProgress({done: 0, total: 0});
        try {
            const {job_id} = await extractDocument(workspaceId, collectionId, doc.id);
            const startedAt = Date.now();
            while (pageActive.current) {
                await new Promise((resolve) => setTimeout(resolve, 2000));
                const job = await getJob<{ note_id: string }>(job_id);
                setExtractProgress({done: job.done, total: job.total});
                if (job.status === "done" && job.result) {
                    setExtractNotice({noteId: job.result.note_id, docName: doc.name});
                    break;
                }
                if (job.status === "failed") {
                    throw new Error(job.error || "Extraction failed");
                }
                if (Date.now() - startedAt > 15 * 60 * 1000) {
                    throw new Error("Extraction is taking too long. Please try again.");
                }
            }
        } catch (err) {
            if (pageActive.current) {
                setUploadError(err instanceof Error ? err.message : "Extraction failed");
            }
        } finally {
            if (pageActive.current) {
                setExtractingId(null);
                setExtractProgress(null);
            }
        }
    }

    if (error) return <p className="text-danger">{error}</p>;
    if (!collection) return <p className="text-muted">Loading...</p>;
    const extractPercent =
    extractProgress && extractProgress.total > 0
        ? Math.round((extractProgress.done / extractProgress.total) * 100)
        : 0;

    return (
        <div>
            <Link
                href={`/dashboard/${workspaceId}`}
                className="text-sm text-muted hover:text-foreground"
            >
                ← Back to workspace
            </Link>

            <Card className="w-full mt-4">
                <div className="flex items-start justify-between">
                    <div>
                        <h1 className="text-xl font-medium text-foreground">{collection.name}</h1>
                        {collection.description && (
                            <p className="text-sm text-muted mt-1">{collection.description}</p>
                        )}
                    </div>
                    <div className="flex gap-2">
                        <Link href={`/dashboard/${workspaceId}/${collectionId}/edit`}>
                            <Button
                                variant="secondary"
                                title="Edit"
                            >
                                <Pencil size={16}/>
                            </Button>
                        </Link>
                        <Button
                                variant="danger"
                                title="Delete"
                                onClick={handleDeleteCollection}
                            >
                                <Trash2 size={16}/>
                        </Button>
                    </div>
                </div>
            </Card>

            <div className="flex items-center justify-between mt-8 mb-2">
                <h2 className="text-lg font-medium text-foreground">Documents</h2>
                <div>
                    <input
                        ref={fileInputRef}
                        type="file"
                        accept={uploadLimits ? uploadLimits.allowed_extensions.map((e) => `.${e}`).join(",") : undefined}
                        onChange={handleFileSelected}
                        className="hidden"
                        id="file-upload"
                    />
                    <input
                        ref={replaceInputRef}
                        type="file"
                        onChange={handleReplaceSelected}
                        className="hidden"
                    />
                    <label htmlFor="file-upload">
                        <Button
                            type="button"
                            disabled={uploading}
                            onClick={() => fileInputRef.current?.click()}
                        >
                            {uploading ? "Uploading..." : "+ Upload document"}
                        </Button>
                    </label>
                </div>
            </div>

            <p className="text-xs text-muted mb-1">
                {uploadLimits
                    ? `${uploadLimits.allowed_extensions.map((e) => e.toUpperCase()).join(", ")} — up to ${uploadLimits.max_upload_size_mb}MB`
                    : ""}
            </p>
            {uploadError && <p className="text-xs text-danger mb-4">{uploadError}</p>}
            {indexMessage && <p className="text-xs text-accent mb-4">{indexMessage}</p>}
            {extractNotice && (
                <p className="text-xs text-accent mb-4">
                    Extract of &quot;{extractNotice.docName}&quot; saved to your notes.{" "}
                    <Link
                        href={`/dashboard/${workspaceId}/notes/${extractNotice.noteId}`}
                        className="underline"
                    >
                        Open note
                    </Link>
                </p>
            )}
            <Input
                type="text"
                placeholder="Search documents..."
                value={search}
                onChange={(e) => setSearch(e.target.value)}
                className="mb-4"
            />
            <div className="flex flex-col gap-3">
                {documents.map((doc) => (
                    <Card
                        key={doc.id}
                        className={`w-full flex items-center justify-between transition-colors ${
                            doc.is_indexed ? "ring-1 ring-emerald-500/60" : ""
                        }`}
                    >
                        <div>
                            <div className="flex items-center gap-2">
                                <h3 className="font-medium text-foreground">{doc.name}</h3>
                                {doc.is_indexed && (
                                    <span
                                        title="Indexed — Ask AI can answer from this document"
                                        className="inline-flex items-center gap-1 rounded-full bg-emerald-500/15 px-2 py-0.5 text-xs font-medium text-emerald-400"
                                    >
                                        <CheckCircle2 size={12}/>
                                            AI ready
                                    </span>
                                )}
                            </div>
                            <p className="text-xs text-muted mt-1">
                                {doc.file_type.toUpperCase()} · {formatFileSize(doc.file_size)} ·
                                v{doc.version_number} ·{" "}
                                {new Date(doc.created_at).toLocaleDateString()}
                            </p>
                            {extractingId === doc.id && (
                                <div className="mt-2 flex items-center gap-2">
                                    <div className="h-1.5 w-48 overflow-hidden rounded-full bg-muted/30">
                                        <div
                                            className={`h-full rounded-full bg-accent transition-all duration-500 ${
                                                extractPercent === 0 ? "animate-pulse" : ""
                                            }`}
                                            style={{width: `${Math.max(extractPercent, 6)}%`}}
                                        />
                                    </div>
                                    <span className="text-xs text-muted">
                                        {extractPercent === 0
                                            ? "Starting..."
                                            : `Extracting... ${extractPercent}%`}{" "}
                                            · you can leave this page, the result will appear in your notes
                                    </span>
                                </div>
                            )}
                        </div>
                        <div className="flex gap-2">
                            <Button
                                variant="secondary"
                                title={doc.summary ? "View summary" : "Summarize"}
                                disabled={summarizingId === doc.id}
                                onClick={() => {
                                    setUploadError(null);
                                    if (doc.summary) {
                                        setSummaryDoc(doc);
                                    } else {
                                        handleSummarize(doc);
                                    }
                                }}
                            >
                                <Sparkles size={16}/>
                            </Button>
                            {summarizingId === doc.id && (
                                <span className="text-xs text-muted self-center">Summarizing...</span>
                            )}
                            <Button
                                variant="secondary"
                                title="Extract tasks, dates and entities"
                                disabled={extractingId !== null}
                                onClick={() => handleExtract(doc)}
                            >
                                <ListChecks size={16}/>
                            </Button>

                            {!doc.is_indexed && (
                                <>
                                    <Button
                                        variant="secondary"
                                        title="Not searchable by AI yet — click to index"
                                        disabled={indexingId === doc.id}
                                        onClick={() => handleIndex(doc)}
                                    >
                                        <Database size={16}/>
                                    </Button>
                                    {indexingId === doc.id && (
                                        <span className="text-xs text-muted self-center">Indexing...</span>
                                    )}
                                </>
                            )}
                            {doc.is_indexed && (
                                <Button
                                    variant="secondary"
                                    title="Ask AI about this document"
                                    onClick={() =>
                                        router.push(
                                            `/dashboard/${workspaceId}/ask?document=${doc.id}&name=${encodeURIComponent(doc.name)}`
                                        )
                                    }
                                >
                                    <MessageSquare size={16}/>
                                </Button>
                            )}
                            <Button
                                variant="secondary"
                                title="Preview"
                                onClick={() => handlePreview(doc)}
                            >
                                <Eye size={16}/>
                            </Button>
                            <Button
                                variant="secondary"
                                title="Download"
                                onClick={() => handleDownload(doc.id, doc.original_filename)}
                            >
                                <Download size={16}/>
                            </Button>
                            <Button
                                variant="secondary"
                                title="Replace"
                                onClick={() => {
                                    setReplacingDocId(doc.id);
                                    replaceInputRef.current?.click();
                                }}
                            >
                                <RefreshCw size={16}/>
                            </Button>
                            <Button
                                variant="secondary"
                                title="Version history"
                                onClick={() => handleShowVersions(doc)}
                            >
                                <History size={16}/>
                            </Button>
                            <Button
                                variant="danger"
                                title="Delete"
                                onClick={() => handleDeleteDocument(doc.id)}
                            >
                                <Trash2 size={16}/>
                            </Button>
                        </div>
                    </Card>
                ))}
                {documents.length === 0 && (
                    <p className="text-muted text-sm">No documents yet — upload your first one.</p>
                )}
            </div>
            <PreviewModal
                open={previewDoc !== null}
                onClose={() => setPreviewDoc(null)}
                fileType={previewDoc?.file_type || ""}
                fileName={previewDoc?.name || ""}
                downloadUrl={previewUrl}
                loading={previewLoading}
            />
            <Modal open={versionsDoc !== null} onClose={() => setVersionsDoc(null)}>
                <h2 className="text-lg font-medium text-foreground mb-4 break-words">
                    Version history — {versionsDoc?.name}
                </h2>
                <div className="flex flex-col gap-2 max-h-96 overflow-auto">
                    <div className="flex items-center justify-between px-3 py-2 rounded bg-background">
            <span className="text-sm text-foreground">
              v{versionsDoc?.version_number} (current)
            </span>
                    </div>
                    {versions.map((v) => (
                        <div key={v.id} className="flex items-center justify-between px-3 py-2 rounded bg-background">
                            <div>
                                <span className="text-sm text-foreground">v{v.version_number}</span>
                                <span className="text-xs text-muted ml-2">
                  {formatFileSize(v.file_size)} · {new Date(v.created_at).toLocaleDateString()}
                </span>
                            </div>
                            <Button
                                variant="secondary"
                                title="Download this version"
                                onClick={() => handleDownloadVersion(v.id, v.version_number)}
                            >
                                <Download size={16}/>
                            </Button>
                        </div>
                    ))}
                    {versions.length === 0 && (
                        <p className="text-muted text-sm">No previous versions yet.</p>
                    )}
                </div>
            </Modal>
            <Modal open={summaryDoc !== null} onClose={() => setSummaryDoc(null)} size="lg">
                <h2 className="text-lg font-medium text-foreground mb-2 break-words">
                    Summary — {summaryDoc?.name}
                </h2>
                {summaryDoc?.summary_generated_at && (
                    <p className="text-xs text-muted mb-4">
                        Generated {new Date(summaryDoc.summary_generated_at).toLocaleString()}
                    </p>
                )}
                <div className="text-sm text-foreground space-y-2">
                    {summaryDoc?.summary?.split("\n").map((line, i) => {
                        const trimmed = line.trim().replace(/\*\*/g, "");
                        if (!trimmed) return null;

                        if (trimmed.startsWith("- ") || trimmed.startsWith("• ")) {
                            return (
                                <div key={i} className="flex gap-2 pl-1">
                                    <span className="text-accent">•</span>
                                    <span>{trimmed.replace(/^[-•]\s*/, "")}</span>
                                </div>
                            );
                        }

                        return <p key={i}>{trimmed}</p>;
                    })}
                </div>
            </Modal>
        </div>
    );
}