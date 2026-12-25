import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { api } from "../lib/api";
import { useHandoffStore } from "../stores/handoffStore";
import { ReviewPage } from "./ReviewPage";

vi.mock("../lib/api", async (importOriginal) => {
  const actual = await importOriginal<typeof import("../lib/api")>();
  return {
    ...actual,
    api: {
      ...actual.api,
      reviewQueue: vi.fn(),
      generateWrongAnswerVariant: vi.fn(),
      generateQuestions: vi.fn(),
      startPractice: vi.fn(),
    },
  };
});

function renderPage() {
  return render(<MemoryRouter><ReviewPage /></MemoryRouter>);
}

beforeEach(() => {
  vi.mocked(api.reviewQueue).mockResolvedValue({
    due_concepts: [],
    wrong_answers: [],
    weaknesses: [],
    wrong_total: 0,
    personalization: [],
    next_review: {
      concept: "Dijkstra 最短路径",
      status: "learning",
      next_review: "2026-09-26T02:00:00Z",
    },
  });
});

afterEach(() => {
  cleanup();
  vi.clearAllMocks();
  useHandoffStore.getState().clearPracticeHandoff();
});

describe("ReviewPage queue explanations", () => {
  it("shows the next scheduled review when nothing is due", async () => {
    renderPage();

    expect(await screen.findByText("今天没有到期内容")).toBeInTheDocument();
    expect(screen.getByText(/下一次复习：.*Dijkstra 最短路径/)).toBeInTheDocument();
  });

  it("explains why wrong answers and weaknesses can overlap", async () => {
    vi.mocked(api.reviewQueue).mockResolvedValue({
      due_concepts: [],
      wrong_answers: [{ question: "为什么需要松弛操作？", question_id: 1 }],
      // 真契约：reason 由后端算出来（W1 E9）。以前这里的 mock 是自己编的，
      // 于是"界面能显示后端给的原因"这件事从来没被验证过。
      weaknesses: [{ concept: "最短路径", reason: "近 5 次作答里错了 3 次", total_attempts: 5, wrong_count: 3, error_rate: 0.6 }],
      wrong_total: 1,
      personalization: [],
      next_review: null,
    });

    renderPage();

    // 后端给的原因要真的上屏（不是那句兜底话）。
    expect(await screen.findByText("近 5 次作答里错了 3 次")).toBeInTheDocument();
    expect(screen.queryByText("建议进行针对性练习")).toBeNull();
  });

  it("后端没给原因时才退回兜底说明（老数据）", async () => {
    vi.mocked(api.reviewQueue).mockResolvedValue({
      due_concepts: [],
      wrong_answers: [],
      weaknesses: [{ concept: "最短路径" }],
      wrong_total: 0,
      personalization: [],
      next_review: null,
    });

    renderPage();

    expect(await screen.findByText("建议进行针对性练习")).toBeInTheDocument();
  });
});

describe("到期复习的变式通道（W1 E9）", () => {
  it("带着'最近一次答错'的到期项走变式通道，而不是重放原题", async () => {
    vi.mocked(api.reviewQueue).mockResolvedValue({
      due_concepts: [{ concept: "最短路径", status: "learning", question_ids: [7], last_attempt_id: 11 }],
      wrong_answers: [],
      weaknesses: [],
      wrong_total: 0,
      personalization: [],
      next_review: null,
    });
    vi.mocked(api.generateWrongAnswerVariant).mockResolvedValue({ question_id: 42, mode: "variant" } as never);
    vi.mocked(api.startPractice).mockResolvedValue({ practice_session_id: 9 } as never);

    renderPage();
    fireEvent.click(await screen.findByRole("button", { name: /开始复习/ }));

    await waitFor(() => expect(api.generateWrongAnswerVariant).toHaveBeenCalledWith(11));
    expect(api.startPractice).toHaveBeenCalledWith(undefined, [42], "review");
    expect(api.generateQuestions).not.toHaveBeenCalled();
  });

  it("没有作答历史的新概念才按概念出题", async () => {
    vi.mocked(api.reviewQueue).mockResolvedValue({
      due_concepts: [{ concept: "新概念", status: "learning", question_ids: [], last_attempt_id: null }],
      wrong_answers: [],
      weaknesses: [],
      wrong_total: 0,
      personalization: [],
      next_review: null,
    });
    vi.mocked(api.generateQuestions).mockResolvedValue({ question_ids: [5] } as never);
    vi.mocked(api.startPractice).mockResolvedValue({ practice_session_id: 9 } as never);

    renderPage();
    fireEvent.click(await screen.findByRole("button", { name: /开始复习/ }));

    await waitFor(() => expect(api.generateQuestions).toHaveBeenCalledWith("新概念"));
    expect(api.generateWrongAnswerVariant).not.toHaveBeenCalled();
  });
});

// W1 E6 接线：复习页要说清"今天先做什么"，以及掌握度是推导的还是存量。
it("显示引擎给的下一步，并标注推导/存量掌握度", async () => {
  vi.mocked(api.reviewQueue).mockResolvedValue({
    due_concepts: [{
      concept: "极限", status: "learning", question_ids: [7],
      mastery: 0.5, evidence: 1, mastery_source: "history",
    }],
    wrong_answers: [],
    weaknesses: [{ concept: "导数", mastery: 0.7, evidence: 0, mastery_source: "stored" }],
    wrong_total: 0,
    personalization: [],
    next_review: null,
    next_objective: { kind: "due_review", concept: "极限" },
  });

  renderPage();

  expect(await screen.findByText(/现在该复习「极限」/)).toBeTruthy();
  expect(screen.getByText("掌握度 0.5（1 次作答记录）")).toBeTruthy();
  expect(screen.getByText("掌握度 0.7（早期估分，暂无练习记录）")).toBeTruthy();
});

it("renders weak prerequisite pills and hands off clicked prerequisite to /practice", async () => {
  vi.mocked(api.reviewQueue).mockResolvedValue({
    due_concepts: [{
      concept: "Dijkstra",
      status: "needs_review",
      question_ids: [1],
      weak_prerequisites: [{
        concept_id: "c0",
        concept: "图基础",
        depth: 1,
        status: "needs_review",
        mastery: 0.2,
        evidence: 1,
      }],
    }],
    wrong_answers: [],
    weaknesses: [],
    wrong_total: 0,
    personalization: [],
    next_review: null,
  });

  render(
    <MemoryRouter initialEntries={["/review"]}>
      <Routes>
        <Route path="/practice" element={<div>Practice Page</div>} />
        <Route path="*" element={<ReviewPage />} />
      </Routes>
    </MemoryRouter>,
  );

  expect(await screen.findByText("可能卡在前置：")).toBeTruthy();
  fireEvent.click(screen.getByRole("button", { name: "图基础（需复习）" }));
  expect(useHandoffStore.getState().practiceTopic).toBe("图基础");
  expect(screen.getByText("Practice Page")).toBeTruthy();
});

it("handles web_consent_required without starting an empty practice and supports batch review", async () => {
  vi.mocked(api.reviewQueue).mockResolvedValue({
    due_concepts: [
      { concept: "稀缺知识点", status: "learning", question_ids: [], last_attempt_id: null },
      { concept: "已有题概念", status: "learning", question_ids: [101, 102], last_attempt_id: null },
    ],
    wrong_answers: [],
    weaknesses: [],
    wrong_total: 0,
    personalization: [],
    next_review: null,
  });
  vi.mocked(api.generateQuestions).mockResolvedValue({
    status: "web_consent_required",
    reason: "当前本地资料不足以生成复习题。",
  } as never);
  vi.mocked(api.startPractice).mockResolvedValue({ practice_session_id: 77 } as never);

  renderPage();
  const buttons = await screen.findAllByRole("button", { name: /^开始复习/ });
  fireEvent.click(buttons[0]); // 稀缺知识点 row button

  expect(await screen.findByText("当前本地资料不足以生成复习题。")).toBeInTheDocument();
  expect(api.startPractice).not.toHaveBeenCalled();

  fireEvent.click(screen.getByRole("button", { name: "一键开始今日复习" }));
  await waitFor(() => expect(api.startPractice).toHaveBeenCalledWith(undefined, [101, 102], "review"));
});
