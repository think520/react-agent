export type AttributionKind = "local" | "local_extension" | "web" | "ai" | "unverified" | "mixed";

export interface SourceRef {
  source_type: "local" | "web";
  source_id: string;
  title: string;
  url?: string | null;
  document_id?: string | null;
  chunk_id?: string | null;
  heading?: string | null;
  page?: number | null;
  slide?: number | null;
  collection?: "material" | "wiki" | null;
  wiki_type?: "source" | "entity" | "concept" | "analysis" | "question" | "note" | null;
  domain?: string | null;
  accessed_at?: string | null;
  snapshot_id?: string | null;
  reader?: "direct" | "jina" | null;
  excerpt?: string | null;
  /** W2-EVID-01：回答正文里引用这条来源时用的标签（后端按 source_id 确定性生成）。 */
  cite_label?: string | null;
}

export interface CitationSupportWarning {
  cite_label: string;
  claim: string;
  reason_code: "polarity_contradiction" | "low_overlap" | string;
  reason: string;
  evidence_excerpt?: string;
  source_title?: string;
}

export interface Attribution {
  kind: AttributionKind;
  sources: SourceRef[];
  status?: "found" | "no_hit";
  support_warnings?: CitationSupportWarning[];
}

export interface ChatAttachment {
  type: "image" | "file";
  name: string;
  mime_type?: string;
  data_url?: string;
  text?: string;
  char_count?: number;
  truncated?: boolean;
  ocr_method?: string;
  page_count?: number;
  warnings?: string[];
}

export interface ChatMessage {
  role: "user" | "assistant";
  content: string;
  attribution?: Attribution;
  pending?: boolean;
  failed?: boolean;
  /** Set when the user stopped an in-flight run; the content is a partial answer. */
  stopped?: boolean;
  process?: Array<{ phase: string; message: string; toolName?: string; toolCallId?: string; elapsed?: number }>;
  artifacts?: ChatArtifact[];
  references?: ChatReference[];
  attachments?: ChatAttachment[];
  personalization?: PersonalizationRef[];
}

export interface PersonalizationRef {
  id: string;
  title: string;
  scope: "global" | "library";
  kind: KnowledgeKind | "mastery";
  content: string;
  updated_at: string;
}

export interface ChatReference {
  type: "document" | "session";
  id: string;
  title: string;
  collection?: "material" | "wiki";
}

export interface ChatSessionSummary {
  chat_session_id: string;
  name: string;
  name_source: "ai" | "fallback" | "manual";
  created_at: string;
  last_active: string;
  message_count: number;
  library_id?: string | null;
  provider_name?: string | null;
}

export interface LibrarySummary {
  library_id: string;
  name: string;
  created_at: string;
  last_opened_at: string;
  active: boolean;
  available: boolean;
}

export interface LibraryMigrationPreview {
  folder_name: string;
  already_initialized: boolean;
  material_count: number;
  size_bytes: number;
  wiki_pages: number;
  legacy_source_count: number;
}

export interface ChatSessionDetail extends ChatSessionSummary {
  messages: ChatMessage[];
}

export interface DocumentSummary {
  document_id: string;
  source: string;
  kind: string;
  title: string;
  course?: string | null;
  summary?: string;
  vector_status?: string;
  vector_error?: string | null;
  extraction_status?: "complete" | "partial" | "empty" | "error";
  extraction_parser?: string | null;
  extraction_total_units?: number;
  extraction_extracted_units?: number;
  extraction_empty_units?: number;
  updated_at?: string;
  content_hash?: string;
  managed?: boolean;
  origin?: "managed" | "workspace" | "legacy_index" | string;
  /** 后端判定有没有原件，用于决定页内原文视图（不泄露路径）。 */
  has_original?: boolean;
  /** 是否支持按需云端 OCR（原件存在且为 PDF/Office 资料）。 */
  ocr_supported?: boolean;
  /** 资料库内的真实相对路径（显示层与文件夹树用；不含盘符）。 */
  relative_path?: string;
  chunk_count?: number;
  collection: "material" | "wiki";
  wiki_type?: "source" | "entity" | "concept" | "analysis" | "question" | "note" | null;
  canonical_id?: string | null;
  content_role: "content" | "metadata";
  wiki_coverage?: WikiDocumentCoverage;
}

export interface DocumentProposal {
  proposal_id: string;
  kind: "edit" | "create";
  status: "proposed" | "applied" | "undone";
  document_id: string | null;
  title: string;
  instruction: string;
  reason: string;
  new_content: string;
  original_content: string;
  diff: Array<{ type: "add" | "remove" | "context"; line: string }>;
  impact: Array<{ title: string; page_type: string; target: string; source_count: number; action: string }>;
  impact_count: number;
  checkpoint_id: string | null;
  created_at: string;
}

export interface DocumentExtractionReport {
  status: "complete" | "partial" | "empty" | "error";
  parser?: string | null;
  total_units: number;
  extracted_units: number;
  empty_units: number;
  extracted_characters: number;
  image_count: number;
  warnings: string[];
}

export interface DocumentSection {
  chunk_id: string;
  heading?: string;
  page_start?: number | null;
  slide_start?: number | null;
  text: string;
}

export interface OcrCapabilityStatus {
  available: boolean;
  provider: string;
  endpoint_host: string;
  reason_code: string;
  reason: string;
  action: string;
  supported_extensions: string[];
  max_file_bytes: number;
  max_pages: number;
}

export interface DocumentOcrResult {
  document: DocumentSummary;
  sections: DocumentSection[];
  extraction: DocumentExtractionReport;
  ocr: {
    id: string;
    provider: string;
    purpose: string;
    page_count: number;
    chunk_count: number;
    usage: {
      input_tokens?: number;
      output_tokens?: number;
    };
    warnings: string[];
  };
}

export interface Question {
  id: number;
  type: "single_choice" | "true_false" | "short_answer" | string;
  type_label: string;
  question: string;
  options?: string[] | null;
  concepts?: string[];
  difficulty?: string;
  attribution?: Attribution;
}

export interface PracticeSession {
  practice_session_id: number;
  status: string;
  origin: "practice" | "review" | "chat";
  personalization?: PersonalizationRef[];
  questions: Question[];
  attempts: Array<{
    question_id: number;
    user_answer: string;
    is_correct: boolean;
    /** "correct" | "partial" | "incorrect" — three-state grading (E15). */
    verdict?: string;
    feedback: string;
  }>;
  progress: {
    answered: number;
    total: number;
    correct: number;
    /** W1 E15：三态分开数 —— partial 既不算答对，也不进错题本（老数据可能没有）。 */
    partial?: number;
    wrong?: number;
    current_index: number;
    completed: boolean;
  };
}

export interface ActivePracticeSummary {
  practice_session_id: number;
  updated_at: string;
  question_count: number;
}

export type DataLoadStatus = "loading" | "ready" | "error";

export type QuestionBankState = "unanswered" | "correct" | "partial" | "incorrect";

export interface QuestionBankItem {
  id: number;
  type: string;
  type_label: string;
  question: string;
  options: string[];
  concepts: string[];
  difficulty?: string;
  source?: string;
  created_at?: string;
  /** Derived from the latest attempt; never stored (E18). */
  state: QuestionBankState;
  bookmarked: boolean;
  bookmarked_at?: string;
  attribution?: Attribution;
  last_attempt?: {
    attempt_id: number;
    user_answer: string;
    verdict: string;
    is_correct: boolean;
    feedback: string;
    answered_at: string;
  } | null;
  /** Only present once the question has been answered, so the bank is not an answer sheet. */
  answer?: string;
  explanation?: string;
}

export interface QuestionBankOverview {
  total: number;
  unanswered: number;
  correct: number;
  partial: number;
  incorrect: number;
  bookmarked: number;
  by_type: Record<string, number>;
  by_difficulty: Record<string, number>;
  by_concept: Array<{ concept: string; count: number }>;
  /** Every material the bank holds, so the 资料 filter can be a real list. */
  by_source: Array<{ source: string; count: number }>;
}

export interface QuestionBank {
  items: QuestionBankItem[];
  total: number;
  overview: QuestionBankOverview;
  state: string;
  limit: number;
  offset: number;
  /** Set when the list is showing one named practice set (E18 / D2). */
  set_id?: number | null;
  set_name?: string;
}

export interface QuestionSetSummary {
  id: number;
  name: string;
  created_at: string;
  updated_at: string;
  question_count: number;
}

export interface ReviewQueue {
  due_concepts: Array<Record<string, unknown>>;
  wrong_answers: Array<Record<string, unknown>>;
  /** The bank's true wrong-answer count; wrong_answers is only a window of it. */
  wrong_total?: number;
  weaknesses: Array<Record<string, unknown>>;
  next_review?: { concept: string; status: string; next_review: string } | null;
  personalization?: PersonalizationRef[];
  /** W1 E6：引擎给的"今天下一件该做的事"（挂起问题 > 到期复习 > 第一个未掌握点）。 */
  next_objective?: {
    kind: "pending_question" | "due_review" | "unseen_concept" | string;
    concept?: string;
    prompt?: string;
    interaction_id?: string;
  } | null;
}

export type ModelKind = "chat" | "embedding" | "rerank";

export interface ProviderModel {
  id: string;
  name: string;
  kind?: ModelKind;
  supports_vision?: boolean;
}

export interface ProviderSummary {
  name: string;
  configured: boolean;
  type?: string;
  model?: string;
  models?: ProviderModel[];
  is_default?: boolean;
  api_key_env?: string;
  preset?: string;
  base_url?: string;
  supports_embedding?: boolean;
  supports_vision?: boolean;
  embedding_note?: string;
}

export interface ProviderPreset {
  name: string;
  type: string;
  provider_name: string;
  base_url: string;
  api_key_env: string;
  /** 借自 openhanako：api-key（必须）/ optional（可空）/ none（本地免 key）。 */
  auth_type?: "api-key" | "optional" | "none";
  keyless?: boolean;
  supports_embedding?: boolean;
  embedding_note?: string;
  note?: string;
  model_default?: string;
  models?: ProviderModel[];
}

export interface SettingsSummary {
  workspace_name: string;
  default_provider: string;
  providers: ProviderSummary[];
  search_providers: Array<{ name: "auto" | "tavily" | "exa"; configured: boolean }>;
  mcp_enabled: boolean;
  skills: Array<{
    name: string;
    title?: string;
    category?: "learning" | "persona" | string;
    description: string;
    enabled: boolean;
    default_enabled?: boolean;
    source: string;
    capabilities: string[];
  }>;
  preferences: UserPreferences;
}

export interface UserPreferences {
  schema_version: 4;
  revision: number;
  assistant: {
    display_name: string;
    teaching_style: "guided" | "explanatory" | "practice";
    answer_depth: "concise" | "standard" | "deep";
    feedback_strength: "gentle" | "direct";
  };
  user: {
    display_name: string;
    profile: string;
    long_term_goal: string;
  };
  appearance: {
    reading_font: "jin-kai" | "noto-serif";
    body_font_size: 15 | 16 | 17 | 18;
    content_width: 640 | 720 | 800;
    paper_texture: boolean;
    session_density: "comfortable" | "compact";
    motion: "system" | "reduced";
    theme: "light" | "dark" | "system";
    contrast: "normal" | "high";
  };
  ai: {
    default_provider: string;
    task_providers: { wiki_discovery: string; wiki_drafting: string };
  };
  wiki: {
    default_mode: WikiGenerationMode;
    guide_completed: boolean;
    budget: WikiRunBudget;
  };
  memory: { enabled: boolean };
  search: { provider: "auto" | "tavily" | "exa"; permission: "ask" | "auto"; jina_fallback: boolean };
  skills: { enabled_names: string[] };
}

export type KnowledgeKind = "preference" | "goal" | "profile_fact" | "learning_strategy" | "course_insight" | "study_pattern";

export interface PersonalKnowledgeItem {
  id: string;
  scope: "global" | "library";
  kind: KnowledgeKind;
  title: string;
  content: string;
  pinned: boolean;
  confidence: number;
  evidence: Array<Record<string, unknown>>;
  references: Array<{ document_id: string; chunk_id?: string; title: string; page?: number }>;
  created_at: string;
  updated_at: string;
  revision: number;
}

export interface KnowledgeCandidate {
  id: string;
  scope: "global" | "library";
  kind: KnowledgeKind;
  operation: "create" | "update";
  title: string;
  content: string;
  target_item_id?: string | null;
  confidence: number;
  reason: string;
  evidence: Array<Record<string, unknown>>;
  status: "pending" | "confirmed" | "rejected" | "superseded";
  created_at: string;
  updated_at: string;
}

export interface LearningEvent {
  id: string;
  type: "quiz_answered" | "practice_completed" | "review_started" | "review_completed" | "document_opened" | "reading_progress" | "chat_completed";
  source_type: "quiz" | "review" | "document" | "chat";
  source_id: string;
  concept?: string | null;
  payload: Record<string, unknown>;
  occurred_at: string;
}

export interface MemoryOverview {
  knowledge_count: number;
  global_count: number;
  library_count: number;
  pending_candidate_count: number;
  event_count: number;
  jobs: { pending: number; failed: number };
}

export interface LegacyMemoryPreview {
  entries: Array<{
    name: string;
    type: string;
    description: string;
    content_preview: string;
    suggested_scope: "global" | "library";
    suggested_kind: KnowledgeKind;
  }>;
  daily_files: string[];
}

export interface RuntimeStatus {
  backend: "connected" | "disconnected";
  version: string;
  active_library: LibrarySummary | null;
  knowledge: { state: "ready" | "empty" | "not_selected"; documents: number };
  retrieval?: {
    effective_mode: "hybrid" | "fts_only" | "unavailable";
    embedding_available: boolean;
    active_provider: string;
    active_model: string;
    vector_indexed: number;
    documents: number;
  };
  memory: { enabled: boolean };
  skills: { enabled: number; available: number };
  providers: { configured: number; available: number; default: string };
  search: { default: string; permission: "ask" | "auto"; tavily_configured: boolean; exa_configured: boolean; jina_fallback: boolean };
}

export type RagEmbeddingMode = "auto" | "provider" | "custom" | "ollama" | "disabled";

export interface RagEmbeddingConfig {
  mode: RagEmbeddingMode;
  provider_name: string;
  preset: string;
  base_url: string;
  model: string;
  dim: number | null;
  ollama_url: string;
  ollama_model: string;
  has_api_key: boolean;
  api_key_source: "saved" | "provider" | "env" | "none";
  has_saved_custom_key?: boolean;
  saved_custom_preset?: string;
  saved_custom_base_url?: string;
}

export interface RagSemanticStatus {
  code: string;
  title: string;
  detail: string;
  action: string;
}

export interface RagVectorStats {
  documents: number;
  chunks: number;
  directory_entries?: number;
  vector_indexed: number;
  vector_pending: number;
  vector_error: number;
}

export interface RagStatusSummary {
  knowledge_ready: boolean;
  effective_mode: "hybrid" | "fts_only" | "unavailable";
  configured_mode: RagEmbeddingMode;
  embedding_available: boolean;
  provider_ready: boolean;
  active_provider: string;
  display_provider: string;
  active_model: string;
  active_dim: number | null;
  stored_signature: { provider?: string; model?: string; dim?: number | null } | null;
  signature_mismatch: string;
  semantic_status: RagSemanticStatus;
  vector_stats: RagVectorStats;
  error_samples: Array<{ title: string; source: string; error: string }>;
  sample_queries?: string[];
  needs_backfill: boolean;
  needs_rebuild: boolean;
}

export interface RagEmbeddingPreset {
  id: string;
  label: string;
  badge: string;
  description: string;
  base_url: string;
  default_model: string;
  dim: number | null;
  api_key_env: string;
  suggested_models: string[];
}

export interface RagReusableProvider {
  name: string;
  preset: string;
  configured: boolean;
  keyless: boolean;
  base_url: string;
  supports_embedding?: boolean | null;
  embedding_note: string;
  embedding_models: ProviderModel[];
}

export interface RagSettingsResponse {
  ok?: boolean;
  config: RagEmbeddingConfig;
  status: RagStatusSummary;
  presets: RagEmbeddingPreset[];
  reusable_providers: RagReusableProvider[];
}

export interface RagEmbeddingTestResponse {
  ok: boolean;
  provider: string;
  model: string;
  dim: number;
  latency_ms: number;
  normalized_base_url?: string;
  url_normalized?: boolean;
}

export interface RagOllamaModel {
  name: string;
  kind: ModelKind;
  is_embedding: boolean;
  size_label: string;
}

export interface RagOllamaDiscoveryResponse {
  ok: boolean;
  reachable: boolean;
  url: string;
  models: RagOllamaModel[];
  embedding_models: string[];
  error: string;
}

export interface RagBackfillJob {
  job_id: string;
  status: "idle" | "running" | "completed" | "cancelled" | "failed";
  rebuild: boolean;
  done: number;
  total: number;
  backfilled: number;
  current_title: string;
  dim: number | null;
  model: string;
  error: string;
  cancelled: boolean;
  cancel_requested?: boolean;
  vector_stats?: RagVectorStats | null;
  error_samples?: Array<{ title: string; source: string; error: string }>;
}

export interface RagBackfillJobResponse {
  ok: boolean;
  job: RagBackfillJob;
  rag: RagSettingsResponse;
}

export interface RagBackfillResponse {
  ok: boolean;
  result: {
    ok: boolean;
    rebuilt: boolean;
    backfilled: number;
    dim: number;
    model: string;
    vector_stats: RagVectorStats;
    error_samples: Array<{ title: string; source: string; error: string }>;
  };
  rag: RagSettingsResponse;
}

export interface RagSearchTestHit {
  chunk_id: string;
  document_id: string;
  title: string;
  source: string;
  heading_text: string;
  collection: string;
  score: number;
  retrievers: string[];
  snippet: string;
}

export interface RagSearchTestResponse {
  ok: boolean;
  query: string;
  latency_ms: number;
  retrieval_mode: string;
  resolved_mode: string;
  semantic_available: boolean;
  semantic_reason: RagSemanticStatus | null;
  results: RagSearchTestHit[];
}

export interface WikiHealth {
  healthy: boolean;
  total_pages: number;
  orphan_count: number;
  broken_link_count: number;
  missing_count: number;
  stale_count: number;
  duplicate_candidate_count?: number;
  semantic_candidate_count?: number;
  vaults: Array<{
    vault: string;
    total_pages: number;
    orphans: string[];
    broken_links: Array<{ source: string; target: string }>;
    missing: string[];
    stale: string[];
    index_mismatches?: string[];
    contradiction_candidates?: string[];
    duplicate_candidates?: Array<{ canonical_title: string; pages: string[] }>;
    semantic_candidates?: Array<{ type: string; pages: string[]; reason: string }>;
    errors: string[];
    healthy: boolean;
  }>;
}

export type WikiChangeKind = "add" | "update" | "merge" | "conflict" | "skip" | "split";

export type WikiScopeMode = "uncovered" | "smart_library" | "selected_only" | "course";
export type WikiGenerationMode = "catalog" | "standard" | "deep";
export type WikiCoverageStatus = "uncovered" | "partial" | "covered" | "stale";

export interface WikiRunBudget {
  max_requests: number;
  max_input_tokens: number;
  max_output_tokens: number;
}

export interface WikiRunEstimate {
  generation_mode: WikiGenerationMode;
  document_count: number;
  batch_count: number;
  estimated_pages: [number, number];
  request_range: [number, number];
  input_token_range: [number, number];
  output_token_range: [number, number];
  duration_range_seconds: [number, number];
  rough: boolean;
  confidence: "low" | "medium" | "high";
  historical_sample_size: number;
  local_cache_reuse_included: boolean;
  assumptions: string[];
  provider: string;
  model: string;
}

export interface WikiDocumentCoverage {
  document_id: string;
  status: WikiCoverageStatus;
  source_page_id?: string | null;
  linked_page_count: number;
  source_fingerprint: string;
  covered_at?: string | null;
}

export interface WikiPlanChange {
  change_id: string;
  kind: WikiChangeKind;
  title: string;
  page_type: "wiki_source" | "wiki_entity" | "wiki_concept" | "wiki_analysis" | "wiki_question" | "wiki_note";
  summary: string;
  related: string[];
  source_count: number;
  target: string;
  content: string;
}

export interface WikiPlan {
  plan_id: string;
  run_id?: string;
  status: "planning" | "planned" | "applied" | "replaced" | "cancelled" | "failed" | "paused_budget";
  action: "generate" | "update";
  instruction: string;
  created_at: string;
  applied_at?: string;
  checkpoint_id?: string;
  topic?: string;
  scope: {
    mode?: WikiScopeMode;
    seed_document_ids?: string[];
    document_ids: string[];
    discovered_document_ids?: string[];
    documents: string[];
  };
  summary: Record<WikiChangeKind, number>;
  changes: WikiPlanChange[];
  batches?: Array<{ batch_id: string; index: number; document_ids: string[]; documents: string[]; status: string }>;
  coverage_before?: WikiDocumentCoverage[];
  phase?: "queued" | "discovering" | "drafting" | "planned" | "cancelling" | "cancelled" | "failed" | "interrupted" | "paused_budget";
  completed_batches?: number;
  total_batches?: number;
  completed_pages?: number;
  total_pages?: number;
  error?: string;
  written?: string[];
  task_id?: string;
  last_error?: string;
  staging?: Array<{ change_id: string; path: string; errors: string[] }>;
  replacement_plan_id?: string;
  recovery?: { strategy: "keep_existing"; resolved_at: string; skipped_titles: string[] };
  generation_mode?: WikiGenerationMode;
  budget?: WikiRunBudget;
  usage?: {
    requests: number;
    input_tokens: number;
    output_tokens: number;
    cache_hits: number;
    duration_ms?: number;
    provider_cache_read_tokens?: number;
    provider_cache_miss_tokens?: number;
  };
  remaining_pages?: number;
  remaining_document_ids?: string[];
}

export interface WikiRepairPlan {
  plan_id: string;
  status: "planned" | "drafting" | "applied" | "partial" | "cancelled";
  health_snapshot: WikiHealth;
  items: Array<{
    item_id: string;
    issue_type: string;
    page_id?: string | null;
    title: string;
    execution: "local" | "ai" | "manual";
    resolution: "reindex" | "relink" | "merge" | "archive" | "regenerate" | "review";
    status: "pending" | "ready" | "applied" | "skipped" | "failed";
  }>;
  checkpoint_id?: string;
  applied_count?: number;
  pending_count?: number;
  ai_review?: Array<{ pages?: string[]; issue_type?: string; reason?: string; suggestion?: string }>;
}

export interface WikiEditablePage {
  document_id: string;
  title: string;
  body: string;
  tags: string[];
  related: string[];
  page_type: WikiPlanChange["page_type"];
  generated_by: "bobodan" | "user" | string;
  managed_by: "ai" | "user" | "mixed";
  content_revision: number;
  source_refs: Array<Record<string, unknown>>;
}

export interface DocumentImpact {
  document_id: string;
  title: string;
  affected_count: number;
  affected_pages: Array<{
    title: string;
    page_type: string;
    target: string;
    source_count: number;
    action: "archive_candidate" | "mark_needs_update";
  }>;
}

export interface WikiTask {
  task_id: string;
  operation: "plan" | "apply" | string;
  status: "running" | "completed" | "failed" | "cancelled";
  attempts: number;
  retryable: boolean;
  error?: string;
  plan_id?: string;
  created_at: string;
  updated_at: string;
}

export interface WikiFocusArtifact {
  artifact_id: string;
  type: "wiki_focus";
  library_id?: string | null;
  operation: "generate" | "update" | "repair" | "migrate";
  status: "awaiting_confirmation" | "confirmed" | "cancelled";
  summary: string;
  instruction: string;
  scope: {
    orchestrated?: boolean;
    mode?: WikiScopeMode;
    seed_document_ids?: string[];
    document_ids: string[];
    wiki_document_ids?: string[];
    course?: string | null;
    topic?: string;
    documents: string[];
    coverage?: WikiDocumentCoverage[];
  };
}

export interface WikiPlanArtifact {
  artifact_id: string;
  type: "wiki_plan";
  library_id?: string | null;
  operation: string;
  status: "planning" | "planned" | "applied" | "replaced" | "cancelled" | "failed" | "paused_budget";
  plan_id: string;
  plan: WikiPlan;
}

export interface WikiResultArtifact {
  artifact_id: string;
  type: "wiki_result";
  library_id?: string | null;
  operation: "apply" | "restore";
  status: "applied" | "restored";
  plan_id?: string;
  checkpoint_id?: string;
  written?: string[];
  kept_existing?: string[];
  restored_at?: string;
}

export type WikiArtifact = WikiFocusArtifact | WikiPlanArtifact | WikiResultArtifact;

export interface SettingsChangeArtifact {
  artifact_id: string;
  type: "settings_change";
  proposal_id: string;
  status: "pending" | "applied" | "rejected";
  changes: Array<{ key: string; label: string; before: unknown; after: unknown }>;
}

export interface WebConsentArtifact {
  artifact_id: string;
  type: "web_consent";
  status: "pending" | "approved" | "rejected";
  query: string;
  reason: string;
}

export interface WebSourceCandidate {
  candidate_id: string;
  title: string;
  url: string;
  domain: string;
  snippet: string;
  published_at?: string | null;
  rank: number;
  provider: string;
  quality_hint: "official" | "reference" | "community" | "unknown";
}

export interface WebCandidatesArtifact {
  artifact_id: string;
  type: "web_candidates";
  search_id: string;
  status: "ready" | "fetching" | "partial" | "failed" | "used";
  query: string;
  provider: string;
  candidates: WebSourceCandidate[];
  selected_candidate_ids?: string[];
  error_kind?: string;
}

export interface WebEvidenceArtifact {
  artifact_id: string;
  type: "web_evidence";
  research_id: string;
  status: "ready" | "partial" | "failed";
  sources: SourceRef[];
  failed_source_ids: string[];
}

export interface PracticeReadyArtifact {
  artifact_id: string;
  type: "practice_ready";
  status: "ready" | "started";
  topic: string;
  question_ids: number[];
  count: number;
  attribution: Attribution;
  practice_session_id?: number;
  chat_session_id?: string;
  personalization?: PersonalizationRef[];
}

export interface MemoryConfirmationArtifact {
  artifact_id: string;
  type: "memory_confirmation";
  status: "pending" | "confirmed" | "rejected";
  scope: "global" | "library";
  kind: KnowledgeKind;
  title: string;
  content: string;
  target_item_id?: string | null;
  before?: PersonalKnowledgeItem | null;
  requires_warning: boolean;
  knowledge_item_id?: string;
}

export interface LegacyGraphPreview {
  detected: boolean;
  path: string;
  concepts: Array<{ id: string; name: string }>;
  memories: Array<{
    id: string;
    name: string;
    content: string;
    quality: "complete" | "name_only";
    covered_by_legacy_memory: boolean;
    possible_duplicate?: string | null;
    recommended: boolean;
  }>;
  excluded: Record<string, number>;
  relationships: number;
}

export interface KnowledgeContextRelationship extends RelationshipEdge {
  evidence_status: "valid" | "stale" | "missing";
  valid_evidence_count: number;
  stale_evidence_count: number;
  evidence: EvidenceItem[];
}

export interface KnowledgeContext {
  operation: "search" | "neighbors" | "path";
  root?: ConceptNode;
  found?: boolean;
  concepts: ConceptNode[];
  relationships?: KnowledgeContextRelationship[];
}

export interface KnowledgeContextArtifact {
  artifact_id: string;
  type: "knowledge_context";
  context: KnowledgeContext;
}

export interface RunSummaryOperation {
  tool_name: string;
  status: "completed" | "failed";
  query?: string;
  operation?: string;
  elapsed?: number;
  hit_count?: number;
  document_count?: number;
  concept_count?: number;
  relationship_count?: number;
  retrieval_mode?: string;
  semantic_available?: boolean;
  /** W2 降级可见性：为什么现在是纯文本检索 + 下一步（后端语义见 rag/retrieval_status.py）。 */
  semantic_reason?: RetrievalSemanticReason;
  fallback_from?: string;
  /** P1-22: documents exact-source lookup could not read (PDF/Word/PPT). */
  grep_unreadable?: number;
  grep_unreadable_sources?: string[];
}

/** 检索降级的原因（后端 rag/retrieval_status.py::SemanticStatus 的镜像）。 */
export interface RetrievalSemanticReason {
  code?: string;
  title?: string;
  detail?: string;
  action?: string;
}

export interface RunSummaryArtifact {
  artifact_id: string;
  type: "run_summary";
  status: "completed" | "failed";
  total_elapsed: number;
  operations: RunSummaryOperation[];
}

export interface AskUserQuestion {
  id: string;
  prompt: string;
  options?: string[];
  multi_select?: boolean;
}

/** E4: a question the agent asked; its lifecycle is persisted server-side. */
export interface AskUserArtifact {
  type: "ask_user";
  artifact_id: string;
  status: "registered" | "awaiting_input" | "answered" | "graded";
  /** "answered" | "skipped_by_user" | "skipped_by_next_message" | "expired". */
  closure?: string;
  questions: AskUserQuestion[];
  answers?: Array<{ id: string; answer: string }>;
  outcome?: {
    graded?: boolean;
    correct?: number;
    total?: number;
    results?: Array<{ id: string; correct: boolean }>;
  };
}

export type WebArtifact = WebConsentArtifact | WebCandidatesArtifact | WebEvidenceArtifact;
export type ChatArtifact = WikiArtifact | SettingsChangeArtifact | WebArtifact | PracticeReadyArtifact | MemoryConfirmationArtifact | KnowledgeContextArtifact | RunSummaryArtifact | AskUserArtifact;

// ------------------------------------------------------------------
// Knowledge Map — P5E.6
// ------------------------------------------------------------------

export type ConceptLevel = "cluster" | "core" | "detail";
export type RelEvidenceLevel = "source" | "cross" | "user" | "ai";
export type CandidateStatus = "pending" | "confirmed" | "rejected" | "label";
export type CandidateConfidence = "high" | "medium" | "low";

export interface ConceptNode {
  concept_id: string;
  name: string;
  level: ConceptLevel;
  definition: string;
  aliases: string[];
  topic_ids: string[];
  note: string;
  created_at: number;
  updated_at: number;
  // position (set by frontend after merging saved positions)
  x: number;
  y: number;
}

export interface RelationshipEdge {
  rel_id: string;
  from_id: string;
  to_id: string;
  rel_type: string;
  evidence_level: RelEvidenceLevel;
  note: string;
  created_at: number;
  updated_at: number;
  from_name?: string;
  to_name?: string;
}

export interface EvidenceItem {
  evidence_id: string;
  rel_id: string;
  document_id: string;
  document_title: string;
  excerpt: string;
  location_type: string;
  location_value: string;
  location_stale: boolean;
}

export interface ConceptCandidate {
  candidate_id: string;
  name: string;
  level: ConceptLevel;
  definition: string;
  confidence: CandidateConfidence;
  source_doc_id: string;
  source_doc_title: string;
  excerpt: string;
  suggested_rels: Array<{ rel_type: string; to_name: string; excerpt?: string; enabled?: boolean; direction?: "outgoing" | "incoming" }>;
  status: CandidateStatus;
  suppressed_until: number | null;
  created_at: number;
  updated_at: number;
}

export interface GraphExtractionRun {
  run_id: string;
  document_id: string;
  chunk_id?: string | null;
  document_title: string;
  status: "queued" | "running" | "completed" | "completed_with_warnings" | "failed" | "interrupted";
  stage?: "scanning_sections" | "merging_concepts" | "analyzing_local_relationships" | "analyzing_cross_section_relationships" | "quality_check" | "supplementing" | "ready_for_review" | string;
  stored_count: number;
  warnings?: string[];
  failed_sections?: Array<{ index: number; title: string; chunk_id?: string | null; error: string }>;
  error: string;
  created_at: number;
  updated_at: number;
  /** Server-side start time (epoch seconds) of the first running transition. */
  started_at?: number | null;
  content_version?: string;
}

export type DocumentExtractionState = "extracting" | "review" | "completed" | "failed";

export interface DocumentExtractionStatus {
  status: DocumentExtractionState;
  pending_count: number;
  run: GraphExtractionRun;
}

export interface GraphState {
  concepts: ConceptNode[];
  relationships: RelationshipEdge[];
  candidates: ConceptCandidate[];
  pending_count: number;
  total_concepts: number;
}

export interface GraphSubgraph {
  root: ConceptNode;
  concepts: ConceptNode[];
  relationships: RelationshipEdge[];
  evidence: EvidenceItem[];
}

export interface ConceptDetail {
  concept: ConceptNode;
  relationships: RelationshipEdge[];
  evidence: Record<string, EvidenceItem[]>;
}

export type KnowledgeMapView = "map" | "directory" | "sources";

export interface BackupExclusion {
  name: string;
  reason: string;
}

export interface BackupCounts {
  files?: number;
  materials?: number;
  questions?: number;
  notes_and_knowledge?: number;
  concepts?: number;
  sessions?: number;
}

export interface BackupLibraryMeta {
  library_id: string;
  name: string;
  is_portable: boolean;
}

export interface BackupPlan {
  library: BackupLibraryMeta;
  library_databases: string[];
  includes_global: boolean;
  global_items: string[];
  excluded_items: BackupExclusion[];
  counts: BackupCounts;
}

export interface BackupSummary {
  backup_id: string;
  filename: string;
  size_bytes: number;
  created_at: string;
  library: BackupLibraryMeta | null;
  includes_global: boolean;
  global_items?: string[];
  excluded_items?: BackupExclusion[];
  counts: BackupCounts;
  valid_manifest?: boolean;
}

export interface BackupVerification {
  valid: boolean;
  created_at: string;
  library: BackupLibraryMeta;
  storage_dir: string;
  includes_global: boolean;
  global_items: string[];
  excluded_items: BackupExclusion[];
  counts: BackupCounts;
  sqlite_databases: string[];
  verified_files: number;
}

export interface BackupRestoreResult {
  library: LibrarySummary;
  restored_global: string[];
  excluded_items: BackupExclusion[];
  counts: BackupCounts;
  verified_files: number;
}

export interface ConceptMasterySummary {
  concept: string;
  status: "unseen" | "learning" | "mastered" | "needs_review" | string;
  status_source: string;
  mastery: number;
  mastery_source: string;
  evidence: number;
  next_review?: string | null;
}

export interface WeakPrerequisite {
  concept_id: string;
  concept: string;
  depth: number;
  via?: string | null;
  status: string;
  mastery: number;
  evidence: number;
}

export interface BatchExtractionItem {
  document_id: string;
  document_title?: string;
  status: "queued" | "already_running" | "already_extracted" | "empty" | "not_found" | string;
  run_id?: string;
}

export interface BatchExtractionResponse {
  runs: GraphExtractionRun[];
  items: BatchExtractionItem[];
  started_count: number;
  skipped_count: number;
}
