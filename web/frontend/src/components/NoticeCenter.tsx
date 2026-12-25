import { X } from "lucide-react";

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
      {notices.map((notice) => (
        <div
          key={notice.id}
          className={`notice notice-${notice.tone}`}
          role={notice.tone === "error" ? "alert" : "status"}
          onMouseEnter={() => pauseNoticeTimer(notice.id)}
          onMouseLeave={() => resumeNoticeTimer(notice.id, notice.tone)}
        >
          <span>{notice.message}</span>
          <button type="button" className="notice-dismiss" aria-label="关闭提示" onClick={() => dismissNotice(notice.id)}>
            <X size={14} />
          </button>
        </div>
      ))}
    </div>
  );
}
