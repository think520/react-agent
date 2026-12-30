import { expect, test } from "@playwright/test";

import { settingsPayload } from "./fixtures/mockApi";

test.beforeEach(async ({ page }) => {
  await page.route("**/api/health", (route) => route.fulfill({ contentType: "application/json", body: JSON.stringify({ ok: true }) }));
  await page.route("**/api/kb/documents?collection=all", (route) => route.fulfill({ contentType: "application/json", body: JSON.stringify({ documents: [] }) }));
  await page.route("**/api/kb/wiki/coverage", (route) => route.fulfill({ contentType: "application/json", body: JSON.stringify({ documents: [], counts: { uncovered: 0, partial: 0, covered: 0, stale: 0 } }) }));
  await page.route("**/api/libraries", (route) => route.fulfill({
    contentType: "application/json",
    body: JSON.stringify({
      active_library_id: "library-1",
      libraries: [{ library_id: "library-1", name: "测试资料库", created_at: "", last_opened_at: "", active: true, available: true }],
    }),
  }));
});



test("first upload creates a portable library before indexing the file", async ({ page }) => {
  await page.addInitScript(() => localStorage.setItem("bobodan:onboarding:v1", "complete"));
  let created = false;
  let importLibraryHeader = "";
  const library = { library_id: "new-library", name: "算法资料", created_at: "", last_opened_at: "", active: true, available: true };
  await page.route("**/api/libraries", async (route) => {
    if (route.request().method() === "POST") {
      created = true;
      await route.fulfill({ contentType: "application/json", body: JSON.stringify(library) });
    } else {
      await route.fulfill({ contentType: "application/json", body: JSON.stringify({ active_library_id: created ? library.library_id : null, libraries: created ? [library] : [] }) });
    }
  });
  await page.route("**/api/settings", (route) => route.fulfill({ contentType: "application/json", body: JSON.stringify(settingsPayload({ workspace_name: "Bobodan", providers: [] })) }));
  await page.route("**/api/chat/sessions", (route) => route.fulfill({ contentType: "application/json", body: JSON.stringify({ sessions: [] }) }));
  await page.route("**/api/kb/documents?collection=material", (route) => route.fulfill({ contentType: "application/json", body: JSON.stringify({ documents: [] }) }));
  await page.route("**/api/learning/review-queue", (route) => route.fulfill({ contentType: "application/json", body: JSON.stringify({ due_concepts: [], wrong_answers: [], weaknesses: [] }) }));
  // E8 起导入走「POST /api/kb/imports + 轮询 /api/kb/imports/{id}」的可观察运行，
  // 旧用例只 mock 了同步端点 /api/kb/import，于是请求漏到真实后端并报
  // 「Unknown or unregistered Bobodan library」（2026-11-02 修复：这是挂在 HEAD 上的红）。
  await page.route("**/api/kb/imports", (route) => {
    importLibraryHeader = route.request().headers()["x-bobodan-library-id"] || "";
    return route.fulfill({ contentType: "application/json", body: JSON.stringify({ ok: true, import_id: "imp-1" }) });
  });
  await page.route("**/api/kb/imports/imp-1", (route) => route.fulfill({
    contentType: "application/json",
    body: JSON.stringify({
      import_id: "imp-1",
      status: "completed",
      phase: "done",
      files_total: 1,
      files_done: 1,
      current: "",
      sources_total: 0,
      sources_done: 0,
      error: "",
      result: { imported: ["lesson.md"], rejected: [], library_sync: {} },
    }),
  }));

  await page.goto("/chat");
  const fileChooserPromise = page.waitForEvent("filechooser");
  await page.getByRole("button", { name: "导入资料" }).click();
  const fileChooser = await fileChooserPromise;
  await fileChooser.setFiles({ name: "lesson.md", mimeType: "text/markdown", buffer: Buffer.from("# Lesson") });
  await expect(page.getByRole("heading", { name: "准备导入 1 份资料" })).toBeVisible();
  await page.getByLabel("资料库名称").fill("算法资料");
  await page.getByLabel("保存到这个目录").fill("D:\\Learning");

  // DESIGN.md §5 floors: the setup dialog is form chrome, not fine print
  // (2026-09-14 Library·Reader batch).
  const thin = await page.locator(".library-setup-dialog").evaluate((root) => {
    const out: string[] = [];
    root.querySelectorAll("*").forEach((el) => {
      const own = Array.from(el.childNodes)
        .filter((node) => node.nodeType === 3)
        .map((node) => (node.textContent || "").trim())
        .join("");
      if (!own) return;
      const size = parseFloat(getComputedStyle(el).fontSize);
      if (size < 12) out.push(`${el.tagName.toLowerCase()}.${el.className} = ${size}px`);
    });
    return out;
  });
  expect(thin).toEqual([]);

  await page.getByRole("button", { name: "创建并继续导入" }).click();
  await expect(page.getByText("已接收 1 份文件。")).toBeVisible();
  await expect(page).toHaveURL(/\/library/);
  expect(importLibraryHeader).toBe("new-library");
});

test("the chapter outline opens from the toolbar, never from hovering the right edge", async ({ page }) => {
  // 2026-09-24 用户反馈："右边滑动条一放到右边就弹出章节，我想用弹窗快速翻阅都不行。"
  // 根因：右边缘有一条 64px 悬停带，而滚动条只有 8px、正好压在它下面。
  // 现在悬停触发整个删掉，只有工具条「目录」按钮 / ] 热键能打开它。
  await page.addInitScript(() => localStorage.setItem("bobodan:onboarding:v1", "complete"));
  const document = {
    document_id: "doc-1", source: "course/lesson.md", kind: "course_document", title: "第一课",
    collection: "material", content_role: "content", chunk_count: 2,
  };
  await page.route("**/api/settings", (route) => route.fulfill({ contentType: "application/json", body: JSON.stringify(settingsPayload({ workspace_name: "Bobodan" })) }));
  await page.route("**/api/libraries", (route) => route.fulfill({ contentType: "application/json", body: JSON.stringify({ active_library_id: "library-1", libraries: [{ library_id: "library-1", name: "测试资料库", created_at: "", last_opened_at: "", active: true, available: true }] }) }));
  await page.route("**/api/chat/sessions", (route) => route.fulfill({ contentType: "application/json", body: JSON.stringify({ sessions: [] }) }));
  await page.route("**/api/learning/review-queue", (route) => route.fulfill({ contentType: "application/json", body: JSON.stringify({ due_concepts: [], wrong_answers: [], weaknesses: [] }) }));
  await page.route("**/api/kb/documents?collection=material", (route) => route.fulfill({ contentType: "application/json", body: JSON.stringify({ documents: [document] }) }));
  await page.route("**/api/kb/documents/doc-1", (route) => route.fulfill({ contentType: "application/json", body: JSON.stringify({ document, sections: [
    { chunk_id: "c1", heading: "第一节 概念", text: "正文。" },
    { chunk_id: "c2", heading: "第二节 推导", text: "更多正文。" },
  ] }) }));
  await page.route("**/api/memory/knowledge/by-document/doc-1", (route) => route.fulfill({ contentType: "application/json", body: JSON.stringify({ items: [] }) }));
  await page.route("**/api/memory/reading-progress/doc-1", (route) => route.fulfill({ contentType: "application/json", body: JSON.stringify({ progress: { document_id: "doc-1", progress: 0 } }) }));
  await page.route("**/api/graph/extractions", (route) => route.fulfill({ contentType: "application/json", body: JSON.stringify({ documents: {} }) }));

  await page.goto("/library/read/doc-1");
  await expect(page.getByRole("heading", { name: "第一课" })).toBeVisible();
  await expect(page.locator(".chapter-rail")).toHaveCount(0);
  await expect(page.locator(".chapter-rail-zone")).toHaveCount(0); // 悬停带已经不存在

  // 把鼠标扫到最右边（曾经一碰就弹目录的地方）：必须什么都不发生，滚动条才是可用的。
  const viewport = page.viewportSize()!;
  await page.mouse.move(viewport.width - 6, 220);
  await page.mouse.move(viewport.width - 2, 260);
  await page.waitForTimeout(400);
  await expect(page.locator(".chapter-rail")).toHaveCount(0);

  // 工具条「目录」按钮能打开，X 能关；] 再开、Esc 关。
  await page.getByRole("button", { name: "目录" }).click();
  await expect(page.locator(".chapter-rail")).toBeVisible();
  await expect(page.getByRole("button", { name: "第一节 概念" })).toBeVisible();
  await page.getByRole("button", { name: "关闭目录" }).click();
  await expect(page.locator(".chapter-rail")).toHaveCount(0);

  await page.keyboard.press("]");
  await expect(page.locator(".chapter-rail")).toBeVisible();
  await page.keyboard.press("Escape");
  await expect(page.locator(".chapter-rail")).toHaveCount(0);
});





test("review reuses historical questions without regenerating them", async ({ page }) => {
  await page.addInitScript(() => {
    localStorage.setItem("bobodan:onboarding:v1", "complete");
    localStorage.setItem("bobodan:scope:documents", JSON.stringify(["unrelated-doc"]));
  });
  let generationCalled = false;
  let sessionBody: Record<string, unknown> = {};
  await page.route("**/api/settings", (route) => route.fulfill({ contentType: "application/json", body: JSON.stringify(settingsPayload()) }));
  await page.route("**/api/chat/sessions", (route) => route.fulfill({ contentType: "application/json", body: JSON.stringify({ sessions: [] }) }));
  await page.route("**/api/kb/documents?collection=material", (route) => route.fulfill({ contentType: "application/json", body: JSON.stringify({ documents: [] }) }));
  await page.route("**/api/learning/review-queue", (route) => route.fulfill({ contentType: "application/json", body: JSON.stringify({ due_concepts: [{ concept: "RAG效果影响因素", status: "learning", question_ids: [5] }], wrong_answers: [], weaknesses: [] }) }));
  await page.route("**/api/quiz/questions", (route) => {
    generationCalled = true;
    return route.fulfill({ status: 500, contentType: "application/json", body: JSON.stringify({ error: { message: "不应重新生成" } }) });
  });
  await page.route("**/api/quiz/sessions", async (route) => {
    sessionBody = route.request().postDataJSON();
    await route.fulfill({ contentType: "application/json", body: JSON.stringify({ practice_session_id: 12, question_ids: [5], questions: [] }) });
  });
  await page.route("**/api/quiz/sessions/12", (route) => route.fulfill({ contentType: "application/json", body: JSON.stringify({ practice_session_id: 12, status: "active", questions: [], attempts: [], progress: { answered: 0, total: 0, correct: 0, current_index: 0, completed: true } }) }));

  await page.goto("/review");
  await page.getByRole("button", { name: /开始复习/ }).click();
  await expect(page).toHaveURL(/\/practice\/12/);
  expect(generationCalled).toBe(false);
  expect(sessionBody.question_ids).toEqual([5]);
});





test("confirmed web research keeps source selection explicit and traceable", async ({ page }) => {
  await page.addInitScript(() => localStorage.setItem("bobodan:onboarding:v1", "complete"));
  await page.route("**/api/settings", (route) => route.fulfill({ contentType: "application/json", body: JSON.stringify(settingsPayload()) }));
  await page.route("**/api/chat/sessions", (route) => route.fulfill({ contentType: "application/json", body: JSON.stringify({ sessions: [] }) }));
  await page.route("**/api/kb/documents?collection=material", (route) => route.fulfill({ contentType: "application/json", body: JSON.stringify({ documents: [] }) }));
  await page.route("**/api/learning/review-queue", (route) => route.fulfill({ contentType: "application/json", body: JSON.stringify({ due_concepts: [], wrong_answers: [], weaknesses: [] }) }));

  const candidate = { candidate_id: "candidate-1", title: "Official guide", url: "https://example.com/guide", domain: "example.com", snippet: "Search preview only", published_at: null, rank: 1, provider: "exa", quality_hint: "reference" };
  const candidatesArtifact: any = { type: "web_candidates", artifact_id: "web-candidates-1", search_id: "search-1", status: "ready", query: "RAG 最新资料", provider: "exa", candidates: [candidate] };
  const evidenceArtifact = { type: "web_evidence", artifact_id: "web-evidence-1", research_id: "research-1", status: "ready", failed_source_ids: [], sources: [{ source_type: "web", source_id: "snapshot-1", snapshot_id: "snapshot-1", title: "Official guide", url: "https://example.com/guide", domain: "example.com", accessed_at: "2026-07-14T00:00:00Z", reader: "direct" }] };
  let messages: any[] = [];
  let runBody: Record<string, any> = {};

  await page.route("**/api/chat/web/searches", async (route) => {
    messages = [{ role: "user", content: "RAG 最新资料" }, { role: "assistant", content: "已整理联网候选来源，请选择需要读取的网页。", artifacts: [candidatesArtifact] }];
    await route.fulfill({ contentType: "application/json", body: JSON.stringify({ chat_session_id: "web-session", artifact: candidatesArtifact }) });
  });
  await page.route("**/api/chat/web/searches/search-1/select", async (route) => {
    candidatesArtifact.status = "used";
    messages.push({ role: "assistant", content: "选中的网页证据已经准备好，可以继续回答。", artifacts: [evidenceArtifact] });
    await route.fulfill({ contentType: "application/json", body: JSON.stringify({ chat_session_id: "web-session", artifact: evidenceArtifact }) });
  });
  await page.route("**/api/chat/web/sources/snapshot-1", (route) => route.fulfill({ contentType: "application/json", body: JSON.stringify({ source: { id: "snapshot-1", final_url: "https://example.com/guide", title: "Official guide", domain: "example.com", excerpt: "当时保存的可核实引用片段。", accessed_at: "2026-07-14T00:00:00Z", reader: "direct" } }) }));
  await page.route("**/api/chat/sessions/web-session", (route) => route.fulfill({ contentType: "application/json", body: JSON.stringify({ chat_session_id: "web-session", name: "网页研究", name_source: "fallback", created_at: "", last_active: "", message_count: messages.length, provider_name: "deepseek", messages }) }));
  await page.route("**/api/chat/runs", async (route) => {
    runBody = route.request().postDataJSON();
    await route.fulfill({ status: 200, headers: { "Content-Type": "text/event-stream; charset=utf-8" }, body: `event: run_started\ndata: {"run_id":"web-run","chat_session_id":"web-session"}\n\nevent: citation\ndata: {"attribution":{"kind":"web","sources":[{"source_type":"web","source_id":"snapshot-1","snapshot_id":"snapshot-1","title":"Official guide","url":"https://example.com/guide","domain":"example.com","accessed_at":"2026-07-14T00:00:00Z","reader":"direct"}]}}\n\nevent: message_delta\ndata: {"content":"这是基于已选网页证据的回答。"}\n\nevent: run_completed\ndata: {"chat_session_id":"web-session","termination_reason":"final_answer"}\n\n` });
  });
  await page.route("**/api/chat/sessions/web-session/title", (route) => route.fulfill({ contentType: "application/json", body: JSON.stringify({ name: "网页研究", name_source: "ai" }) }));

  await page.goto("/chat");
  await page.getByRole("button", { name: "本轮联网搜索" }).click();
  await page.getByLabel("消息").fill("RAG 最新资料");
  await page.getByRole("button", { name: "发送" }).click();
  await expect(page.getByRole("checkbox", { name: /Official guide/ })).not.toBeChecked();
  await page.getByRole("checkbox", { name: /Official guide/ }).check();
  await page.getByRole("button", { name: "使用选中来源" }).click();
  await expect(page.getByText("这是基于已选网页证据的回答。")).toBeVisible();
  expect(runBody.web_research_id).toBe("research-1");
  await expect(page.locator(".source-chip.web")).toContainText("网页来源");
  await page.locator(".source-chip.web").click();
  await expect(page.getByText("当时保存的可核实引用片段。" )).toBeVisible();
});

test("slash palette exposes commands and local skills", async ({ page }) => {
  await page.addInitScript(() => localStorage.setItem("bobodan:onboarding:v1", "complete"));
  const skills = [{ name: "study-loop", description: "推进每日学习闭环。", enabled: true, source: "built-in", capabilities: ["学习对话"] }, { name: "exam-prep", description: "围绕薄弱点集中复习。", enabled: true, source: "built-in", capabilities: ["学习对话"] }];
  const skillSettings = settingsPayload({ skills });
  skillSettings.preferences.skills.enabled_names = skills.map((skill) => skill.name);
  await page.route("**/api/settings", (route) => route.fulfill({ contentType: "application/json", body: JSON.stringify(skillSettings) }));
  await page.route("**/api/chat/sessions", (route) => route.fulfill({ contentType: "application/json", body: JSON.stringify({ sessions: [] }) }));
  await page.route("**/api/kb/documents?collection=material", (route) => route.fulfill({ contentType: "application/json", body: JSON.stringify({ documents: [] }) }));
  await page.route("**/api/learning/review-queue", (route) => route.fulfill({ contentType: "application/json", body: JSON.stringify({ due_concepts: [], wrong_answers: [], weaknesses: [] }) }));
  let requestBody: Record<string, unknown> = {};
  await page.route("**/api/chat/runs", async (route) => {
    requestBody = route.request().postDataJSON();
    await route.fulfill({ status: 200, headers: { "Content-Type": "text/event-stream; charset=utf-8" }, body: `event: run_started\ndata: {"run_id":"skill-run","chat_session_id":"skill-session"}\n\nevent: message_delta\ndata: {"content":"已按学习闭环整理。"}\n\nevent: run_completed\ndata: {"chat_session_id":"skill-session","termination_reason":"final_answer"}\n\n` });
  });
  await page.route("**/api/chat/sessions/skill-session", (route) => route.fulfill({ contentType: "application/json", body: JSON.stringify({ chat_session_id: "skill-session", name: "学习闭环", name_source: "ai", created_at: "2026-07-11T10:00:00", last_active: "2026-07-11T10:00:00", message_count: 2, messages: [{ role: "user", content: "/skill study-loop 整理今天的学习任务" }, { role: "assistant", content: "已按学习闭环整理。" }] }) }));
  await page.route("**/api/chat/sessions/skill-session/title", (route) => route.fulfill({ contentType: "application/json", body: JSON.stringify({ name: "学习闭环", name_source: "ai" }) }));

  await page.goto("/chat");
  const composer = page.getByRole("textbox", { name: "消息" });
  await composer.fill("/");
  await expect(page.getByRole("listbox", { name: "命令与技能" })).toBeVisible();
  expect(await composer.evaluate((element) => element.getBoundingClientRect().bottom < window.innerHeight - 55)).toBe(true);
  await expect(page.getByRole("option", { name: /^\/review 查看今日复习/ })).toBeVisible();
  await composer.fill("/skill");
  await expect(page.getByRole("option", { name: /study-loop/ })).toBeVisible();
  await composer.press("ArrowDown");
  await composer.press("Enter");
  await expect(composer).toHaveValue(/\/skill (study-loop|exam-prep) /);
  const selectedSkill = await composer.inputValue();
  await composer.fill(`${selectedSkill}整理今天的学习任务`);
  await composer.press("Enter");
  await expect(page.getByText("已按学习闭环整理。")).toBeVisible();
  expect(String(requestBody.message)).toContain("/skill ");
  const activeComposer = page.getByRole("textbox", { name: "消息" });
  await activeComposer.fill("/review");
  await page.getByRole("option", { name: /^\/review 查看今日复习/ }).click();
  await activeComposer.press("Enter");
  await expect(page).toHaveURL(/\/review/);
});

test("chat answer becomes practice and returns to review", async ({ page }) => {
  await page.addInitScript(() => localStorage.setItem("bobodan:onboarding:v1", "complete"));
  const question = { id: 41, type: "single_choice", type_label: "单选", question: "Dijkstra 使用哪种策略？", options: ["A. 分治", "B. 贪心", "C. 回溯", "D. 穷举"], concepts: ["Dijkstra"], difficulty: "easy", attribution: { kind: "local", sources: [] } };
  let completed = false;
  await page.route("**/api/settings", (route) => route.fulfill({ contentType: "application/json", body: JSON.stringify(settingsPayload()) }));
  await page.route("**/api/kb/documents?collection=material", (route) => route.fulfill({ contentType: "application/json", body: JSON.stringify({ documents: [] }) }));
  await page.route("**/api/chat/sessions", (route) => route.fulfill({ contentType: "application/json", body: JSON.stringify({ sessions: [{ chat_session_id: "demo", name: "Dijkstra", name_source: "ai", created_at: "2026-07-11T10:00:00", last_active: "2026-07-11T10:00:00", message_count: 2 }] }) }));
  await page.route("**/api/chat/sessions/demo", (route) => route.fulfill({ contentType: "application/json", body: JSON.stringify({ chat_session_id: "demo", name: "Dijkstra", name_source: "ai", created_at: "2026-07-11T10:00:00", last_active: "2026-07-11T10:00:00", message_count: 2, messages: [{ role: "user", content: "Dijkstra 为什么使用贪心？" }, { role: "assistant", content: "因为非负权保证已确定距离不会被推翻。" }] }) }));
  await page.route("**/api/chat/runs", (route) => route.fulfill({
    status: 200,
    headers: { "Content-Type": "text/event-stream; charset=utf-8" },
    body: `event: run_started\ndata: {"run_id":"hint","chat_session_id":"hint-session"}\n\nevent: message_delta\ndata: {"content":"先想一想：当前最短距离确定后，什么条件保证它不会再变小？"}\n\nevent: run_completed\ndata: {"chat_session_id":"hint-session","termination_reason":"final_answer"}\n\n`,
  }));
  await page.route("**/api/chat/sessions/hint-session/title", (route) => route.fulfill({ contentType: "application/json", body: JSON.stringify({ name: "Dijkstra 题目提示", name_source: "ai" }) }));
  await page.route("**/api/quiz/questions", (route) => route.fulfill({ contentType: "application/json", body: JSON.stringify({ question_ids: [41], questions: [question] }) }));
  await page.route("**/api/quiz/sessions", async (route) => {
    if (route.request().method() === "POST") await route.fulfill({ contentType: "application/json", body: JSON.stringify({ practice_session_id: 7, questions: [question] }) });
    else await route.fallback();
  });
  await page.route("**/api/quiz/sessions/active", (route) => route.fulfill({ contentType: "application/json", body: JSON.stringify({ sessions: [] }) }));
  await page.route("**/api/quiz/sessions/7", (route) => route.fulfill({ contentType: "application/json", body: JSON.stringify({ practice_session_id: 7, status: completed ? "completed" : "active", questions: [question], attempts: [], progress: { answered: completed ? 1 : 0, total: 1, correct: completed ? 1 : 0, current_index: 0, completed } }) }));
  await page.route("**/api/quiz/answers", (route) => {
    completed = true;
    return route.fulfill({ contentType: "application/json", body: JSON.stringify({ is_correct: true, feedback: "理解正确", correct_answer: "B", explanation: "每一步选择当前最短距离。", mastery_changes: [], progress: { answered: 1, total: 1, correct: 1, current_index: 0, completed: true }, session_completed: true }) });
  });
  await page.route("**/api/learning/review-queue", (route) => route.fulfill({ contentType: "application/json", body: JSON.stringify({ due_concepts: [{ concept: "Dijkstra" }], wrong_answers: [], weaknesses: [] }) }));

  await page.goto("/chat/demo");
  await page.getByRole("button", { name: /生成 5 道练习/ }).click();
  await expect(page.getByRole("heading", { name: "开始一轮练习" })).toBeVisible();
  await page.getByRole("button", { name: /生成 5 题/ }).click();
  await expect(page).toHaveURL(/\/practice\/7/);
  await page.getByRole("button", { name: "问 AI" }).click();
  await expect(page.getByRole("dialog", { name: "问 Bobodan" })).toBeVisible();
  await page.getByRole("button", { name: "发送" }).click();
  await expect(page.getByText(/先想一想：当前最短距离确定后/)).toBeVisible();
  await expect(page).toHaveURL(/\/practice\/7/);
  await page.getByRole("button", { name: "关闭问 AI" }).click();
  await page.locator(".answer-options label").filter({ hasText: "贪心" }).click();
  await page.getByRole("button", { name: /提交答案/ }).click();
  await expect(page.getByText("答对了")).toBeVisible();
  await page.getByRole("button", { name: /查看小结/ }).click();
  await expect(page.getByText("这一轮练习已完成")).toBeVisible();
  await page.getByRole("button", { name: /查看复习建议/ }).click();
  await expect(page.getByRole("heading", { name: "今天的复习" })).toBeVisible();
  await expect(page.getByRole("heading", { name: "Dijkstra", level: 3 })).toBeVisible();
});

test("chat question generation shows Bobodan process and opens prepared practice", async ({ page }) => {
  await page.addInitScript(() => localStorage.setItem("bobodan:onboarding:v1", "complete"));
  const question = { id: 51, type: "true_false", type_label: "判断", question: "LangChain 是否使用 Runnable 抽象？", options: [], concepts: ["LangChain"], difficulty: "easy", attribution: { kind: "local_extension", sources: [] } };
  const artifact = { type: "practice_ready", artifact_id: "practice-ready-1", status: "ready", topic: "LangChain", question_ids: [51], count: 1, attribution: { kind: "local_extension", sources: [] } };
  await page.route("**/api/settings", (route) => route.fulfill({ contentType: "application/json", body: JSON.stringify(settingsPayload()) }));
  await page.route("**/api/chat/sessions", (route) => route.fulfill({ contentType: "application/json", body: JSON.stringify({ sessions: [] }) }));
  await page.route("**/api/kb/documents?collection=material", (route) => route.fulfill({ contentType: "application/json", body: JSON.stringify({ documents: [] }) }));
  await page.route("**/api/learning/review-queue", (route) => route.fulfill({ contentType: "application/json", body: JSON.stringify({ due_concepts: [], wrong_answers: [], weaknesses: [] }) }));
  await page.route("**/api/chat/runs", (route) => route.fulfill({
    status: 200,
    headers: { "Content-Type": "text/event-stream; charset=utf-8" },
    body: `event: run_started\ndata: {"run_id":"practice-run","chat_session_id":"practice-chat"}\n\nevent: status\ndata: {"phase":"running","message":"正在生成练习题","tool_name":"question_generate"}\n\nevent: chat_artifact\ndata: {"artifact":${JSON.stringify(artifact)}}\n\nevent: message_delta\ndata: {"content":"题目已经准备好，开始练习吧。"}\n\nevent: run_completed\ndata: {"chat_session_id":"practice-chat","termination_reason":"final_answer"}\n\n`,
  }));
  await page.route("**/api/chat/sessions/practice-chat/title", (route) => route.fulfill({ contentType: "application/json", body: JSON.stringify({ name: "LangChain 练习", name_source: "ai" }) }));
  await page.route("**/api/chat/sessions/practice-chat", (route) => route.fulfill({ contentType: "application/json", body: JSON.stringify({ chat_session_id: "practice-chat", name: "LangChain 练习", name_source: "ai", created_at: "", last_active: "", message_count: 2, provider_name: "deepseek", messages: [{ role: "user", content: "帮我生成 LangChain 练习题" }, { role: "assistant", content: "题目已经准备好，开始练习吧。", artifacts: [artifact] }] }) }));
  await page.route("**/api/chat/practice/practice-ready-1/start", (route) => route.fulfill({ contentType: "application/json", body: JSON.stringify({ chat_session_id: "practice-chat", artifact: { ...artifact, status: "started", practice_session_id: 9 }, practice_session_id: 9 }) }));
  await page.route("**/api/quiz/sessions/9", (route) => route.fulfill({ contentType: "application/json", body: JSON.stringify({ practice_session_id: 9, status: "active", questions: [question], attempts: [], progress: { answered: 0, total: 1, correct: 0, current_index: 0, completed: false } }) }));

  await page.goto("/chat");
  await page.getByRole("textbox", { name: "消息" }).fill("帮我生成 LangChain 练习题");
  await page.getByRole("button", { name: "发送" }).click();
  // The process card is transient: a complete SSE fixture can finish before
  // Playwright observes the intermediate writing state. The final artifact
  // and terminal run state are the stable contract covered here.
  await expect(page.getByText("1 道题已经准备好")).toBeVisible();
  await page.getByRole("button", { name: "开始练习" }).click();
  await expect(page).toHaveURL(/\/practice\/9/);
  await expect(page.getByText("LangChain 是否使用 Runnable 抽象？")).toBeVisible();
});

test("true-false practice uses explicit choices and submits a normalized answer", async ({ page }) => {
  await page.addInitScript(() => localStorage.setItem("bobodan:onboarding:v1", "complete"));
  const question = { id: 71, type: "true_false", type_label: "判断", question: "RAG 中资料越多，检索效果一定越好。", options: [], concepts: ["RAG"], difficulty: "medium", attribution: { kind: "local_extension", sources: [] } };
  let submittedAnswer = "";
  await page.route("**/api/settings", (route) => route.fulfill({ contentType: "application/json", body: JSON.stringify(settingsPayload()) }));
  await page.route("**/api/learning/review-queue", (route) => route.fulfill({ contentType: "application/json", body: JSON.stringify({ due_concepts: [], wrong_answers: [], weaknesses: [] }) }));
  await page.route("**/api/quiz/sessions/12", (route) => route.fulfill({ contentType: "application/json", body: JSON.stringify({ practice_session_id: 12, status: "active", questions: [question], attempts: [], progress: { answered: 0, total: 1, correct: 0, current_index: 0, completed: false } }) }));
  await page.route("**/api/quiz/answers", async (route) => {
    submittedAnswer = route.request().postDataJSON().answer;
    await route.fulfill({ contentType: "application/json", body: JSON.stringify({ is_correct: true, feedback: "正确", correct_answer: "false", explanation: "资料质量比数量更重要。", mastery_changes: [], progress: { answered: 1, total: 1, correct: 1, current_index: 0, completed: true }, session_completed: true }) });
  });

  await page.goto("/practice/12");
  await expect(page.getByText("判断题 · 中等难度")).toBeVisible();
  await expect(page.getByRole("radio", { name: /正确/ })).toBeVisible();
  await expect(page.getByRole("radio", { name: /错误/ })).toBeVisible();
  await expect(page.locator(".short-answer")).toHaveCount(0);
  await page.getByText("错误", { exact: true }).click();
  await expect(page.getByRole("radio", { name: /错误/ })).toBeChecked();
  await page.getByRole("button", { name: /提交答案/ }).click();
  expect(submittedAnswer).toBe("false");

  // DESIGN.md §5: the verdict, the feedback and the reference answer are text
  // the learner actually reads, so none of them may be light and thin small
  // print (2026-09-14 Practice/Review batch).
  await expect(page.locator(".answer-feedback")).toBeVisible();
  const graded = await page.locator(".answer-feedback").evaluate((box) => ({
    label: parseFloat(getComputedStyle(box.querySelector("strong")!).fontSize),
    body: parseFloat(getComputedStyle(box.querySelector("p")!).fontSize),
    answer: parseFloat(getComputedStyle(box.querySelector("small")!).fontSize),
  }));
  expect(graded.label).toBeGreaterThanOrEqual(15);
  expect(graded.body).toBeGreaterThanOrEqual(16);
  expect(graded.answer).toBeGreaterThanOrEqual(13);
});

test("reduced motion preserves toggle state and Skills controls stay readable", async ({ page }, testInfo) => {
  // Mobile device emulation (isMobile + 100dvh full-screen dialog) makes the
  // full-screen settings sheet's lower half un-clickable in the emulator
  // (elementFromPoint returns null inside the layout viewport). The toggle
  // behavior itself is viewport-independent: desktop/narrow run it, the
  // backend PATCH /api/settings/preferences contract covers the write.
  test.skip(testInfo.project.name === "mobile", "mobile emulation cannot click inside the 100dvh settings sheet");
  await page.addInitScript(() => localStorage.setItem("bobodan:onboarding:v1", "complete"));
  const currentSettings: any = settingsPayload({
    skills: [
      { name: "course-learning", description: "Use RAG and knowledge graph tools to answer course-learning questions with sources and related concepts.", source: "built-in", capabilities: ["学习对话", "资料理解"], enabled: true },
      { name: "exam-prep", description: "考前复习和薄弱点训练模式。", source: "built-in", capabilities: ["学习对话", "资料理解"], enabled: true },
    ],
  });
  currentSettings.preferences.appearance.motion = "reduced";
  currentSettings.preferences.skills.enabled_names = ["course-learning", "exam-prep"];
  await page.route("**/api/settings", (route) => route.fulfill({ contentType: "application/json", body: JSON.stringify(currentSettings) }));
  await page.route("**/api/settings/preferences", async (route) => {
    const patch = route.request().postDataJSON().patch;
    for (const [group, values] of Object.entries(patch)) {
      currentSettings.preferences[group] = { ...currentSettings.preferences[group], ...(values as Record<string, unknown>) };
    }
    currentSettings.preferences.revision += 1;
    await route.fulfill({ contentType: "application/json", body: JSON.stringify({ preferences: currentSettings.preferences }) });
  });
  await page.route("**/api/chat/sessions", (route) => route.fulfill({ contentType: "application/json", body: JSON.stringify({ sessions: [] }) }));
  await page.route("**/api/kb/documents?collection=material", (route) => route.fulfill({ contentType: "application/json", body: JSON.stringify({ documents: [] }) }));
  await page.route("**/api/learning/review-queue", (route) => route.fulfill({ contentType: "application/json", body: JSON.stringify({ due_concepts: [], wrong_answers: [], weaknesses: [] }) }));

  await page.goto("/chat?settings=skills");
  const skillsDialog = page.getByRole("dialog", { name: "设置" });
  await expect(skillsDialog.getByText(/能力：学习对话、资料理解/).first()).toBeVisible();
  await expect(skillsDialog.getByRole("switch", { name: "course-learning 技能" })).toHaveAttribute("aria-checked", "true");

  await skillsDialog.getByRole("button", { name: "界面与阅读" }).click();
  const paperToggle = skillsDialog.getByRole("switch", { name: "纸张纹理" });
  await expect(paperToggle).toHaveAttribute("aria-checked", "true");
  expect(await paperToggle.locator("i").evaluate((element) => getComputedStyle(element).transform)).not.toBe("none");
  const motionToggle = skillsDialog.getByRole("switch", { name: "减少动态效果" });
  await motionToggle.click();
  await expect(motionToggle).toHaveAttribute("aria-checked", "false");
});

test("practice asks before web fallback and keeps the topic", async ({ page }) => {
  await page.addInitScript(() => localStorage.setItem("bobodan:onboarding:v1", "complete"));
  const question = { id: 61, type: "true_false", type_label: "判断", question: "LangChain 是 LLM 应用框架吗？", options: [], concepts: ["LangChain"], difficulty: "easy", attribution: { kind: "web", sources: [] } };
  await page.route("**/api/settings", (route) => route.fulfill({ contentType: "application/json", body: JSON.stringify(settingsPayload()) }));
  await page.route("**/api/quiz/sessions/active", (route) => route.fulfill({ contentType: "application/json", body: JSON.stringify({ sessions: [] }) }));
  await page.route("**/api/learning/review-queue", (route) => route.fulfill({ contentType: "application/json", body: JSON.stringify({ due_concepts: [], wrong_answers: [], weaknesses: [] }) }));
  await page.route("**/api/quiz/questions", (route) => {
    const body = route.request().postDataJSON();
    return route.fulfill({ contentType: "application/json", body: JSON.stringify(body.web_confirmed
      ? { status: "ready", question_ids: [61], questions: [question], resolved_query: "LangChain", web_research_id: "research-61" }
      : { status: "web_consent_required", query: "LangChain", suggested_query: "LangChain", reason: "当前资料库中没有足够的相关内容。" }) });
  });
  await page.route("**/api/quiz/sessions", (route) => route.fulfill({ contentType: "application/json", body: JSON.stringify({ practice_session_id: 10, questions: [question] }) }));
  await page.route("**/api/quiz/sessions/10", (route) => route.fulfill({ contentType: "application/json", body: JSON.stringify({ practice_session_id: 10, status: "active", questions: [question], attempts: [], progress: { answered: 0, total: 1, correct: 0, current_index: 0, completed: false } }) }));

  await page.goto("/practice");
  await page.getByLabel("想练习什么？").fill("langchian");
  await page.getByRole("button", { name: "生成 5 题" }).click();
  await expect(page.getByText("本地资料暂时不足")).toBeVisible();
  await expect(page.getByText(/建议按“LangChain”/)).toBeVisible();
  await page.getByRole("button", { name: "联网找资料出题" }).click();
  await expect(page).toHaveURL(/\/practice\/10/);
  await expect(page.getByText(/已将“langchian”按“LangChain”理解/)).toBeVisible();
});

test("answer citations become numbered marks that open the cited chunk", async ({ page }) => {
  await page.addInitScript(() => localStorage.setItem("bobodan:onboarding:v1", "complete"));
  await page.route("**/api/settings", (route) => route.fulfill({ contentType: "application/json", body: JSON.stringify(settingsPayload()) }));
  await page.route("**/api/chat/sessions", (route) => route.fulfill({ contentType: "application/json", body: JSON.stringify({ sessions: [] }) }));
  await page.route("**/api/kb/documents?collection=material", (route) => route.fulfill({ contentType: "application/json", body: JSON.stringify({ documents: [] }) }));
  await page.route("**/api/learning/review-queue", (route) => route.fulfill({ contentType: "application/json", body: JSON.stringify({ due_concepts: [], wrong_answers: [], weaknesses: [] }) }));
  const source = { source_type: "local", source_id: "chunk-7", chunk_id: "chunk-7", document_id: "doc-1", title: "最短路径", heading: "负权边", collection: "material", cite_label: "Sa1b2c3" };
  const citation = JSON.stringify({ attribution: { kind: "local", status: "found", sources: [source] } });
  const answer = JSON.stringify({ content: "Dijkstra 不能处理负权边 [Sa1b2c3]。旧会话里的标签 [S000000] 不可点。", call_role: "finish" });
  await page.route("**/api/chat/runs", (route) => route.fulfill({
    status: 200,
    headers: { "Content-Type": "text/event-stream; charset=utf-8" },
    body: `event: run_started\ndata: {"run_id":"cite-run","chat_session_id":"cite-session"}\n\nevent: citation\ndata: ${citation}\n\nevent: message_delta\ndata: ${answer}\n\nevent: run_completed\ndata: {"chat_session_id":"cite-session","termination_reason":"final_answer"}\n\n`,
  }));
  await page.route("**/api/chat/sessions/cite-session/title", (route) => route.fulfill({ contentType: "application/json", body: JSON.stringify({ name: "引用", name_source: "ai" }) }));
  await page.route("**/api/kb/documents/doc-1", (route) => route.fulfill({
    contentType: "application/json",
    body: JSON.stringify({
      document: { document_id: "doc-1", source: "algo/shortest-path.md", kind: "course_document", title: "最短路径", collection: "material", content_role: "content", chunk_count: 1 },
      sections: [{ chunk_id: "chunk-7", heading: "负权边", text: "Dijkstra 依赖非负边权。" }],
    }),
  }));

  await page.goto("/chat");
  await page.getByLabel("消息").fill("为什么 Dijkstra 不能处理负权边？");
  await page.getByRole("button", { name: "发送" }).click();

  const mark = page.locator(".answer-prose .citation-mark");
  await expect(mark).toHaveCount(1);
  await expect(mark).toHaveText("1");
  await expect(mark).toHaveAttribute("aria-label", "来源 1：最短路径 · 负权边");
  await expect(mark).toHaveAttribute("title", "最短路径 · 负权边（点击右侧分栏查看原文）");
  await mark.click();
  await expect(page.getByText("Dijkstra 依赖非负边权。")).toBeVisible();
  // 查不到的标签不伪造出处：保留原文、不可点。
  await expect(page.locator(".answer-prose")).toContainText("[S000000]");
  await expect(page.locator(".answer-prose")).not.toContainText("[Sa1b2c3]");
  await page.locator(".assistant-message").last().screenshot({ path: "test-results/citation-mark.png" });
});
