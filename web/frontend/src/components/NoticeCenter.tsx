import { X } from "lucide-react";

import { splitErrorDisplay } from "../lib/errorHints";
import { pauseNoticeTimer, resumeNoticeTimer, useNoticeStore } from "../stores/noticeStore";

/**
 * App-level error surface (E1). Mounted once in AppShell so an operation that
 * fails inside a chat card, dialog or side panel is still visible wherever the
 * user is looking. Info/success notices auto-dismiss after 5s (pausing on hover).
 */
export function NoticeCenter() {
  const notices = useNoticeStore((state) => state.notices);
  const dismissNotice = useNoticeStore((state) => state.dismissNotice);
  if (notices.length === 0) return null;
  return (
    <div className="notice-center">
      {notices.map((notice) => {
        const display = notice.tone === "error"
          ? splitErrorDisplay(notice.message)
          : { summary: notice.message, detail: null };
        return (
          <div
            key={notice.id}
            className={`notice notice-${notice.tone}`}
            role={notice.tone === "error" ? "alert" : "status"}
            onMouseEnter={() => pauseNoticeTimer(notice.id)}
            onMouseLeave={() => resumeNoticeTimer(notice.id, notice.tone)}
          >
            <div className="notice-body">
              <span>{display.summary}</span>
              {display.detail && (
                <details className="notice-detail">
                  <summary>查看详情</summary>
                  <pre>{display.detail}</pre>
                </details>
              )}
            </div>
            <button type="button" className="notice-dismiss" aria-label="关闭提示" onClick={() => dismissNotice(notice.id)}>
              <X size={14} />
            </button>
          </div>
        );
      })}
    </div>
  );
}
