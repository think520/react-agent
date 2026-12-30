import { lazy, Suspense, useEffect, type ReactElement } from "react";
import { Navigate, Route, Routes, useLocation } from "react-router-dom";

import { AppShell } from "./components/AppShell";
import { ErrorBoundary } from "./components/ErrorBoundary";
import { LoadingState } from "./components/common";
import { FadeIn } from "./ui";

const ChatPage = lazy(() => import("./pages/ChatPage").then((module) => ({ default: module.ChatPage })));
const KnowledgeMapPage = lazy(() => import("./pages/KnowledgeMapPage").then((module) => ({ default: module.KnowledgeMapPage })));
const LibraryPage = lazy(() => import("./pages/LibraryPage").then((module) => ({ default: module.LibraryPage })));
const ReaderPage = lazy(() => import("./pages/ReaderPage").then((module) => ({ default: module.ReaderPage })));
const NotesPage = lazy(() => import("./pages/NotesPage").then((module) => ({ default: module.NotesPage })));
const PracticePage = lazy(() => import("./pages/PracticePage").then((module) => ({ default: module.PracticePage })));
const QuestionBankPage = lazy(() => import("./pages/QuestionBankPage").then((module) => ({ default: module.QuestionBankPage })));
const ReviewPage = lazy(() => import("./pages/ReviewPage").then((module) => ({ default: module.ReviewPage })));
const ExperienceLessonPage = lazy(() => import("./pages/ExperienceLessonPage").then((module) => ({ default: module.ExperienceLessonPage })));

function page(element: ReactElement) {
  // FE-4: unified lightweight page transition (fade + micro-move), no full-page slide.
  return <ErrorBoundary><FadeIn className="route-fade">{element}</FadeIn></ErrorBoundary>;
}

function IndexRedirect() {
  const { search } = useLocation();
  return <Navigate to={{ pathname: "/chat", search }} replace />;
}

export default function App() {
  useEffect(() => {
    // Prevent Electron / browser from navigating the whole window to file://
    // when a user drops a file or folder outside an explicit drop target.
    const preventFileNavigation = (event: DragEvent) => {
      const types = event.dataTransfer?.types;
      if (!types || types.includes("Files") || types.includes("text/uri-list")) {
        event.preventDefault();
      }
    };
    window.addEventListener("dragover", preventFileNavigation);
    window.addEventListener("drop", preventFileNavigation);
    return () => {
      window.removeEventListener("dragover", preventFileNavigation);
      window.removeEventListener("drop", preventFileNavigation);
    };
  }, []);

  return (
    <ErrorBoundary>
      <Suspense fallback={<LoadingState label="正在打开页面…" />}>
        <Routes>
          <Route element={<AppShell />}>
            <Route index element={<IndexRedirect />} />
            {/* /chat 与 /chat/:id 合并成一条可选参数路由：流式结束写 URL 不再重挂载（否则闪一下像刷新）。 */}
            <Route path="chat/:sessionId?" element={page(<ChatPage />)} />
            <Route path="practice" element={page(<PracticePage />)} />
            {/* Static segment first: the bank is a Practice view, not a session. */}
            <Route path="practice/bank" element={page(<QuestionBankPage />)} />
            <Route path="practice/:practiceSessionId" element={page(<PracticePage />)} />
            <Route path="review" element={page(<ReviewPage />)} />
            <Route path="experience" element={page(<ExperienceLessonPage />)} />
            <Route path="library" element={page(<LibraryPage />)} />
            <Route path="library/read/:id" element={page(<ReaderPage />)} />
            <Route path="notes" element={page(<NotesPage />)} />
            <Route path="knowledge-map" element={page(<KnowledgeMapPage />)} />
          </Route>
          <Route path="*" element={<Navigate to="/chat" replace />} />
        </Routes>
      </Suspense>
    </ErrorBoundary>
  );
}
