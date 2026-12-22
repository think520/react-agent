import type { SVGProps } from "react";

export interface BobodanIconProps extends SVGProps<SVGSVGElement> {
  size?: number;
}

const BASE = {
  viewBox: "0 0 24 24",
  fill: "none",
  stroke: "currentColor",
  strokeWidth: 1.65,
  strokeLinecap: "round" as const,
  strokeLinejoin: "round" as const,
  "aria-hidden": true as const,
};

/** 对话：圆润留白气泡 + 双行书页提示线，悬停/选中时双线轻柔舒展滑出。 */
export function NavChatIcon({ size = 18, className = "", ...props }: BobodanIconProps) {
  return (
    <svg width={size} height={size} className={`bobo-icon bobo-anim-chat ${className}`.trim()} {...BASE} {...props}>
      <g className="bobo-part-body">
        <path
          className="bobo-icon-tone"
          d="M5.5 5.5h13a2.5 2.5 0 0 1 2.5 2.5v7a2.5 2.5 0 0 1-2.5 2.5h-6.8l-4 3.1c-.4.3-.95.02-.95-.48V17.5H5.5A2.5 2.5 0 0 1 3 15V8a2.5 2.5 0 0 1 2.5-2.5Z"
          stroke="none"
        />
        <path d="M5.5 5.5h13a2.5 2.5 0 0 1 2.5 2.5v7a2.5 2.5 0 0 1-2.5 2.5h-6.8l-4 3.1c-.4.3-.95.02-.95-.48V17.5H5.5A2.5 2.5 0 0 1 3 15V8a2.5 2.5 0 0 1 2.5-2.5Z" />
      </g>
      <path className="bobo-part-line-a" d="M8 10.25h8" />
      <path className="bobo-part-line-b" d="M8 13.5h5" />
    </svg>
  );
}

/** 练习：习题纸页 + 笔尖批注，悬停/选中时笔尖微倾前移落笔。 */
export function NavPracticeIcon({ size = 18, className = "", ...props }: BobodanIconProps) {
  return (
    <svg width={size} height={size} className={`bobo-icon bobo-anim-practice ${className}`.trim()} {...BASE} {...props}>
      <rect className="bobo-icon-tone" x="4" y="3.5" width="13.5" height="17" rx="2.5" stroke="none" />
      <path d="M14.5 20.5H6.5A2.5 2.5 0 0 1 4 18V6a2.5 2.5 0 0 1 2.5-2.5h8.5A2.5 2.5 0 0 1 17.5 6v3" />
      <path d="M7.5 8.5h6" />
      <path className="bobo-part-line-b" d="M7.5 12h4" />
      <path className="bobo-part-pen" d="m14.2 19.6 5.6-5.6a1.5 1.5 0 0 0-2.12-2.12l-5.6 5.6-.58 2.7 2.7-.58Z" />
    </svg>
  );
}

/** 复习：摊开的书页 + 书签带，悬停/选中时书签轻柔垂落露出。 */
export function NavReviewIcon({ size = 18, className = "", ...props }: BobodanIconProps) {
  return (
    <svg width={size} height={size} className={`bobo-icon bobo-anim-review ${className}`.trim()} {...BASE} {...props}>
      <path
        className="bobo-icon-tone"
        d="M3.5 6.2A2.2 2.2 0 0 1 5.7 4H10a2.5 2.5 0 0 1 2 1 2.5 2.5 0 0 1 2-1h4.3a2.2 2.2 0 0 1 2.2 2.2v11.3a1.8 1.8 0 0 1-1.8 1.8H14a2.5 2.5 0 0 0-2 1 2.5 2.5 0 0 0-2-1H5.3a1.8 1.8 0 0 1-1.8-1.8V6.2Z"
        stroke="none"
      />
      <path d="M12 5.2v14.6" />
      <path d="M3.5 6.2A2.2 2.2 0 0 1 5.7 4H10a2.5 2.5 0 0 1 2 1.2V19.8a2.5 2.5 0 0 0-2-1H5.3a1.8 1.8 0 0 1-1.8-1.8V6.2Z" />
      <path d="M20.5 6.2A2.2 2.2 0 0 0 18.3 4H14a2.5 2.5 0 0 0-2 1.2V19.8a2.5 2.5 0 0 1 2-1h4.7a1.8 1.8 0 0 0 1.8-1.8V6.2Z" />
      <path className="bobo-part-bookmark" d="M15.5 4.2v5.4l1.5-1.1 1.5 1.1V4.2" />
    </svg>
  );
}

/** 知识地图：三节点星图关联网络，悬停/选中时中心节点微绽放、双子节点轻展呼吸。 */
export function NavMapIcon({ size = 18, className = "", ...props }: BobodanIconProps) {
  return (
    <svg width={size} height={size} className={`bobo-icon bobo-anim-map ${className}`.trim()} {...BASE} {...props}>
      <path d="m10.4 9.7-2.8 4.9" />
      <path d="m13.6 9.7 2.8 4.9" />
      <path d="M9 17h6" strokeDasharray="2.2 2.2" />
      <g className="bobo-part-node-top">
        <circle className="bobo-icon-tone" cx="12" cy="7.2" r="3" stroke="none" />
        <circle cx="12" cy="7.2" r="2.9" />
      </g>
      <g className="bobo-part-node-left">
        <circle className="bobo-icon-tone" cx="6.2" cy="17" r="2.6" stroke="none" />
        <circle cx="6.2" cy="17" r="2.5" />
      </g>
      <g className="bobo-part-node-right">
        <circle className="bobo-icon-tone" cx="17.8" cy="17" r="2.6" stroke="none" />
        <circle cx="17.8" cy="17" r="2.5" />
      </g>
    </svg>
  );
}

/** 笔记：精装手账本，悬停/选中时书本微倾、笔记横线轻柔舒展。 */
export function NavNotesIcon({ size = 18, className = "", ...props }: BobodanIconProps) {
  return (
    <svg width={size} height={size} className={`bobo-icon bobo-anim-notes ${className}`.trim()} {...BASE} {...props}>
      <g className="bobo-part-body">
        <rect className="bobo-icon-tone" x="5.5" y="3.5" width="14" height="17" rx="2.5" stroke="none" />
        <rect x="5.5" y="3.5" width="14" height="17" rx="2.5" />
        <path d="M3.5 7.5h2" />
        <path d="M3.5 12h2" />
        <path d="M3.5 16.5h2" />
        <path className="bobo-part-line-a" d="M9.5 8.5h6.5" />
        <path className="bobo-part-line-b" d="M9.5 12h6.5" />
        <path d="M9.5 15.5h4" />
      </g>
    </svg>
  );
}

/** 资料库：温润书架档案盒，悬停/选中时内页档案轻柔探头滑出。 */
export function NavLibraryIcon({ size = 18, className = "", ...props }: BobodanIconProps) {
  return (
    <svg width={size} height={size} className={`bobo-icon bobo-anim-library ${className}`.trim()} {...BASE} {...props}>
      <path className="bobo-part-sheet" d="M7.2 7V5.6a1.4 1.4 0 0 1 1.4-1.4h7.4a1.4 1.4 0 0 1 1.4 1.4V7" />
      <path
        className="bobo-icon-tone"
        d="M3.5 7.2A2.2 2.2 0 0 1 5.7 5h3.6c.7 0 1.35.34 1.75.92l.75 1.08h6.5A2.2 2.2 0 0 1 20.5 9.2v8.1a2.2 2.2 0 0 1-2.2 2.2H5.7a2.2 2.2 0 0 1-2.2-2.2V7.2Z"
        stroke="none"
      />
      <path d="M3.5 7.2A2.2 2.2 0 0 1 5.7 5h3.6c.7 0 1.35.34 1.75.92l.75 1.08h6.5A2.2 2.2 0 0 1 20.5 9.2v8.1a2.2 2.2 0 0 1-2.2 2.2H5.7a2.2 2.2 0 0 1-2.2-2.2V7.2Z" />
      <path className="bobo-part-line-a" d="M7.5 12.2h9" />
      <path className="bobo-part-line-b" d="M9.5 15.5h5" />
    </svg>
  );
}

/** 极简矢量藏书票徽章：猫耳剪影 + 翻开的书页，任意分辨率锐利适配明暗主题。 */
export function BobodanEmblem({ size = 28, className = "", ...props }: BobodanIconProps) {
  return (
    <svg width={size} height={size} className={`bobo-emblem ${className}`.trim()} {...BASE} {...props}>
      <circle cx="12" cy="12" r="10.2" strokeWidth={1.35} opacity={0.85} />
      <circle cx="12" cy="12" r="8.4" strokeWidth={0.9} opacity={0.35} />
      <path d="M7.8 11.2 8.7 7.4l2.2 1.8a4.2 4.2 0 0 1 2.2 0l2.2-1.8.9 3.8" strokeWidth={1.45} />
      <path d="M7.4 15.6c1.5-.7 3.1-.7 4.6.2 1.5-.9 3.1-.9 4.6-.2" strokeWidth={1.45} />
      <circle cx="10.2" cy="12.2" r="0.65" fill="currentColor" stroke="none" />
      <circle cx="13.8" cy="12.2" r="0.65" fill="currentColor" stroke="none" />
    </svg>
  );
}

export type LibraryFileKind = "pdf" | "pdf-scan" | "pptx" | "docx" | "markdown" | "image" | "generic";

export function detectLibraryFileKind(fileName: string, extractionStatus?: string | null): LibraryFileKind {
  const lower = (fileName || "").toLowerCase();
  if (lower.endsWith(".pdf")) {
    return extractionStatus === "empty" || extractionStatus === "partial" ? "pdf-scan" : "pdf";
  }
  if (lower.endsWith(".pptx") || lower.endsWith(".ppt")) return "pptx";
  if (lower.endsWith(".docx") || lower.endsWith(".doc")) return "docx";
  if (lower.endsWith(".md") || lower.endsWith(".markdown") || lower.endsWith(".txt")) return "markdown";
  if (/\.(png|jpe?g|webp|gif|bmp)$/.test(lower)) return "image";
  return "generic";
}

/** 资料库文件树分类型微图标：按 PDF/扫描件/PPT/Word/Markdown/图片 给予克制的品牌色区分。 */
export function LibraryFileIcon({
  fileName,
  extractionStatus,
  size = 16,
  className = "",
}: {
  fileName: string;
  extractionStatus?: string | null;
  size?: number;
  className?: string;
}) {
  const kind = detectLibraryFileKind(fileName, extractionStatus);
  const cls = `bobo-file-icon bobo-file-${kind} ${className}`.trim();

  if (kind === "pptx") {
    return (
      <svg width={size} height={size} className={cls} {...BASE}>
        <rect className="bobo-file-tint" x="3.5" y="4.5" width="17" height="12.5" rx="2" stroke="none" />
        <rect x="3.5" y="4.5" width="17" height="12.5" rx="2" />
        <path d="M8 20h8" />
        <path d="M12 17v3" />
        <path d="M7.5 9.5h5" />
        <path d="M7.5 13h9" />
      </svg>
    );
  }

  if (kind === "image") {
    return (
      <svg width={size} height={size} className={cls} {...BASE}>
        <rect className="bobo-file-tint" x="3.5" y="4.5" width="17" height="15" rx="2.2" stroke="none" />
        <rect x="3.5" y="4.5" width="17" height="15" rx="2.2" />
        <circle cx="9" cy="9.2" r="1.2" />
        <path d="m4.5 16.5 4.2-4.2a1.2 1.2 0 0 1 1.7 0l2.6 2.6 2-2a1.2 1.2 0 0 1 1.7 0l3 3" />
      </svg>
    );
  }

  if (kind === "pdf-scan") {
    return (
      <svg width={size} height={size} className={cls} {...BASE}>
        <rect className="bobo-file-tint" x="4.5" y="3.5" width="15" height="17" rx="2" stroke="none" />
        <path d="M7 3.5H5.5a1.5 1.5 0 0 0-1.5 1.5V7" />
        <path d="M17 3.5h1.5A1.5 1.5 0 0 1 20 5V7" />
        <path d="M20 17v2a1.5 1.5 0 0 1-1.5 1.5H17" />
        <path d="M4 17v2a1.5 1.5 0 0 0 1.5 1.5H7" />
        <path d="M7.5 12h9" />
        <path d="M8.5 8.5h7" opacity={0.65} />
        <path d="M8.5 15.5h5" opacity={0.65} />
      </svg>
    );
  }

  return (
    <svg width={size} height={size} className={cls} {...BASE}>
      <path className="bobo-file-tint" d="M6.5 3.5h7.2L18.5 8.3V19a1.8 1.8 0 0 1-1.8 1.8H6.5A1.8 1.8 0 0 1 4.7 19V5.3a1.8 1.8 0 0 1 1.8-1.8Z" stroke="none" />
      <path d="M6.5 3.5h7.2L18.5 8.3V19a1.8 1.8 0 0 1-1.8 1.8H6.5A1.8 1.8 0 0 1 4.7 19V5.3a1.8 1.8 0 0 1 1.8-1.8Z" />
      <path d="M13.5 3.5V8.5h5" />
      {kind === "markdown" ? (
        <>
          <path d="M8.2 12.2h3.2" />
          <path d="M8.2 15.8h7.4" />
        </>
      ) : (
        <>
          <path d="M8.2 12.5h7.4" />
          <path d="M8.2 16h5.2" />
        </>
      )}
    </svg>
  );
}
