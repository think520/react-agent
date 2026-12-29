import { FormEvent, useCallback, useEffect, useMemo, useRef, useState } from "react";
import { ArrowRight, BookOpen, Brain, CheckCircle2, CircleHelp, Globe2, LogOut, Play, RotateCcw, Send, X } from "lucide-react";
import { useNavigate, useOutletContext, useParams } from "react-router-dom";

import type { AppOutletContext } from "../components/AppShell";
import { DropdownSelect } from "../components/DropdownSelect";
import { AttributionBadges, BrandIllustration, ErrorNotice, LoadingState, formatRelativeDate } from "../components/common";
import { api, streamChat } from "../lib/api";
import { useQuestionPipeline } from "../hooks/useQuestionPipeline";
import { derivePracticeScopeGroups, resolveEffectivePracticeScope } from "../lib/practiceScope";
import {
  difficultyLabel as sharedDifficultyLabel,
  questionTypeLabel as sharedQuestionTypeLabel,
} from "../lib/practiceCards";
import { practiceSummaryLine } from "../lib/practiceSummary";
import { prefersReducedMotion } from "../lib/motion";
import { StreamBuffer } from "../lib/streamBuffer";
import { toErrorMessage } from "../lib/errors";
import { distinctExplanation } from "../lib/practiceFeedback";
import ReactMarkdown from "react-markdown";
import { MathText } from "../components/MathText";
import { SAFE_MARKDOWN_COMPONENTS } from "../lib/markdownLinks";
import { MARKDOWN_REHYPE_PLUGINS, MARKDOWN_REMARK_PLUGINS, normalizeMathDelimiters } from "../lib/markdownMath";
import { useHandoffStore } from "../stores/handoffStore";
import { useUiStore } from "../stores/uiStore";
import { useConfirm } from "../ui/Modal";
import type { PracticeSession } from "../types";

interface AnswerResult {
  is_correct: boolean;
  /** "correct" | "partial" | "incorrect" — three-state grading for short answers. */
  verdict?: string;
  feedback: string;
  correct_answer: string;
  explanation: string;
  attribution?: PracticeSession["questions"][number]["attribution"];
  session_completed: boolean;
  mastery_changes?: Array<{ concept?: string; status?: string; status_source?: string; mastery?: number; evidence?: number }>;
  progress: PracticeSession["progress"];
}

function masteryStatusText(status?: string) {
  if (status === "mastered") return "已掌握";
  if (status === "learning") return "学习中";
  if (status === "needs_review") return "需要复习";
  return status || "";
}

function verdictLabel(result: AnswerResult) {
  if (result.verdict === "partial") return "基本正确";
  return result.is_correct ? "答对了" : "需要再复习一下";
}

interface WebPracticeConsent {
  query: string;
  reason: string;
  suggestedQuery?: string;
}

// W1 E5：标签逻辑收敛到 lib/practiceCards（有单测），页面只保留自己的兜底口径。
function questionTypeLabel(type: string, fallback: string) {
  return sharedQuestionTypeLabel(type) || fallback;
}

// 页面历史文案带"难度"二字（简单难度 / 中等难度 / 较难难度），保持原样；
// 不认识的取值仍然**如实显示原值**，不硬拼成"xxx难度"。
const KNOWN_DIFFICULTIES = new Set(["easy", "medium", "hard"]);

function difficultyLabel(value?: string) {
  if (!value) return "自适应难度";
  if (!KNOWN_DIFFICULTIES.has(value)) return value;
  return `${sharedDifficultyLabel(value)}难度`;
}

const TUTOR_SESSION_PREFIX = "bobodan:practice-tutor:";

/** 辅导会话按"练习题 + 题目"记在 sessionStorage 里（R11/F10）。

2026-09-28 审查：关联原来只存在组件 ref 里，重新挂载/刷新就没了，同一个问题会另开一个
会话，上一轮追问的上下文接不上。题目 id 跟着练习走，练习结束（关标签页）就该清掉，
所以用 sessionStorage 而不是 localStorage。
*/
function tutorStorageKey(libraryId: string | undefined, practiceSessionId: number): string {
  return `${TUTOR_SESSION_PREFIX}${libraryId || "default"}:${practiceSessionId}`;
}

function readTutorSessions(
  libraryId: string | undefined,
  practiceSessionId: number | null,
): Record<number, string> {
  if (!practiceSessionId) return {};
  try {
    const raw = window.sessionStorage.getItem(tutorStorageKey(libraryId, practiceSessionId));
    if (!raw) return {};
    const parsed = JSON.parse(raw) as Record<string, string>;
    return Object.fromEntries(
      Object.entries(parsed).map(([key, value]) => [Number(key), String(value)]),
    );
  } catch {
    return {};
  }
}

function writeTutorSessions(
  libraryId: string | undefined,
  practiceSessionId: number | null,
  sessions: Record<number, string>,
): void {
  if (!practiceSessionId) return;
  try {
    if (Object.keys(sessions).length) {
      window.sessionStorage.setItem(tutorStorageKey(libraryId, practiceSessionId), JSON.stringify(sessions));
    } else {
      window.sessionStorage.removeItem(tutorStorageKey(libraryId, practiceSessionId));
    }
  } catch {
    // 隐私模式等写不了 sessionStorage：记不住关联不影响提问本身。
  }
}

function practiceDraftKey(libraryId: string | undefined, practiceSessionId: number, questionId: number): string {
  return `bobodan:practice-draft:${libraryId || "default"}:${practiceSessionId}:${questionId}`;
}

function readPracticeDraft(libraryId: string | undefined, practiceSessionId: number | null, questionId: number | undefined): string {
  if (!practiceSessionId || !questionId) return "";
  try {
    return window.sessionStorage.getItem(practiceDraftKey(libraryId, practiceSessionId, questionId)) || "";
  } catch {
    return "";
  }
}

function writePracticeDraft(libraryId: string | undefined, practiceSessionId: number | null, questionId: number | undefined, answer: string): void {
  if (!practiceSessionId || !questionId) return;
  try {
    const key = practiceDraftKey(libraryId, practiceSessionId, questionId);
    if (answer) window.sessionStorage.setItem(key, answer);
    else window.sessionStorage.removeItem(key);
  } catch {
    // A session-storage failure must not block answering the question.
  }
}

export function PracticePage() {
  const { practiceSessionId } = useParams();
  const navigate = useNavigate();
  const { activeLibrary, documents = [], refreshSessions, selectedDocumentIds, selectedDocuments } = useOutletContext<AppOutletContext>();
  const [scopeKey, setScopeKey] = useState("");
  const id = practiceSessionId ? Number(practiceSessionId) : null;
  const [session, setSession] = useState<PracticeSession | null>(null);
  const [active, setActive] = useState<Array<{ practice_session_id: number; updated_at: string; question_count: number }>>([]);
  const [topic, setTopic] = useState(() => useHandoffStore.getState().practiceTopic || "");
  const [webResearchId] = useState(() => useHandoffStore.getState().practiceWebResearchId || "");
  const [answer, setAnswer] = useState("");
  const [result, setResult] = useState<AnswerResult | null>(null);
  const [loading, setLoading] = useState(Boolean(id));
  const [working, setWorking] = useState(false);
  const { confirm, confirmElement } = useConfirm();
  const [error, setError] = useState("");
  const [webConsent, setWebConsent] = useState<WebPracticeConsent | null>(null);
  // S6 / D9: 出题 vs 搜现成的题 are two different promises; the mode travels with
  // every generate call so the server never has to guess.
  const [mode, setMode] = useState<"generate" | "search">("generate");
  // W1 E5：逐题生成（边出边看）。默认关闭 —— 每道题一次模型调用，用户显式选择才走。
  const [stepwise, setStepwise] = useState(false);
  const [questionCount, setQuestionCount] = useState<2 | 5 | 10>(5);
  const pipeline = useQuestionPipeline();
  const [resolution, setResolution] = useState<{ original: string; resolved: string } | null>(null);
  const [aiOpen, setAiOpen] = useState(false);
  const [aiQuestion, setAiQuestion] = useState("给我一个不直接揭示答案的提示。");
  const [aiAnswer, setAiAnswer] = useState("");
  const aiSessionByQuestionRef = useRef<Record<number, string>>(
    readTutorSessions(activeLibrary?.library_id, id),
  );
  // 问 AI answers stream through the same 30fps typewriter buffer as Chat so
  // SSE bursts don't appear as raw block dumps.
  const aiBufferRef = useRef<StreamBuffer | null>(null);
  function ensureAiBuffer() {
    if (!aiBufferRef.current) {
      aiBufferRef.current = new StreamBuffer(
        (chunk) => setAiAnswer((current) => current + chunk),
        { reducedMotion: prefersReducedMotion },
      );
    }
    return aiBufferRef.current;
  }
  const [aiStatus, setAiStatus] = useState("");
  const [aiError, setAiError] = useState("");
  const [aiWorking, setAiWorking] = useState(false);
  const aiAbortRef = useRef<AbortController | null>(null);

  const abortTutorStream = useCallback(() => {
    if (aiAbortRef.current) {
      aiAbortRef.current.abort();
      aiAbortRef.current = null;
    }
    aiBufferRef.current?.reset();
    setAiWorking(false);
    setAiStatus("");
  }, []);

  useEffect(() => {
    return () => {
      if (aiAbortRef.current) {
        aiAbortRef.current.abort();
        aiAbortRef.current = null;
      }
      aiBufferRef.current?.reset();
    };
  }, []);

  useEffect(() => {
    if (!aiOpen) return;
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") setAiOpen(false);
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [aiOpen]);

  const libraryId = activeLibrary?.library_id;
  const loadSession = useCallback(async (sessionId: number) => {
    setLoading(true);
    setError("");
    try {
      const loaded = await api.practice(sessionId);
      const question = loaded.questions[Math.min(loaded.progress.current_index, loaded.questions.length - 1)];
      setAnswer(readPracticeDraft(libraryId, sessionId, question?.id));
      setSession(loaded);
    } catch (reason) {
      setError(toErrorMessage(reason, "无法恢复练习。"));
    } finally {
      setLoading(false);
    }
  }, [libraryId]);

  const materialDocuments = useMemo(
    () => documents.filter((doc) => doc.collection !== "wiki"),
    [documents],
  );
  const scopeGroups = useMemo(() => derivePracticeScopeGroups(documents), [documents]);
  const selectedSingleDoc = useMemo(
    () => (scopeKey.startsWith("doc:")
      ? materialDocuments.find((doc) => `doc:${doc.document_id}` === scopeKey) ?? null
      : null),
    [materialDocuments, scopeKey],
  );
  const selectedScopeGroup = useMemo(
    () => (scopeKey.startsWith("doc:") ? null : scopeGroups.find((group) => group.key === scopeKey) ?? null),
    [scopeGroups, scopeKey],
  );
  const effectiveScope = useMemo(() => {
    if (selectedSingleDoc) {
      return { course: selectedSingleDoc.course || undefined, documentIds: [selectedSingleDoc.document_id] };
    }
    return resolveEffectivePracticeScope(selectedScopeGroup, selectedDocumentIds);
  }, [selectedSingleDoc, selectedScopeGroup, selectedDocumentIds]);
  const scopedDocuments = useMemo(() => {
    if (effectiveScope.documentIds.length === 0) return [];
    const byId = new Map(documents.map((doc) => [doc.document_id, doc]));
    return effectiveScope.documentIds
      .map((docId) => byId.get(docId) ?? selectedDocuments.find((doc) => doc.document_id === docId))
      .filter((doc): doc is NonNullable<typeof doc> => Boolean(doc));
  }, [documents, effectiveScope.documentIds, selectedDocuments]);

  // W1 E5：逐题生成跑完（且用户选了这条路）才开练习 —— 用 ref 守卫，避免导航后重复开局。
  const pipelineStartedRef = useRef(false);
  useEffect(() => {
    if (!stepwise || pipeline.status !== "done" || !pipeline.questionIds.length) return;
    if (pipelineStartedRef.current) return;
    pipelineStartedRef.current = true;
    void (async () => {
      try {
        const created = await api.startPractice(effectiveScope.course, pipeline.questionIds, "practice");
        navigate(`/practice/${created.practice_session_id}`);
      } catch (reason) {
        setError(toErrorMessage(reason, "暂时无法创建练习。请先导入相关资料。"));
      } finally {
        setWorking(false);
      }
    })();
  }, [stepwise, pipeline.status, pipeline.questionIds, effectiveScope.course, navigate]);

  useEffect(() => {
    setScopeKey("");
  }, [activeLibrary?.library_id]);

  useEffect(() => {
    useHandoffStore.getState().clearPracticeHandoff();
    setAnswer("");
    setResult(null);
    abortTutorStream();
    setAiOpen(false);
    setAiAnswer("");
    setAiError("");
    aiSessionByQuestionRef.current = readTutorSessions(activeLibrary?.library_id, id);
    setWebConsent(null);
    if (id) {
      try { setResolution(JSON.parse(sessionStorage.getItem(`bobodan:practice-resolution:${id}`) || "null")); }
      catch { setResolution(null); }
    } else {
      setResolution(null);
    }
    if (id) void loadSession(id);
    else void api.activePractice().then((value) => setActive(value.sessions)).catch(() => setActive([]));
  }, [abortTutorStream, activeLibrary?.library_id, id, loadSession]);

  const currentQuestion = useMemo(() => {
    if (!session) return null;
    return session.questions[Math.min(session.progress.current_index, session.questions.length - 1)] || null;
  }, [session]);

  function updateAnswer(value: string) {
    setAnswer(value);
    writePracticeDraft(activeLibrary?.library_id, id, currentQuestion?.id, value);
  }

  async function createPractice(event?: FormEvent, webConfirmed = false) {
    event?.preventDefault();
    setWorking(true);
    setError("");
    if (!webConfirmed) setWebConsent(null);
    try {
      const scopeTopic = scopedDocuments.length > 0
        ? scopedDocuments.map((document) => document.title || document.source).join("、")
        : (selectedScopeGroup?.label || "");
      const query = topic.trim() || scopeTopic;
      if (mode === "search" && !query) {
        setError("搜现成的题需要先写明主题，或者先选一份资料作为范围。");
        return;
      }
      if (stepwise && query && mode === "generate") {
        // W1 E5：逐题生成 —— 每就绪一道就显示一道，出完再开练习。
        pipelineStartedRef.current = false;
        await pipeline.start(query, questionCount, effectiveScope.documentIds, effectiveScope.course);
        return;
      }
      const generated = query
        ? await api.generateQuestions(
            query, effectiveScope.course, effectiveScope.documentIds, webResearchId || undefined, webConfirmed, mode, questionCount,
          )
        : null;
      if (generated?.status === "web_consent_required") {
        setWebConsent({
          query: generated.query || query,
          reason: generated.reason || "当前本地资料不足。",
          suggestedQuery: generated.suggested_query,
        });
        return;
      }
      const created = await api.startPractice(
        effectiveScope.course,
        generated?.question_ids || [],
        "practice",
        generated?.personalization || [],
      );
      const resolved = generated?.resolved_query || query;
      if (query && resolved && resolved.toLocaleLowerCase() !== query.toLocaleLowerCase()) {
        sessionStorage.setItem(`bobodan:practice-resolution:${created.practice_session_id}`, JSON.stringify({ original: query, resolved }));
      }
      navigate(`/practice/${created.practice_session_id}`);
    } catch (reason) {
      setError(toErrorMessage(reason, "暂时无法创建练习。请先导入相关资料。"));
    } finally {
      setWorking(false);
    }
  }

  async function submitAnswer(event: FormEvent) {
    event.preventDefault();
    if (!id || !currentQuestion || !answer.trim()) return;
    setWorking(true);
    setError("");
    try {
      const response = await api.submitAnswer(id, currentQuestion.id, answer.trim());
      writePracticeDraft(activeLibrary?.library_id, id, currentQuestion.id, "");
      setResult(response);
    } catch (reason) {
      setError(toErrorMessage(reason, "答案没有提交成功。"));
    } finally {
      setWorking(false);
    }
  }

  async function nextQuestion() {
    if (!id) return;
    setAnswer("");
    setResult(null);
    abortTutorStream();
    setAiOpen(false);
    setAiAnswer("");
    setAiError("");
    setAiStatus("");
    await loadSession(id);
  }

  async function abandon() {
    if (!id || !(await confirm({ title: "退出并放弃这次练习？", detail: "已提交的答案仍会保留。", confirmLabel: "放弃练习", danger: true }))) return;
    await api.abandonPractice(id);
    navigate("/practice");
  }

  async function askAi(event: FormEvent) {
    event.preventDefault();
    const submittedQuestion = aiQuestion.trim();
    if (!currentQuestion || !submittedQuestion || aiWorking) return;
    setAiWorking(true);
    setAiQuestion("");
    setAiAnswer("");
    aiBufferRef.current?.reset();
    setAiError("");
    setAiStatus("正在理解这道题");
    const previousSessionId = aiSessionByQuestionRef.current[currentQuestion.id];
    let nextSessionId = previousSessionId;
    try {
      const profile = useUiStore.getState().learningProfile;
      const prompt = [
        `我正在做这道题：${currentQuestion.question}`,
        `我的当前答案：${answer || "还没有作答"}`,
        `我的问题：${submittedQuestion}`,
        "请只围绕当前题目给出分步提示或指出思考方向，不要直接替我完成答案。",
      ].join("\n\n");
      // W1 E14：辅导会话声明自己的类别，别让它混进主会话列表。
      // 复习来源的练习标成 review（练习记录里本来就带 origin，不用猜）。
      const sessionKind = session?.origin === "review" ? "review" : "practice";
      aiAbortRef.current?.abort();
      const controller = new AbortController();
      aiAbortRef.current = controller;
      await streamChat(prompt, previousSessionId, selectedDocumentIds, { ...profile, sessionKind }, (streamEvent) => {
        if (streamEvent.event === "run_started") {
          nextSessionId = streamEvent.data.chat_session_id;
          aiSessionByQuestionRef.current[currentQuestion.id] = nextSessionId;
          writeTutorSessions(activeLibrary?.library_id, id, aiSessionByQuestionRef.current);
        }
        if (streamEvent.event === "status") setAiStatus(streamEvent.data.message);
        if (streamEvent.event === "message_delta") {
          setAiStatus("正在整理提示");
          ensureAiBuffer().push(streamEvent.data.content);
        }
        if (streamEvent.event === "run_failed") throw new Error(streamEvent.data.error.message);
        if (streamEvent.event === "run_completed") { ensureAiBuffer().drain(); setAiStatus(""); }
      }, controller.signal);
      if (aiAbortRef.current === controller) aiAbortRef.current = null;
      await refreshSessions();
      if (!previousSessionId && nextSessionId) void api.generateSessionTitle(nextSessionId).then(refreshSessions).catch(() => undefined);
    } catch (reason) {
      if (reason instanceof DOMException && reason.name === "AbortError") {
        return;
      }
      setAiError(toErrorMessage(reason, "暂时无法获得提示，请稍后重试。"));
      setAiStatus("");
    } finally {
      setAiWorking(false);
    }
  }

  if (loading) return <section className="page-scroll"><div className="page-container illustrated-loading"><BrandIllustration state="reading" size={76} /><LoadingState label="正在恢复练习进度…" /></div></section>;

  if (!id) return (
    <section className="page-scroll">
      {confirmElement}
      <div className="page-container practice-start">
        <header className="page-heading"><div><h2>开始一轮练习</h2></div></header>
        <nav className="practice-view-tabs" aria-label="练习视图">
          <button type="button" className="active" aria-current="page">开始练习</button>
          <button type="button" onClick={() => navigate("/practice/bank")}>题库</button>
        </nav>
        {error && <ErrorNotice message={error} />}
        <form className="practice-create" onSubmit={(event) => void createPractice(event)}>
          <div className="practice-mode" role="tablist" aria-label="出题方式">
            <button type="button" role="tab" aria-selected={mode === "generate"} className={mode === "generate" ? "active" : ""} onClick={() => { setMode("generate"); setWebConsent(null); }}>让 Bobodan 出题</button>
            <button type="button" role="tab" aria-selected={mode === "search"} className={mode === "search" ? "active" : ""} onClick={() => { setMode("search"); setWebConsent(null); }}>搜现成的题</button>
          </div>
          {mode === "generate" && (
            <button
              type="button"
              role="switch"
              aria-checked={stepwise}
              aria-label="逐题生成"
              className={"practice-stepwise " + (stepwise ? "on" : "")}
              disabled={working}
              onClick={() => setStepwise((value) => !value)}
            >
              <span className={"setting-toggle" + (stepwise ? " on" : "")} aria-hidden="true"><i /></span>
              <span><strong>逐题生成</strong><small>每出一道立刻显示，不等整批</small></span>
            </button>
          )}
          {stepwise && pipeline.status !== "idle" && (
            <section className="practice-stepwise-live" aria-live="polite">
              <header>
                <strong>
                  {pipeline.status === "running"
                    ? `正在逐题生成… 已就绪 ${pipeline.questions.length} 道${pipeline.failedCount ? `（${pipeline.failedCount} 道失败跳过）` : ""}`
                    : pipeline.status === "cancelled"
                      ? `已停止，保留已就绪的 ${pipeline.questions.length} 道`
                      : pipeline.status === "failed"
                        ? (pipeline.questions.length > 0
                          ? `部分题目生成失败，已保留 ${pipeline.questions.length} 道`
                          : "逐题生成未能完成")
                        : `已就绪 ${pipeline.questions.length} 道，正在开始练习…`}
                </strong>
                {pipeline.status === "running" && (
                  <button type="button" className="quiet-button" onClick={pipeline.cancel}>停止</button>
                )}
                {pipeline.status === "cancelled" && pipeline.questionIds.length > 0 && (
                  <button
                    type="button"
                    className="primary-button"
                    disabled={working}
                    onClick={() => void (async () => {
                      setWorking(true);
                      try {
                        const created = await api.startPractice(effectiveScope.course, pipeline.questionIds, "practice");
                        navigate(`/practice/${created.practice_session_id}`);
                      } catch (reason) {
                        setError(toErrorMessage(reason, "暂时无法创建练习。"));
                      } finally {
                        setWorking(false);
                      }
                    })()}
                  >
                    练习这 {pipeline.questionIds.length} 道
                  </button>
                )}
              </header>
              {/* W1 E5：每道就绪的题直接渲染成**可读卡片**（题型/难度/选项），
                  而不是只列一行题干 —— 用户要能看出这道题长什么样。 */}
              <ol className="practice-stepwise-questions">
                {pipeline.questions.map((item) => (
                  <li key={item.id} className="practice-stepwise-card">
                    <header>
                      <span className="practice-card-type">{questionTypeLabel(item.type || "", item.type || "")}</span>
                      {item.difficulty && (
                        <span className="practice-card-difficulty">{difficultyLabel(item.difficulty)}</span>
                      )}
                    </header>
                    <p className="practice-card-question"><MathText text={item.question} /></p>
                    {item.options.length > 0 && (
                      <ul className="practice-card-options">
                        {item.options.map((option) => <li key={option}><MathText text={option} /></li>)}
                      </ul>
                    )}
                  </li>
                ))}
              </ol>
              {pipeline.error && <p className="error-hint" role="alert">{pipeline.error}</p>}
            </section>
          )}
          <label htmlFor="practice-topic">想练习什么？</label>
          {working && <BrandIllustration state="writing" size={64} />}
          <div><input id="practice-topic" value={topic} onChange={(event) => { setTopic(event.target.value); setWebConsent(null); }} placeholder="例如：Dijkstra 的贪心证明" /><button className="primary-button" disabled={working}><Play size={16} />{working ? "正在准备" : mode === "search" ? "联网搜题" : `生成 ${questionCount} 题`}</button></div>
          <div className="practice-count-row" role="group" aria-label="出题数量">
            <span>题目数量</span>
            <div className="practice-mode practice-count-seg">
              {([2, 5, 10] as const).map((count) => (
                <button
                  key={count}
                  type="button"
                  aria-pressed={questionCount === count}
                  className={questionCount === count ? "active" : ""}
                  disabled={working}
                  onClick={() => setQuestionCount(count)}
                >
                  {count} 题
                </button>
              ))}
            </div>
          </div>
          <small>{mode === "search"
            ? "只提取网页上已经存在的题目，不自己编写；来源页会存成快照，可以点回原文。"
            : "留空时会从现有题库与资料重点中选择。"}</small>
          {(scopeGroups.length > 0 || materialDocuments.length > 0) && (
            <div className="practice-scope-row">
              <span className="practice-scope-label">课程 / 资料范围</span>
              <DropdownSelect
                value={scopeKey}
                onChange={(next) => { setScopeKey(next); setWebConsent(null); }}
                includeDefault
                defaultLabel="全部资料 / 已选范围"
                ariaLabel="按课程或文件夹筛选出题范围"
                disabled={working}
                options={[
                  ...scopeGroups.map((group) => ({
                    value: group.key,
                    label: `${group.label}（${group.count} 份）`,
                    hint: group.course ? "课程" : "文件夹",
                  })),
                  ...materialDocuments.slice(0, 60).map((doc) => ({
                    value: `doc:${doc.document_id}`,
                    label: doc.title || doc.source,
                    hint: "单篇资料",
                  })),
                ]}
              />
            </div>
          )}
          {(selectedSingleDoc || selectedScopeGroup || selectedDocuments.length > 0) && (
            <div className="practice-scope">
              <BookOpen size={16} />
              <span>
                {selectedSingleDoc
                  ? `已选单篇资料：${selectedSingleDoc.title || selectedSingleDoc.source}`
                  : selectedScopeGroup
                    ? `已选范围：${selectedScopeGroup.label}（${effectiveScope.documentIds.length} 份资料）${
                        selectedDocuments.length > 0 && effectiveScope.documentIds.length < selectedScopeGroup.documentIds.length
                          ? " · 已按书桌勾选缩窄"
                          : ""
                      }`
                    : `当前范围：${selectedDocuments.map((document) => document.title || document.source).slice(0, 3).join("、")}${selectedDocuments.length > 3 ? ` 等 ${selectedDocuments.length} 份` : ""}`}
              </span>
            </div>
          )}
          {webConsent && <section className="practice-web-consent">
            <BrandIllustration state="reading" size={54} />
            <div><strong>本地资料暂时不足</strong><p>{webConsent.reason}</p>{webConsent.suggestedQuery && <small>建议按“{webConsent.suggestedQuery}”继续查找</small>}</div>
            <button type="button" className="primary-button" disabled={working} onClick={() => void createPractice(undefined, true)}><Globe2 size={16} />联网找资料出题</button>
          </section>}
        </form>
        {active.length > 0 && <section className="resume-section"><h3>继续未完成练习</h3>{active.map((item) => (
          <button className="resume-row" key={item.practice_session_id} onClick={() => navigate(`/practice/${item.practice_session_id}`)}>
            <span><BookOpen size={16} /><strong>练习 #{item.practice_session_id}</strong><small>{item.question_count} 题 · {formatRelativeDate(item.updated_at)}</small></span><ArrowRight size={16} />
          </button>
        ))}</section>}
      </div>
    </section>
  );

  if (error && !session) return <section className="page-scroll"><div className="page-container"><ErrorNotice message={error} action={<button className="quiet-button" onClick={() => id && void loadSession(id)}><RotateCcw size={16} />重试</button>} /></div></section>;

  if (session && session.progress.completed) {
    const hasMistakes = session.attempts.some((item) => !item.is_correct && item.verdict !== "partial");
    return (
      <section className="page-scroll"><div className="page-container">
        <div className="practice-summary">
          {/* W1 E15：小结必须与事实一致（partial 不进错题本，就不能说"错题已入队"）。 */}
          <header className="practice-summary-header">
            <BrandIllustration state={hasMistakes ? "encouraging" : "celebrating"} size={84} />
            <div><span>练习小结</span><h2>这一轮练习已完成</h2><p>{practiceSummaryLine(session.progress)}</p></div>
          </header>
          {session.attempts.length > 0 && <section className="summary-recap"><h3>逐题回顾</h3>{session.questions.map((question) => {
            const attempt = session.attempts.find((item) => item.question_id === question.id);
            // Three-state recap (E15): a partial short answer is not a failure.
            const recapState = !attempt ? "未作答" : attempt.verdict === "partial" ? "基本正确" : attempt.is_correct ? "答对" : "答错";
            return <article key={question.id} className={`recap-item ${attempt?.is_correct ? "correct" : attempt?.verdict === "partial" ? "partial" : ""}`}>
              <div className="recap-head"><span>{recapState}</span><p>{question.question}</p></div>
              {attempt && <small>你的答案：{attempt.user_answer}</small>}
            </article>;
          })}</section>}
          <footer className="practice-summary-actions"><button className="primary-button" onClick={() => navigate("/review")}><CheckCircle2 size={17} />查看复习建议</button><button className="quiet-button" onClick={() => navigate("/practice/bank")}>在题库中查看</button><button className="quiet-button" onClick={() => navigate("/practice")}>再练一轮</button></footer>
        </div>
      </div></section>
    );
  }

  if (!session || !currentQuestion) {
    return <section className="page-scroll"><div className="page-container illustrated-loading"><BrandIllustration state="reading" size={76} /><LoadingState label="正在恢复练习进度…" /></div></section>;
  }

  const progress = Math.max(4, ((session.progress.current_index + (result ? 1 : 0)) / session.progress.total) * 100);
  const stripOptionPrefix = (raw: string) => raw.replace(/^\s*[A-Ha-h]\s*[.．、)）:：]\s*/, "").trim() || raw;
  const answerChoices = currentQuestion.type === "true_false"
    ? [
        { value: "true", marker: "对", label: "正确" },
        { value: "false", marker: "错", label: "错误" },
      ]
    : (currentQuestion.options || []).map((option, index) => {
        const marker = String.fromCharCode(65 + index);
        return {
          value: marker,
          marker,
          label: stripOptionPrefix(option),
        };
      });
  const visibleExplanation = result ? distinctExplanation(result.feedback, result.explanation) : "";
  return (
    <section className={`page-scroll practice-page${aiOpen ? " with-ai-drawer" : ""}`}>
      {confirmElement}
      <div className="practice-main-scroll">
      <div className="practice-container">
        <header className="practice-header"><div><span>{questionTypeLabel(currentQuestion.type, currentQuestion.type_label)} · {difficultyLabel(currentQuestion.difficulty)}</span><strong>第 {session.progress.current_index + 1} / {session.progress.total} 题</strong>{resolution && <small>已将“{resolution.original}”按“{resolution.resolved}”理解</small>}</div><button className="quiet-button" onClick={() => void abandon()}><LogOut size={15} />退出练习</button></header>
        <div className="progress-track"><span style={{ width: `${progress}%` }} /></div>
        {session.personalization?.length ? <details className="personalization-chip practice-personalization"><summary><Brain size={13} />本轮个性化依据 <span>{session.personalization.length}</span></summary><div>{session.personalization.map((reference) => <section key={reference.id}><strong>{reference.title}</strong><p>{reference.content}</p><small>{reference.scope === "global" ? "全局" : "当前资料库"}</small></section>)}</div></details> : null}
        <form className="question-sheet" onSubmit={(event) => void submitAnswer(event)}>
          <h2><MathText text={currentQuestion.question} /></h2>
          {answerChoices.length ? <div className="answer-options">{answerChoices.map((choice) => (
            <label className={`${answer === choice.value ? "selected" : ""} ${result ? "locked" : ""}`} key={choice.value}><input type="radio" name="answer" value={choice.value} checked={answer === choice.value} disabled={Boolean(result)} onChange={() => updateAnswer(choice.value)} /><span>{choice.marker}</span><strong><MathText text={choice.label} /></strong></label>
          ))}</div> : <textarea className="short-answer" rows={6} value={answer} disabled={Boolean(result)} onChange={(event) => updateAnswer(event.target.value)} placeholder="用自己的话写下答案。可以不完整，Bobodan 会指出缺少的部分。" />}
          <AttributionBadges attribution={currentQuestion.attribution} />
          {error && <ErrorNotice message={error} />}
          {result && <div className={`answer-feedback ${result.verdict === "partial" ? "partial" : result.is_correct ? "correct" : "review"}`}><div>{result.verdict === "partial" || result.is_correct ? <img className="brand-expression" src="/assets/brand/expressions/bobodan-expression-content.webp" width="42" height="42" alt="" /> : <CheckCircle2 size={19} />}<strong>{verdictLabel(result)}</strong></div><p><MathText text={result.feedback} /></p>{visibleExplanation && <p><MathText text={visibleExplanation} /></p>}{result.verdict !== "correct" && result.correct_answer && <small>参考答案：<MathText text={result.correct_answer} /></small>}{result.mastery_changes?.length ? <div className="mastery-changes">{result.mastery_changes.map((change, index) => change.concept ? <small key={index}>知识点「{change.concept}」：{masteryStatusText(change.status)}</small> : null)}</div> : null}</div>}
          <footer className="practice-actions">
            <button type="button" className="quiet-button" onClick={() => setAiOpen((open) => !open)}><CircleHelp size={16} />{aiOpen ? "收起问 AI" : "问 AI"}</button>
            {result ? <button type="button" className="primary-button" onClick={() => void nextQuestion()}>{result.session_completed ? "查看小结" : "下一题"}<ArrowRight size={16} /></button>
              : <button type="submit" className="primary-button" disabled={!answer.trim() || working}>{working ? "正在批改" : "提交答案"}<ArrowRight size={16} /></button>}
          </footer>
        </form>
      </div>
      </div>
      {aiOpen && <aside className="practice-ai-drawer" role="dialog" aria-modal="false" aria-labelledby="practice-ai-title">
        <header><div><span>当前题目辅导</span><strong id="practice-ai-title">问 Bobodan</strong></div><button className="icon-button" type="button" aria-label="关闭问 AI" onClick={() => setAiOpen(false)}><X size={18} /></button></header>
        <div className="practice-ai-context"><small>只围绕第 {session.progress.current_index + 1} 题</small><p><MathText text={currentQuestion.question} /></p></div>
        {aiAnswer && <div className="practice-ai-answer"><ReactMarkdown remarkPlugins={MARKDOWN_REMARK_PLUGINS} rehypePlugins={MARKDOWN_REHYPE_PLUGINS} components={SAFE_MARKDOWN_COMPONENTS}>{normalizeMathDelimiters(aiAnswer)}</ReactMarkdown></div>}
        {aiStatus && <div className="practice-ai-status" role="status">{aiStatus}</div>}
        {aiError && <ErrorNotice message={aiError} />}
        <form onSubmit={(event) => void askAi(event)}>
          <textarea rows={3} value={aiQuestion} placeholder="继续追问这道题的思路或某一步…" aria-label="向 AI 追问当前题目" onChange={(event) => setAiQuestion(event.target.value)} />
          <button className="primary-button" disabled={aiWorking || !aiQuestion.trim()}><Send size={15} />{aiWorking ? "正在思考" : "发送"}</button>
        </form>
      </aside>}
    </section>
  );
}
