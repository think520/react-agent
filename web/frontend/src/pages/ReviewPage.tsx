import { useCallback, useEffect, useMemo, useState } from "react";
import { ArrowRight, BookOpenCheck, Brain, CalendarCheck2, Check, Download, Library, RefreshCw } from "lucide-react";
import { useNavigate } from "react-router-dom";

import { EmptyState, ErrorNotice, LoadingState, textValue } from "../components/common";
import { MathText } from "../components/MathText";
import { api } from "../lib/api";
import { wrongAnswerFallbackNotice } from "../lib/wrongAnswerMode";
import { masteryLabel, nextObjectiveText } from "../lib/reviewObjective";
import { useHandoffStore } from "../stores/handoffStore";
import { notifyInfo } from "../stores/noticeStore";
import type { ReviewQueue, TodayPlanEntry, WeakPrerequisite } from "../types";

interface ReviewItem {
  id: string;
  kind: "到期" | "错题" | "薄弱点";
  title: string;
  meta: string;
  questionIds: number[];
  attemptId?: number;
  /** W1 E6：引擎推导的掌握度（含来源说明），没有就不显示。 */
  mastery?: string;
  weakPrerequisites: WeakPrerequisite[];
}

function parseWeakPrerequisites(record: Record<string, unknown>): WeakPrerequisite[] {
  if (!Array.isArray(record.weak_prerequisites)) return [];
  return record.weak_prerequisites.filter(
    (item): item is WeakPrerequisite =>
      Boolean(item && typeof item === "object" && typeof (item as WeakPrerequisite).concept === "string"),
  );
}

function prereqStatusText(status: string): string {
  if (status === "needs_review") return "需复习";
  if (status === "learning") return "学习中";
  return "未练过";
}

function questionIds(record: Record<string, unknown>): number[] {
  if (Array.isArray(record.question_ids)) {
    return record.question_ids.filter((value): value is number => typeof value === "number");
  }
  return typeof record.question_id === "number" ? [record.question_id] : [];
}

function nextReviewText(queue: ReviewQueue | null): string {
  const next = queue?.next_review;
  if (!next?.next_review) return "";
  const date = new Date(next.next_review);
  if (Number.isNaN(date.getTime())) return "";
  const when = date.toLocaleString("zh-CN", { month: "numeric", day: "numeric", hour: "2-digit", minute: "2-digit" });
  return "下一次复习：" + when + " · " + next.concept;
}

/** W1 E9：队列带回来的"最近一次答错是哪次"（没有作答历史就是 undefined）。 */
function lastAttemptId(record: Record<string, unknown>): number | undefined {
  const value = record.last_attempt_id;
  return typeof value === "number" && value > 0 ? value : undefined;
}

export function ReviewPage() {
  const navigate = useNavigate();
  const [queue, setQueue] = useState<ReviewQueue | null>(null);
  const [todayPlans, setTodayPlans] = useState<TodayPlanEntry[]>([]);
  const [completingTaskKey, setCompletingTaskKey] = useState("");
  const [exportingGuide, setExportingGuide] = useState(false);
  const [loading, setLoading] = useState(true);
  const [workingId, setWorkingId] = useState("");
  const [error, setError] = useState("");

  const loadPlans = useCallback(async () => {
    try {
      const today = await api.todayTasks();
      setTodayPlans(Array.isArray(today.plans) ? today.plans : []);
    } catch {
      // Learning plan card is optional; never block the review queue when absent.
      setTodayPlans([]);
    }
  }, []);

  const loadQueue = useCallback(async () => {
    setLoading(true);
    setError("");
    try {
      const [queueData] = await Promise.all([api.reviewQueue(), loadPlans()]);
      setQueue(queueData);
    } catch (reason) { setError(reason instanceof Error ? reason.message : "无法读取复习队列。"); }
    finally { setLoading(false); }
  }, [loadPlans]);

  async function handleCompleteTask(planId: number, day: number, taskIndex: number) {
    const key = `${planId}-${day}-${taskIndex}`;
    setCompletingTaskKey(key);
    try {
      await api.completePlanTask(planId, day, taskIndex);
      await loadPlans();
      notifyInfo("已完成该项学习计划任务。");
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "无法打卡完成该任务。");
    } finally {
      setCompletingTaskKey("");
    }
  }

  async function handleExportStudyGuide() {
    if (exportingGuide) return;
    setExportingGuide(true);
    setError("");
    try {
      const result = await api.exportStudyGuide();
      const markdown = typeof result?.markdown === "string" ? result.markdown : "";
      if (!markdown.trim()) {
        notifyInfo("当前暂无可导出的考前复习内容。");
        return;
      }
      const blob = new Blob([markdown], { type: "text/markdown;charset=utf-8" });
      const url = URL.createObjectURL(blob);
      const link = document.createElement("a");
      link.href = url;
      link.download = result.filename || `考前复习手册-${new Date().toISOString().slice(0, 10)}.md`;
      document.body.appendChild(link);
      link.click();
      link.remove();
      window.setTimeout(() => URL.revokeObjectURL(url), 1000);
      notifyInfo("考前复习手册已导出为 Markdown。");
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "暂时无法导出考前复习手册。");
    } finally {
      setExportingGuide(false);
    }
  }

  useEffect(() => { void loadQueue(); }, [loadQueue]);

  const items = useMemo<ReviewItem[]>(() => {
    if (!queue) return [];
    const dueMeta = (status: unknown) => {
      if (status === "mastered") return "已掌握，按计划到期复习";
      if (status === "learning") return "学习中，按计划到期复习";
      if (status === "needs_review") return "需要复习，今天到期";
      return "按照学习计划到期";
    };
    return [
      ...queue.due_concepts.map((record, index) => ({ id: `due-${index}`, kind: "到期" as const, title: textValue(record, ["concept", "title", "name"], "待复习知识点"), meta: dueMeta(textValue(record, ["status"], "按照学习计划到期")), questionIds: questionIds(record), attemptId: lastAttemptId(record), mastery: masteryLabel(record), weakPrerequisites: parseWeakPrerequisites(record) })),
      ...queue.wrong_answers.map((record, index) => ({ id: `wrong-${index}`, kind: "错题" as const, title: textValue(record, ["question", "concept", "title"], "需要回看的错题"), meta: textValue(record, ["feedback", "course"], "将生成考察同一误区的变式题"), questionIds: questionIds(record), attemptId: typeof record.attempt_id === "number" ? record.attempt_id : undefined, weakPrerequisites: parseWeakPrerequisites(record) })),
      ...queue.weaknesses.map((record, index) => ({ id: `weak-${index}`, kind: "薄弱点" as const, title: textValue(record, ["concept", "name", "title"], "尚未掌握的知识点"), meta: textValue(record, ["reason", "status"], "建议进行针对性练习"), questionIds: questionIds(record), attemptId: lastAttemptId(record), mastery: masteryLabel(record), weakPrerequisites: parseWeakPrerequisites(record) })),
    ];
  }, [queue]);
  const nextReview = nextReviewText(queue);

  function practicePrerequisite(concept: string) {
    useHandoffStore.getState().setPracticeTopic(concept);
    navigate("/practice");
  }

  async function startReview(item: ReviewItem) {
    setWorkingId(item.id);
    setError("");
    try {
      let ids: number[];
      // W1 E9：只要这条记录带着"最近一次答错"，到期与薄弱点也走**变式通道** ——
      // 变式针对的是当初那个误区，而不是把原题重放一遍（没有作答历史的新概念才按概念出题）。
      if (item.attemptId) {
        const variant = await api.generateWrongAnswerVariant(item.attemptId);
        const fallbackReason = wrongAnswerFallbackNotice(variant.mode, variant.reason);
        if (fallbackReason) notifyInfo(fallbackReason);
        ids = [variant.question_id];
      } else if (item.questionIds.length) {
        ids = item.questionIds;
      } else {
        const generated = await api.generateQuestions(item.title);
        if (generated.status === "web_consent_required") {
          setError(generated.reason || "当前本地资料不足以直接出复习题，可先导入相关资料或前往练习页联网补充。");
          setWorkingId("");
          return;
        }
        ids = generated.question_ids || [];
      }
      if (!ids.length) {
        setError("未能为该知识点生成复习题，请稍后重试或前往练习页手动出题。");
        setWorkingId("");
        return;
      }
      const practice = await api.startPractice(undefined, ids, "review");
      navigate(`/practice/${practice.practice_session_id}`);
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "无法准备复习题。");
      setWorkingId("");
    }
  }

  async function startBatchReview() {
    if (!items.length || workingId) return;
    setWorkingId("batch");
    setError("");
    try {
      // Collect existing due/wrong question IDs (up to 10) for an instant batch session;
      // if all top items require fresh variant generation, start the highest-priority item.
      const pooled = Array.from(new Set(items.flatMap((item) => item.questionIds))).slice(0, 10);
      if (pooled.length > 0) {
        const practice = await api.startPractice(undefined, pooled, "review");
        navigate(`/practice/${practice.practice_session_id}`);
        return;
      }
      await startReview(items[0]);
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "无法开始今日复习。");
      setWorkingId("");
    }
  }

  return (
    <section className="page-scroll">
      <div className="page-container review-container">
        <header className="page-heading">
          <div><h2>今天的复习</h2></div>
          <div className="heading-actions">
            {items.length > 0 && (
              <button className="primary-button" type="button" disabled={Boolean(workingId)} onClick={() => void startBatchReview()}>
                <BookOpenCheck size={16} />{workingId === "batch" ? "正在准备…" : "一键开始今日复习"}
              </button>
            )}
            <button className="quiet-button" type="button" disabled={exportingGuide} onClick={() => void handleExportStudyGuide()}>
              <Download size={16} />{exportingGuide ? "正在导出…" : "导出考前复习手册"}
            </button>
            <button className="quiet-button" type="button" onClick={() => navigate("/practice/bank")}><Library size={16} />题库</button>
            <button className="quiet-button" type="button" onClick={() => void loadQueue()}><RefreshCw size={16} />刷新</button>
          </div>
        </header>
        {error && <ErrorNotice message={error} />}
        {!loading && todayPlans.length > 0 && (
          <details className="review-plan-card">
            <summary>
              <CalendarCheck2 size={16} />
              <span>当前学习计划：{todayPlans[0].title}</span>
              {todayPlans[0].deadline && <small className="review-plan-deadline">截止 {todayPlans[0].deadline}</small>}
              <span className="review-plan-count">
                待办 {todayPlans.reduce((sum, plan) => sum + plan.steps.reduce((s, step) => s + step.tasks.length, 0), 0)} 项
              </span>
            </summary>
            <div className="review-plan-body">
              {todayPlans.map((plan) => (
                <div key={plan.plan_id} className="review-plan-group">
                  {todayPlans.length > 1 && <strong className="review-plan-title">{plan.title}</strong>}
                  {plan.steps.slice(0, 2).map((step) => (
                    <div key={`${plan.plan_id}-${step.day}`} className="review-plan-step">
                      <span className="review-plan-day">第 {step.day} 天</span>
                      <ul className="review-plan-tasks">
                        {step.tasks.map((rawTask, fallbackIndex) => {
                          const taskIndex = typeof rawTask === "object" && rawTask !== null
                            ? (typeof rawTask.task_index === "number" ? rawTask.task_index : typeof rawTask.index === "number" ? rawTask.index : fallbackIndex)
                            : fallbackIndex;
                          const taskText = typeof rawTask === "string" ? rawTask : rawTask.text;
                          const key = `${plan.plan_id}-${step.day}-${taskIndex}`;
                          const busy = completingTaskKey === key;
                          return (
                            <li key={key} className="review-plan-task-row">
                              <span className="review-plan-task-text">{taskText}</span>
                              <button
                                type="button"
                                className="quiet-button review-plan-check-btn"
                                disabled={Boolean(completingTaskKey)}
                                onClick={() => void handleCompleteTask(plan.plan_id, step.day, taskIndex)}
                              >
                                <Check size={14} />{busy ? "打卡中…" : "完成"}
                              </button>
                            </li>
                          );
                        })}
                      </ul>
                    </div>
                  ))}
                </div>
              ))}
            </div>
          </details>
        )}
        {loading ? <LoadingState label="正在整理复习队列…" state="thinking" /> : items.length ? <>
          {queue?.personalization?.length ? <details className="personalization-chip review-personalization"><summary><Brain size={16} />复习排序依据 <span>{queue.personalization.length}</span></summary><div>{queue.personalization.map((reference) => <section key={reference.id}><strong><MathText text={reference.title} /></strong><p><MathText text={reference.content} /></p><small>{reference.scope === "global" ? "全局" : "当前资料库"}</small></section>)}</div></details> : null}
          {/* W1 E6：先把"今天下一件该做什么"说出来（纯函数引擎给优先级）。 */}
          {nextObjectiveText(queue?.next_objective) && (
            <p className="review-objective">{nextObjectiveText(queue?.next_objective)}</p>
          )}
          <div className="review-summary">
            <div><strong>{queue?.due_concepts.length || 0}</strong><span>到期知识点</span></div>
            <div><strong>{queue?.wrong_total ?? queue?.wrong_answers.length ?? 0}</strong><span>需要回看的错题</span></div>
            <div><strong>{queue?.weaknesses.length || 0}</strong><span>当前薄弱点</span></div>
          </div>
          <div className="review-list">{items.map((item, index) => (
            <article className="review-row" key={item.id}>
              <span className="review-index">{String(index + 1).padStart(2, "0")}</span>
              <span className={`review-kind ${item.kind}`}>{item.kind}</span>
              <div>
                <h3><MathText text={item.title} /></h3>
                <p><MathText text={item.meta} /></p>
                {item.mastery && <small className="review-mastery">{item.mastery}</small>}
                {item.weakPrerequisites.length > 0 && (
                  <div className="review-prereqs">
                    <span>可能卡在前置：</span>
                    {item.weakPrerequisites.map((prereq) => (
                      <button
                        key={prereq.concept_id || prereq.concept}
                        type="button"
                        className="review-prereq-pill"
                        title="先补前置：点击开始该概念练习"
                        onClick={() => practicePrerequisite(prereq.concept)}
                      >
                        {prereq.concept}（{prereqStatusText(prereq.status)}）
                      </button>
                    ))}
                  </div>
                )}
              </div>
              <button className="quiet-button" disabled={Boolean(workingId)} onClick={() => void startReview(item)}>{workingId === item.id ? "正在准备" : item.kind === "错题" ? "生成变式题" : "开始复习"}<ArrowRight size={16} /></button>
            </article>
          ))}</div>
          {(queue?.wrong_total || 0) > queue!.wrong_answers.length && (
            <p className="review-more">
              这里列出最新 {queue!.wrong_answers.length} 道，共 {queue!.wrong_total} 道错题。
              <button className="text-link" type="button" onClick={() => navigate("/practice/bank")}>在题库中查看全部</button>
            </p>
          )}
        </> : <EmptyState state="celebrating" title="今天没有到期内容" description={nextReview || "可以开始一轮新练习，或回到资料库继续阅读。"} action={<button className="primary-button" onClick={() => navigate("/practice")}><BookOpenCheck size={16} />开始练习</button>} />}
      </div>
    </section>
  );
}
