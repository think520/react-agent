import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { api, streamChat } from "../lib/api";
import type { PracticeSession } from "../types";
import { PracticePage } from "./PracticePage";

const hoisted = vi.hoisted(() => ({
  ctx: {} as Record<string, unknown>,
  navigate: vi.fn(),
  streamChat: vi.fn(),
  /** W1 E5 用例需要"没有练习 id"的创建视图，其余用例固定 7。 */
  practiceId: "7",
}));

vi.mock("react-router-dom", async (importOriginal) => {
  const actual = await importOriginal<typeof import("react-router-dom")>();
  return {
    ...actual,
    useNavigate: () => hoisted.navigate,
    useOutletContext: () => hoisted.ctx,
    useParams: () => ({ practiceSessionId: hoisted.practiceId }),
  };
});

vi.mock("../lib/motion", () => ({ prefersReducedMotion: true }));

vi.mock("../lib/api", async (importOriginal) => {
  const actual = await importOriginal<typeof import("../lib/api")>();
  return {
    ...actual,
    streamChat: hoisted.streamChat,
    api: {
      ...actual.api,
      practice: vi.fn(),
      activePractice: vi.fn().mockResolvedValue({ sessions: [] }),
      generateSessionTitle: vi.fn(),
      generateQuestions: vi.fn(),
      startPractice: vi.fn(),
      streamQuestionPipeline: vi.fn(),
    },
  };
});

const session: PracticeSession = {
  practice_session_id: 7,
  status: "active",
  origin: "practice",
  questions: [{
    id: 11,
    type: "short_answer",
    type_label: "简答题",
    question: "什么是 RAG？",
    options: [],
    concepts: ["RAG"],
  }],
  attempts: [],
  progress: { answered: 0, total: 1, correct: 0, current_index: 0, completed: false },
};

beforeEach(() => {
  hoisted.ctx = {
    activeLibrary: { library_id: "library-a" },
    refreshSessions: vi.fn().mockResolvedValue(undefined),
    selectedDocumentIds: ["doc-1"],
    selectedDocuments: [],
  };
  vi.mocked(api.practice).mockResolvedValue(session);
  vi.mocked(api.generateSessionTitle).mockResolvedValue({} as never);
  vi.mocked(streamChat).mockImplementation(async (...args) => {
    const onEvent = args[4];
    onEvent({ event: "run_started", data: { run_id: "run-1", chat_session_id: "tutor-session-1" } });
    onEvent({ event: "run_completed", data: { chat_session_id: "tutor-session-1", termination_reason: "final_answer" } });
  });
});

afterEach(() => {
  cleanup();
  vi.clearAllMocks();
});

describe("PracticePage AI tutor", () => {
  it("reuses the same chat session for follow-up questions on one quiz question", async () => {
    render(<PracticePage />);
    await screen.findByText("什么是 RAG？");
    fireEvent.click(screen.getByRole("button", { name: "问 AI" }));

    fireEvent.click(screen.getByRole("button", { name: "发送" }));
    await waitFor(() => expect(streamChat).toHaveBeenCalledTimes(1));
    expect(vi.mocked(streamChat).mock.calls[0][1]).toBeUndefined();
    expect(screen.getByLabelText("向 AI 追问当前题目")).toHaveValue("");

    fireEvent.change(screen.getByLabelText("向 AI 追问当前题目"), { target: { value: "能再解释一下第一步吗？" } });
    fireEvent.click(screen.getByRole("button", { name: "发送" }));
    await waitFor(() => expect(streamChat).toHaveBeenCalledTimes(2));
    expect(vi.mocked(streamChat).mock.calls[1][1]).toBe("tutor-session-1");
  });
});

// R11/F10（2026-09-28 审查）：辅导会话关联原来只存在组件 ref 里，重新挂载就没了。
beforeEach(() => {
  window.sessionStorage.clear();
  hoisted.practiceId = "7";
});

it("R11: reuses tutor session after remounting the same practice", async () => {
  const view = render(<PracticePage />);
  await screen.findByText("什么是 RAG？");
  fireEvent.click(screen.getByRole("button", { name: "问 AI" }));
  fireEvent.click(screen.getByRole("button", { name: "发送" }));
  await waitFor(() => expect(streamChat).toHaveBeenCalledTimes(1));

  view.unmount();
  render(<PracticePage />);
  await screen.findByText("什么是 RAG？");
  fireEvent.click(screen.getByRole("button", { name: "问 AI" }));
  fireEvent.click(screen.getByRole("button", { name: "发送" }));
  await waitFor(() => expect(streamChat).toHaveBeenCalledTimes(2));

  expect(vi.mocked(streamChat).mock.calls[1][1]).toBe("tutor-session-1");
});

it("restores a short-answer draft after leaving and reopening a practice", async () => {
  const view = render(<PracticePage />);
  const answer = await screen.findByPlaceholderText("用自己的话写下答案。可以不完整，Bobodan 会指出缺少的部分。");
  fireEvent.change(answer, { target: { value: "检索相关资料后再生成回答" } });
  expect(answer).toHaveValue("检索相关资料后再生成回答");
  expect(window.sessionStorage.getItem("bobodan:practice-draft:library-a:7:11")).toBe("检索相关资料后再生成回答");
  view.unmount();

  render(<PracticePage />);
  const restored = await screen.findByPlaceholderText("用自己的话写下答案。可以不完整，Bobodan 会指出缺少的部分。");
  expect(restored).toHaveValue("检索相关资料后再生成回答");
});

it("isolates tutor sessions for identical practice and question IDs in different libraries", async () => {
  const view = render(<PracticePage />);
  await screen.findByText("什么是 RAG？");
  fireEvent.click(screen.getByRole("button", { name: "问 AI" }));
  fireEvent.click(screen.getByRole("button", { name: "发送" }));
  await waitFor(() => expect(streamChat).toHaveBeenCalledTimes(1));
  view.unmount();

  hoisted.ctx.activeLibrary = { library_id: "library-b" };
  const other = render(<PracticePage />);
  await screen.findByText("什么是 RAG？");
  fireEvent.click(screen.getByRole("button", { name: "问 AI" }));
  fireEvent.click(screen.getByRole("button", { name: "发送" }));
  await waitFor(() => expect(streamChat).toHaveBeenCalledTimes(2));
  expect(vi.mocked(streamChat).mock.calls[1][1]).toBeUndefined();
  other.unmount();

  hoisted.ctx.activeLibrary = { library_id: "library-a" };
  render(<PracticePage />);
  await screen.findByText("什么是 RAG？");
  fireEvent.click(screen.getByRole("button", { name: "问 AI" }));
  fireEvent.click(screen.getByRole("button", { name: "发送" }));
  await waitFor(() => expect(streamChat).toHaveBeenCalledTimes(3));
  expect(vi.mocked(streamChat).mock.calls[2][1]).toBe("tutor-session-1");
});

// W1 E15：小结不能与事实相反 —— partial 不进错题本，就不能说"错题已加入复习队列"。
it("只有 partial 的一轮，小结不说'错题已入队'", async () => {
  vi.mocked(api.practice).mockResolvedValue({
    ...session,
    status: "completed",
    attempts: [{
      question_id: 11, user_answer: "大概是 RAG", is_correct: false,
      verdict: "partial", feedback: "基本正确。",
    }],
    progress: { answered: 1, total: 1, correct: 0, partial: 1, wrong: 0, current_index: 1, completed: true },
  } as never);

  render(<PracticePage />);

  expect(await screen.findByText(/另有 1 题基本正确/)).toBeTruthy();
  expect(screen.getByText(/没有进错题本/)).toBeTruthy();
  expect(screen.queryByText(/错题和薄弱点已经加入复习队列/)).toBeNull();
});

it("真的答错时才说错题已入队", async () => {
  vi.mocked(api.practice).mockResolvedValue({
    ...session,
    status: "completed",
    attempts: [{
      question_id: 11, user_answer: "不知道", is_correct: false,
      verdict: "incorrect", feedback: "参考答案：…",
    }],
    progress: { answered: 1, total: 1, correct: 0, partial: 0, wrong: 1, current_index: 1, completed: true },
  } as never);

  render(<PracticePage />);

  expect(await screen.findByText(/错题和薄弱点已经加入复习队列/)).toBeTruthy();
});

// W1 E14：练习辅导会话要声明自己的类别，否则它会作为普通聊天出现在主会话列表里。
it("辅导对话声明 sessionKind=practice", async () => {
  render(<PracticePage />);
  await screen.findByText("什么是 RAG？");
  fireEvent.click(screen.getByRole("button", { name: "问 AI" }));
  fireEvent.click(screen.getByRole("button", { name: "发送" }));
  await waitFor(() => expect(streamChat).toHaveBeenCalledTimes(1));

  const prefs = vi.mocked(streamChat).mock.calls[0][3] as { sessionKind?: string };
  expect(prefs.sessionKind).toBe("practice");
});

// 开关本身的视觉状态要跟着 aria-checked 走，否则点击后看起来"没反应"。
it("逐题生成：开关有可见的开启状态", async () => {
  hoisted.practiceId = "";
  render(<PracticePage />);
  const button = await screen.findByLabelText(/逐题生成/);
  const toggle = () => button.querySelector(".setting-toggle")!;
  expect(toggle().className).toBe("setting-toggle");
  fireEvent.click(button);
  expect(toggle().className).toBe("setting-toggle on");
});

// W1 E5 第二批：勾选逐题生成后走 SSE 管线，**边出边显示**；出完才开练习。
it("逐题生成：边出边显示，出完再开练习", async () => {
  hoisted.practiceId = "";  // 没有练习 id → 渲染"开始一轮练习"创建视图
  let emit: ((event: unknown) => void) | null = null;
  vi.mocked(api.streamQuestionPipeline).mockImplementation(((_body: unknown, onEvent: (event: unknown) => void) => {
    emit = onEvent;
    return new Promise<void>(() => {});
  }) as never);
  vi.mocked(api.startPractice).mockResolvedValue({ practice_session_id: 12 } as never);

  render(<PracticePage />);
  fireEvent.change(await screen.findByLabelText(/想练习什么/), { target: { value: "极限" } });
  fireEvent.click(screen.getByLabelText(/逐题生成/));
  fireEvent.submit(document.querySelector("form.practice-create")!);

  await waitFor(() => expect(api.streamQuestionPipeline).toHaveBeenCalled());
  const [payload] = vi.mocked(api.streamQuestionPipeline).mock.calls[0] as unknown as [{ topic: string }];
  expect(payload.topic).toBe("极限");

  await act(async () => {
    emit?.({
      event: "quiz_question_emitted", index: 0, total: 2, question_id: 11,
      question: { id: 11, question: "第一题", type: "single_choice", options: ["A. 甲", "B. 乙"], difficulty: "hard" },
    });
  });
  expect(await screen.findByText("第一题")).toBeTruthy();
  expect(screen.getByText(/已就绪 1 道/)).toBeTruthy();
  // W1 E5：实时列表是**可读卡片**（题型 + 难度 + 选项），不是只列一行题干。
  expect(screen.getByText("单选题")).toBeTruthy();
  expect(screen.getByText("较难难度")).toBeTruthy();
  expect(screen.getByText("A. 甲")).toBeTruthy();
  expect(screen.getByText("B. 乙")).toBeTruthy();

  await act(async () => {
    emit?.({ event: "pipeline_done", question_ids: [11, 12], total: 2 });
  });
  await waitFor(() => expect(api.startPractice).toHaveBeenCalledWith(undefined, [11, 12], "practice"));
});

it("支持按课程或文件夹筛选出题范围", async () => {
  hoisted.practiceId = "";
  hoisted.ctx = {
    ...hoisted.ctx,
    selectedDocumentIds: [],
    selectedDocuments: [],
    documents: [
      {
        document_id: "doc-algo-1",
        title: "Dijkstra 最短路",
        source: "algo/dijkstra.md",
        relative_path: "algo/dijkstra.md",
        course: "数据结构",
        chunk_count: 5,
      },
      {
        document_id: "doc-algo-2",
        title: "动态规划基础",
        source: "algo/dp.md",
        relative_path: "algo/dp.md",
        course: "数据结构",
        chunk_count: 4,
      },
      {
        document_id: "doc-ml-1",
        title: "Transformer 结构",
        source: "ml/transformer.md",
        relative_path: "ml/transformer.md",
        chunk_count: 6,
      },
    ],
  };
  vi.mocked(api.activePractice).mockResolvedValue({ sessions: [] } as never);
  vi.mocked(api.generateQuestions).mockResolvedValue({ question_ids: [91, 92] } as never);
  vi.mocked(api.startPractice).mockResolvedValue({ practice_session_id: 21 } as never);

  render(<PracticePage />);

  const scopeButton = await screen.findByLabelText("按课程或文件夹筛选出题范围");
  fireEvent.click(scopeButton);
  fireEvent.click(await screen.findByRole("option", { name: /数据结构（2 份）/ }));

  expect(screen.getByText(/已选范围：数据结构（2 份资料）/)).toBeTruthy();

  fireEvent.submit(document.querySelector("form.practice-create")!);
  await waitFor(() => expect(api.generateQuestions).toHaveBeenCalled());
  expect(vi.mocked(api.generateQuestions).mock.calls[0][1]).toBe("数据结构");
  expect(vi.mocked(api.generateQuestions).mock.calls[0][2]).toEqual(["doc-algo-1", "doc-algo-2"]);
  await waitFor(() => expect(api.startPractice).toHaveBeenCalledWith("数据结构", [91, 92], "practice", []));
});
