import { Check, CircleHelp } from "lucide-react";
import { useCallback, useEffect, useRef, useState } from "react";

import type { AskUserArtifact } from "../../types";

const TYPING_GUARD_MS = 1200;

/**
 * E4: renders an ask_user interaction. The card is projected from the persisted
 * lifecycle, so a reload shows the answers in place instead of asking again.
 */
export function AskUserCard({ artifact, busy, onAnswer, onSkip }: {
  artifact: AskUserArtifact;
  busy: boolean;
  onAnswer: (artifact: AskUserArtifact, answers: Array<{ id: string; answer: string }>) => void;
  /** W1 E4：先不答 —— 关闭这张卡片并让暂停的那一轮继续（不是把用户晾在这儿）。 */
  onSkip?: (artifact: AskUserArtifact) => void;
}) {
  const [draft, setDraft] = useState<Record<string, string>>({});
  // W1 E4：multi_select 的答案是**一组**，必须与单选分开存 —— 旧实现只有一份字符串草稿，
  // 点第二个选项就把第一个顶掉，"可以多选"从来没有兑现过。
  const [multiDraft, setMultiDraft] = useState<Record<string, string[]>>({});
  const mountedAtRef = useRef(0);
  const resolved = artifact.status === "answered" || artifact.status === "graded";
  const answersById = new Map((artifact.answers || []).map((item) => [item.id, item.answer]));
  // A closed interaction is not necessarily an answered one: the session moving
  // on (or the data-hygiene window) skips it, and the card must say so instead
  // of rendering empty answers as if the user had chosen.
  const skipped = resolved && Boolean(artifact.closure) && artifact.closure !== "answered";

  const choose = useCallback((question: { id: string; multi_select?: boolean }, option: string) => {
    if (!question.multi_select) {
      setDraft((current) => ({ ...current, [question.id]: option }));
      return;
    }
    setMultiDraft((current) => {
      const currentPicks = current[question.id] || [];
      const next = currentPicks.includes(option)
        ? currentPicks.filter((item) => item !== option)
        : [...currentPicks, option];
      return { ...current, [question.id]: next };
    });
  }, []);

  const singleOptionQuestion = !resolved && artifact.questions.length === 1 && (artifact.questions[0].options?.length || 0) > 0
    ? artifact.questions[0]
    : null;

  useEffect(() => {
    mountedAtRef.current = Date.now();
  }, [artifact.artifact_id]);

  // Alma ux1_keys: 1.2s typing guard prevents trailing keystrokes from accidentally selecting an option;
  // afterwards 1–9 toggles options cleanly when focus is outside text inputs.
  useEffect(() => {
    if (!singleOptionQuestion || busy) return;
    const options = singleOptionQuestion.options || [];
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.ctrlKey || event.metaKey || event.altKey) return;
      const target = event.target as HTMLElement | null;
      if (target && (target.tagName === "INPUT" || target.tagName === "TEXTAREA" || target.isContentEditable)) {
        return;
      }
      if (Date.now() - mountedAtRef.current < TYPING_GUARD_MS) return;
      const digit = Number(event.key);
      if (Number.isInteger(digit) && digit >= 1 && digit <= Math.min(9, options.length)) {
        event.preventDefault();
        choose(singleOptionQuestion, options[digit - 1]);
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [busy, choose, singleOptionQuestion]);

  if (resolved) {
    return <section
      className={["ask-user-card", "hitl-card", "resolved", skipped ? "skipped" : ""].filter(Boolean).join(" ")}
      data-state={skipped ? "rejected" : "approved"}
    >
      <header>
        <span><CircleHelp size={15} />需要你选择</span>
        <strong className="hitl-status-pill">{skipped ? "没有作答，已跳过" : "已回答"}</strong>
      </header>
      <div className="ask-user-summary">
        {artifact.questions.map((question) => (
          <div key={question.id}><small>{question.prompt}</small><p>{answersById.get(question.id) || (skipped ? "未回答" : "—")}</p></div>
        ))}
      </div>
    </section>;
  }

  const picks = (id: string) => multiDraft[id] || [];
  const complete = artifact.questions.every((question) => question.multi_select
    ? picks(question.id).length > 0
    : (draft[question.id] || "").trim().length > 0);

  function answerFor(question: { id: string; multi_select?: boolean }): string {
    if (!question.multi_select) return (draft[question.id] || "").trim();
    return picks(question.id).join(", ");
  }
  return <section className="ask-user-card hitl-card" data-state="pending">
    <header><span><CircleHelp size={15} />需要你选择</span><strong className="hitl-status-pill">回答后 Bobodan 会继续</strong></header>
    <div className="ask-user-questions">
      {artifact.questions.map((question) => (
        <div key={question.id} className="ask-user-question">
          <p>{question.prompt}</p>
          {question.options && question.options.length > 0
            ? <div className="ask-user-options">
                {question.options.map((option, optIdx) => {
                  const selectedOption = question.multi_select
                    ? picks(question.id).includes(option)
                    : draft[question.id] === option;
                  return (
                    <button
                      key={option}
                      type="button"
                      className={selectedOption ? "active" : ""}
                      aria-pressed={question.multi_select ? selectedOption : undefined}
                      onClick={() => choose(question, option)}
                    >
                      {singleOptionQuestion && optIdx < 9 && (
                        <kbd className="ask-user-keycap" aria-hidden="true">{optIdx + 1}</kbd>
                      )}
                      {selectedOption && <Check size={13} className="ask-user-pick-icon" aria-hidden="true" />}
                      {option}
                    </button>
                  );
                })}
              </div>
            : <input
                value={draft[question.id] || ""}
                onChange={(event) => setDraft((current) => ({ ...current, [question.id]: event.target.value }))}
                placeholder="写下你的回答"
              />}
        </div>
      ))}
    </div>
    <footer>
      {onSkip && (
        <button className="quiet-button" type="button" disabled={busy} onClick={() => onSkip(artifact)}>
          先不答，跳过
        </button>
      )}
      <button
        className="primary-button"
        disabled={busy || !complete}
        onClick={() => onAnswer(artifact, artifact.questions.map((question) => ({ id: question.id, answer: answerFor(question) })))}
      ><Check size={15} />提交</button>
    </footer>
  </section>;
}
