/** workspace 域的 API 方法（2026-10-17 从 lib/api.ts 逐块搬出，行为不变）。 */
import { ApiError, getActiveLibraryId, json, request } from "../http";
import { } from "../transport";
import type {
  CustomFontItem,
  SettingsSummary,
  RuntimeStatus,
  SettingsChangeArtifact,
  UserPreferences,
  KnowledgeCandidate,
  LearningEvent,
  LegacyMemoryPreview,
  MemoryConfirmationArtifact,
  MemoryOverview,
  NoteAsset,
  NoteImportCapabilities,
  NotePolishResult,
  NoteTranscribeResult,
  PersonalKnowledgeItem,
  ProviderModel,
  ProviderPreset,
  RagBackfillJobResponse,
  RagBackfillResponse,
  RagEmbeddingTestResponse,
  RagOllamaDiscoveryResponse,
  RagSearchTestResponse,
  RagSettingsResponse,
} from "../../../types";
import type { } from "../../chatStreamEvents";
import type {


} from "../types";
import type { } from "../transport";

export const workspaceApi = {
  settings: () => request<SettingsSummary>("/api/settings"),
  patchPreferences: (revision: number, patch: Record<string, unknown>) => request<{ preferences: UserPreferences }>(
    "/api/settings/preferences",
    { method: "PATCH", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ revision, patch }) },
  ),
  customFonts: () => request<{ fonts: CustomFontItem[] }>("/api/settings/fonts"),
  uploadCustomFont: (file: File) => {
    const body = new FormData();
    body.append("file", file);
    return request<{ font: CustomFontItem }>("/api/settings/fonts", { method: "POST", body });
  },
  deleteCustomFont: (fontId: string) => request<{ ok: boolean; id: string }>(
    `/api/settings/fonts/${encodeURIComponent(fontId)}`,
    { method: "DELETE" },
  ),
  providerTest: (provider: string) => request<{ provider: string; model: string; latency_ms: number; response_received: boolean }>(
    `/api/settings/providers/${encodeURIComponent(provider)}/test`,
    { method: "POST" },
  ),
  providerPresets: () => request<{ presets: ProviderPreset[] }>("/api/settings/providers/presets"),
  saveProvider: (body: Record<string, unknown>) => request<{ ok: boolean; name: string }>(
    "/api/settings/providers",
    { method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) },
  ),
  deleteProvider: (name: string) => request<{ ok: boolean; name: string }>(
    `/api/settings/providers/${encodeURIComponent(name)}`,
    { method: "DELETE" },
  ),
  fetchProviderModels: (baseUrl: string, apiKey?: string, providerName?: string) => request<{ ok: boolean; models: ProviderModel[] }>(
    "/api/settings/providers/fetch-models",
    json({ base_url: baseUrl, api_key: apiKey || null, provider_name: providerName || null }),
  ),
  searchProviderTest: (provider: "auto" | "tavily" | "exa") => request<{ provider: string; latency_ms: number; result_count: number }>(
    `/api/settings/search/${encodeURIComponent(provider)}/test`,
    { method: "POST" },
  ),
  runtimeStatus: () => request<RuntimeStatus>("/api/settings/status"),
  ragSettings: () => request<RagSettingsResponse>("/api/settings/rag"),
  saveRagSettings: (body: Record<string, unknown>) => request<RagSettingsResponse>(
    "/api/settings/rag",
    { method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) },
  ),
  testRagEmbedding: (body?: Record<string, unknown> | null) => request<RagEmbeddingTestResponse>(
    "/api/settings/rag/test",
    body ? json(body) : { method: "POST" },
  ),
  backfillRagVectors: (rebuild = false) => request<RagBackfillResponse>(
    "/api/settings/rag/backfill",
    json({ rebuild }),
  ),
  startRagBackfill: (rebuild = false) => request<RagBackfillJobResponse>(
    "/api/settings/rag/backfill",
    json({ rebuild, background: true }),
  ),
  ragBackfillStatus: () => request<RagBackfillJobResponse>("/api/settings/rag/backfill/status"),
  cancelRagBackfill: () => request<RagBackfillJobResponse>("/api/settings/rag/backfill/cancel", { method: "POST" }),
  ragOllamaModels: (url?: string) => request<RagOllamaDiscoveryResponse>(
    `/api/settings/rag/ollama-models${url ? `?url=${encodeURIComponent(url)}` : ""}`,
  ),
  testRagSearch: (query: string, topK = 5, mode = "auto") => request<RagSearchTestResponse>(
    "/api/settings/rag/search-test",
    json({ query, top_k: topK, mode }),
  ),
  llmUsage: (days = 7) => request<{
    days: number; requests: number; errors: number; input_tokens: number; output_tokens: number;
    cache_read_tokens: number; cache_miss_tokens: number; cache_reported: boolean;
    cost_usd: number; cost_reported: boolean; model_distribution: Record<string, number>; provider_distribution: Record<string, number>;
    entries: Array<Record<string, unknown>>;
  }>(`/api/settings/usage?days=${days}`),
  createSettingsProposal: (message: string, chatSessionId?: string) => request<{ chat_session_id: string; artifact: SettingsChangeArtifact }>(
    "/api/settings/proposals",
    json({ message, chat_session_id: chatSessionId || null }),
  ),
  resolveSettingsProposal: (proposalId: string, chatSessionId: string, action: "apply" | "reject") => request<{
    proposal: SettingsChangeArtifact;
    preferences?: UserPreferences | null;
  }>(`/api/settings/proposals/${encodeURIComponent(proposalId)}/${action}`, json({ chat_session_id: chatSessionId })),
  memoryOverview: () => request<MemoryOverview>("/api/memory/overview"),
  memoryKnowledge: (scope = "all", query = "") => request<{ items: PersonalKnowledgeItem[] }>(
    `/api/memory/knowledge?scope=${encodeURIComponent(scope)}&query=${encodeURIComponent(query)}`,
  ),
  knowledgeByDocument: (documentId: string) => request<{ items: PersonalKnowledgeItem[] }>(
    `/api/memory/knowledge/by-document/${encodeURIComponent(documentId)}`,
  ),
  createMemoryKnowledge: (
    body: Pick<PersonalKnowledgeItem, "scope" | "kind" | "title" | "content"> & {
      pinned?: boolean;
      references?: PersonalKnowledgeItem["references"];
      assets?: NoteAsset[];
    },
  ) => request<{ item: PersonalKnowledgeItem }>(
    "/api/memory/knowledge", json(body),
  ),
  updateMemoryKnowledge: (id: string, revision: number, patch: Record<string, unknown>) => request<{ item: PersonalKnowledgeItem }>(
    `/api/memory/knowledge/${encodeURIComponent(id)}`,
    { method: "PATCH", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ revision, patch }) },
  ),
  deleteMemoryKnowledge: (id: string) => request<{ deleted: boolean }>(
    `/api/memory/knowledge/${encodeURIComponent(id)}`, { method: "DELETE" },
  ),
  noteImportCapabilities: () => request<NoteImportCapabilities>("/api/memory/notes/import-capabilities"),
  transcribeNoteFiles: async (
    files: File[],
    options: {
      engine?: "auto" | "vision" | "deepseek_ocr";
      provider?: string;
      scope?: "library" | "global";
      confirmed: boolean;
    },
  ): Promise<NoteTranscribeResult> => {
    const form = new FormData();
    for (const file of files) {
      form.append("files", file);
    }
    form.append("engine", options.engine || "auto");
    if (options.provider) form.append("provider", options.provider);
    form.append("scope", options.scope || "library");
    form.append("confirmed", options.confirmed ? "true" : "false");
    const headers = new Headers();
    const libraryId = getActiveLibraryId();
    if (libraryId) headers.set("X-Bobodan-Library-ID", libraryId);
    const response = await fetch("/api/memory/notes/transcribe", {
      method: "POST",
      headers,
      body: form,
    });
    const payload = await response.json().catch(() => null);
    if (!response.ok) {
      const errObj = payload?.error || payload;
      throw new ApiError(
        errObj?.message || `手写识别失败 (${response.status})`,
        errObj?.code || "note_transcribe_failed",
        response.status,
      );
    }
    return payload as NoteTranscribeResult;
  },
  noteAssetUrl: (assetId: string, scope: "library" | "global" = "library") => {
    const params = new URLSearchParams({ scope });
    const libraryId = getActiveLibraryId();
    if (libraryId) params.set("library", libraryId);
    return `/api/memory/note-assets/${encodeURIComponent(assetId)}/raw?${params.toString()}`;
  },
  deleteNoteAsset: (assetId: string, scope: "library" | "global" = "library") => request<{ deleted: boolean; asset_id: string }>(
    `/api/memory/note-assets/${encodeURIComponent(assetId)}?scope=${encodeURIComponent(scope)}`,
    { method: "DELETE" },
  ),
  exportSingleNote: async (itemId: string): Promise<{ filename: string; content: string }> => {
    const headers = new Headers();
    const libraryId = getActiveLibraryId();
    if (libraryId) headers.set("X-Bobodan-Library-ID", libraryId);
    const response = await fetch(`/api/memory/knowledge/${encodeURIComponent(itemId)}/export`, { headers });
    if (!response.ok) throw new ApiError(`导出笔记失败 (${response.status})`, "note_export_failed", response.status);
    const disposition = response.headers.get("Content-Disposition") || "";
    const utf8Match = disposition.match(/filename\*=UTF-8''([^;]+)/i);
    const plainMatch = disposition.match(/filename="([^"]+)"/i);
    let filename = "bobodan-note.md";
    if (utf8Match?.[1]) {
      try {
        filename = decodeURIComponent(utf8Match[1]);
      } catch {
        filename = utf8Match[1];
      }
    } else if (plainMatch?.[1]) {
      filename = plainMatch[1];
    }
    return { filename, content: await response.text() };
  },
  polishNoteFormula: (
    markdown: string,
    providerOrOptions?: string | { provider?: string; asset_ids?: string[]; scope?: "library" | "global" },
  ) => {
    const opts = typeof providerOrOptions === "string"
      ? { provider: providerOrOptions }
      : (providerOrOptions || {});
    return request<NotePolishResult>(
      "/api/memory/notes/polish-formula",
      json({
        markdown,
        provider: opts.provider || null,
        asset_ids: opts.asset_ids || [],
        scope: opts.scope || "library",
      }),
    );
  },
  memoryCandidates: () => request<{ candidates: KnowledgeCandidate[] }>("/api/memory/candidates"),
  confirmMemoryCandidate: (id: string, edits: Record<string, unknown>) => request<{ item: PersonalKnowledgeItem; candidate: KnowledgeCandidate }>(
    `/api/memory/candidates/${encodeURIComponent(id)}/confirm`, json({ edits }),
  ),
  rejectMemoryCandidate: (id: string) => request<{ candidate: KnowledgeCandidate }>(
    `/api/memory/candidates/${encodeURIComponent(id)}/reject`, json({}),
  ),
  memoryEvents: () => request<{ events: LearningEvent[] }>("/api/memory/events?limit=200"),
  updateReadingProgress: (documentId: string, progress: number, opened = false) => request<{ progress: { document_id: string; progress: number } }>(
    `/api/memory/reading-progress/${encodeURIComponent(documentId)}`,
    { method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ progress, opened }) },
  ),
  legacyMemoryPreview: () => request<LegacyMemoryPreview>("/api/memory/legacy/preview"),
  importLegacyMemory: (selections: Array<{ name: string; scope: "global" | "library"; kind: string }>) => request<{ created: KnowledgeCandidate[]; skipped: string[] }>(
    "/api/memory/legacy/import", json({ selections }),
  ),
  exportMemory: async (scope: "global" | "library" | "all" = "all") => {
    const headers = new Headers();
    if (getActiveLibraryId()) headers.set("X-Bobodan-Library-ID", getActiveLibraryId());
    const response = await fetch(`/api/memory/export?scope=${scope}`, { headers });
    if (!response.ok) throw new ApiError(`导出失败 (${response.status})`, "memory_export_failed", response.status);
    return response.text();
  },
  resolveMemoryProposal: (artifactId: string, chatSessionId: string, action: "confirm" | "reject", warningAcknowledged = false) => request<{ artifact: MemoryConfirmationArtifact }>(
    `/api/chat/memory/proposals/${encodeURIComponent(artifactId)}/${action}`,
    json({ chat_session_id: chatSessionId, warning_acknowledged: warningAcknowledged }),
  ),

  // Knowledge Map — P5E.6
  graphState: (opts: { topic_id?: string; include_candidates?: boolean; view_id?: string } = {}) => {
    const params = new URLSearchParams();
    if (opts.topic_id) params.set("topic_id", opts.topic_id);
    if (opts.include_candidates) params.set("include_candidates", "true");
    if (opts.view_id) params.set("view_id", opts.view_id);
    const qs = params.toString();
    return request<import("../../../types").GraphState>(`/api/graph/state${qs ? `?${qs}` : ""}`);
  },
  legacyGraphPreview: () => request<import("../../../types").LegacyGraphPreview>("/api/graph/legacy/preview"),
  importLegacyGraph: (conceptIds: string[], memoryIds: string[]) => request<{
    concept_candidates: import("../../../types").ConceptCandidate[];
    memory_candidates: import("../../../types").KnowledgeCandidate[];
    archived: boolean;
  }>("/api/graph/legacy/import", json({ concept_ids: conceptIds, memory_ids: memoryIds, archive: true })),
  graphSubgraph: (conceptId: string, viewId?: string) =>
    request<import("../../../types").GraphSubgraph>(
      `/api/graph/subgraph/${encodeURIComponent(conceptId)}${viewId ? `?view_id=${encodeURIComponent(viewId)}` : ""}`,
    ),
  graphConcept: (conceptId: string) =>
    request<import("../../../types").ConceptDetail>(`/api/graph/concepts/${encodeURIComponent(conceptId)}`),
  graphUpsertConcept: (body: Record<string, unknown>) =>
    request<{ concept: import("../../../types").ConceptNode }>("/api/graph/concepts", json(body)),
  graphPatchConcept: (conceptId: string, body: Record<string, unknown>) =>
    request<{ concept: import("../../../types").ConceptNode }>(
      `/api/graph/concepts/${encodeURIComponent(conceptId)}`,
      { method: "PATCH", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) },
    ),
  graphDeleteConcept: (conceptId: string) =>
    request<{ ok: boolean }>(`/api/graph/concepts/${encodeURIComponent(conceptId)}`, { method: "DELETE" }),
  graphAddRelationship: (body: Record<string, unknown>) =>
    request<{ relationship: import("../../../types").RelationshipEdge }>("/api/graph/relationships", json(body)),
  graphDeleteRelationship: (relId: string) =>
    request<{ ok: boolean }>(`/api/graph/relationships/${encodeURIComponent(relId)}`, { method: "DELETE" }),
  // Graph edit (TASKS_LIBRARY_REWORK task 4): validated user edits at /api/kb.
  updateConcept: (conceptId: string, body: { name?: string; definition?: string; aliases?: string[]; note?: string }) =>
    request<{ concept: import("../../../types").ConceptNode }>(
      `/api/kb/concepts/${encodeURIComponent(conceptId)}`,
      { method: "PATCH", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) },
    ),
  createRelationship: (body: { from_id: string; to_id: string; rel_type: string; note?: string }) =>
    request<{ relationship: import("../../../types").RelationshipEdge }>("/api/kb/relationships", json(body)),
  deleteRelationship: (relId: string) =>
    request<{ ok: boolean }>(`/api/kb/relationships/${encodeURIComponent(relId)}`, { method: "DELETE" }),
  graphCandidates: (status = "pending", documentId?: string) =>
    request<{ candidates: import("../../../types").ConceptCandidate[]; count: number }>(
      `/api/graph/candidates?status=${encodeURIComponent(status)}${documentId ? `&document_id=${encodeURIComponent(documentId)}` : ""}`,
    ),
  graphCandidateAction: (
    candidateId: string,
    action: "confirm" | "reject" | "label",
    suppressDays = 14,
    relationEdits: Array<{ candidate_id: string; index: number; enabled: boolean; rel_type: string; direction: "outgoing" | "incoming" }> = [],
  ) =>
    request<{ concept?: import("../../../types").ConceptNode }>(
      `/api/graph/candidates/${encodeURIComponent(candidateId)}/action`,
      json({ action, suppress_days: suppressDays, relation_edits: relationEdits }),
    ),
  graphConfirmCandidates: (
    candidateIds: string[],
    relationEdits: Array<{ candidate_id: string; index: number; enabled: boolean; rel_type: string; direction: "outgoing" | "incoming" }>,
  ) => request<{ concepts: import("../../../types").ConceptNode[]; relationships: import("../../../types").RelationshipEdge[] }>(
    "/api/graph/candidates/confirm",
    json({ candidate_ids: candidateIds, relation_edits: relationEdits }),
  ),
  graphExtract: (body: { document_id: string; document_title: string; content: string; sections?: import("../../../types").DocumentSection[]; document_path?: string; provider?: string }) =>
    request<{ stored: number; tags: string[]; pending_total: number }>("/api/graph/extract", json(body)),
  graphStartExtraction: (body: { document_id: string; document_title: string; content: string; sections?: import("../../../types").DocumentSection[]; document_path?: string; content_version?: string; provider?: string; force?: boolean }) =>
    request<{ run: import("../../../types").GraphExtractionRun; started: boolean }>("/api/graph/extractions", json(body)),
  graphStartBatchExtraction: (body: { document_ids: string[]; provider?: string; force?: boolean }) =>
    request<import("../../../types").BatchExtractionResponse>("/api/graph/extractions/batch", json(body)),
  graphExtractionStatuses: () =>
    request<{ documents: Record<string, import("../../../types").DocumentExtractionStatus> }>("/api/graph/extractions"),
  graphExtraction: (runId: string) =>
    request<{ run: import("../../../types").GraphExtractionRun }>(
      `/api/graph/extractions/${encodeURIComponent(runId)}`,
    ),
  graphRetryFailedSections: (
    runId: string,
    body: { document_id: string; document_title: string; content: string; sections: import("../../../types").DocumentSection[]; content_version?: string; provider?: string },
  ) => request<{ run: import("../../../types").GraphExtractionRun; started: boolean; retried_sections: number }>(
    `/api/graph/extractions/${encodeURIComponent(runId)}/retry`,
    json(body),
  ),
  /** ④ 原文检索：命中带 chunk_id，可直接深链到阅读器定位那一段。 */
  searchKnowledge: (query: string, collection = "material") =>
    request<{ ok: boolean; results: Array<{ chunk_id: string; document_id: string; collection?: string; title?: string; source?: string; text?: string; score?: number }> }>(
      "/api/kb/search",
      json({ query, top_k: 10, collection }),
    ),
  graphSavePositions: (positions: Array<{ concept_id: string; x: number; y: number }>, viewId = "default") =>
    request<{ saved: number }>("/api/graph/positions", json({ positions, view_id: viewId })),
  backupPlan: (includeGlobal = true) =>
    request<import("../../../types").BackupPlan>(`/api/backup/plan?include_global=${includeGlobal ? "true" : "false"}`),
  backupList: () =>
    request<{ backups: import("../../../types").BackupSummary[] }>("/api/backup/list"),
  createBackup: (includeGlobal = true) =>
    request<import("../../../types").BackupSummary>("/api/backup/create", json({ include_global: includeGlobal })),
  backupDownloadUrl: (backupId: string) =>
    `/api/backup/download/${encodeURIComponent(backupId)}`,
  verifyBackupFile: (file: File) => {
    const form = new FormData();
    form.append("file", file);
    return request<import("../../../types").BackupVerification>("/api/backup/verify", {
      method: "POST",
      body: form,
    });
  },
  verifySavedBackup: (backupId: string) => {
    const form = new FormData();
    form.append("backup_id", backupId);
    return request<import("../../../types").BackupVerification>("/api/backup/verify", {
      method: "POST",
      body: form,
    });
  },
  restoreBackupFile: (
    file: File,
    options: { targetDir: string; restoreGlobal: boolean; activate?: boolean; newLibraryId?: boolean },
  ) => {
    const form = new FormData();
    form.append("file", file);
    form.append("target_dir", options.targetDir);
    form.append("restore_global", options.restoreGlobal ? "true" : "false");
    form.append("activate", options.activate === false ? "false" : "true");
    form.append("new_library_id", options.newLibraryId ? "true" : "false");
    return request<import("../../../types").BackupRestoreResult>("/api/backup/restore", {
      method: "POST",
      body: form,
    });
  },
  restoreSavedBackup: (
    backupId: string,
    options: { targetDir: string; restoreGlobal: boolean; activate?: boolean; newLibraryId?: boolean },
  ) => {
    const form = new FormData();
    form.append("backup_id", backupId);
    form.append("target_dir", options.targetDir);
    form.append("restore_global", options.restoreGlobal ? "true" : "false");
    form.append("activate", options.activate === false ? "false" : "true");
    form.append("new_library_id", options.newLibraryId ? "true" : "false");
    return request<import("../../../types").BackupRestoreResult>("/api/backup/restore", {
      method: "POST",
      body: form,
    });
  },
  // P0-1: a run outlives its fetch now, so stopping one is a request to the
  // server rather than a side effect of closing the connection.
};
