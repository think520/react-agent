import { useEffect, useMemo, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { Check, ChevronDown, ChevronsUpDown, Folder, FolderOpen, FolderPlus, Search } from "lucide-react";

import type { LibrarySummary } from "../types";
import type { LibrarySetupOptions } from "./shell/types";

export interface ProjectSwitcherProps {
  libraries: LibrarySummary[];
  activeLibrary: LibrarySummary | null;
  onSwitch: (libraryId: string) => void | Promise<void>;
  onOpenSetup: (options?: LibrarySetupOptions) => void;
  variant: "composer" | "sidebar";
  subtitle?: string;
  disabled?: boolean;
}

/**
 * 统一「学习项目」切换器（1 个学习项目 = 1 个本地文件夹 / Library）。
 * 挂在对话输入框左下角与左侧栏左下角两处高频入口，通过 Portal 避免被父级裁剪。
 */
export function ProjectSwitcher({
  libraries = [],
  activeLibrary,
  onSwitch,
  onOpenSetup,
  variant,
  subtitle,
  disabled = false,
}: ProjectSwitcherProps) {
  const safeLibraries = useMemo(() => (Array.isArray(libraries) ? libraries : []), [libraries]);
  const [open, setOpen] = useState(false);
  const [query, setQuery] = useState("");
  const triggerRef = useRef<HTMLButtonElement>(null);
  const panelRef = useRef<HTMLDivElement>(null);
  const searchRef = useRef<HTMLInputElement>(null);
  const [panelPos, setPanelPos] = useState({ top: 0, left: 0, bottom: 0, openUp: true });

  const filtered = useMemo(() => {
    const needle = query.trim().toLocaleLowerCase();
    if (!needle) return safeLibraries;
    return safeLibraries.filter((item) => item.name.toLocaleLowerCase().includes(needle));
  }, [safeLibraries, query]);

  const availableCount = useMemo(
    () => safeLibraries.filter((item) => item.available).length,
    [safeLibraries],
  );

  function computePosition() {
    const rect = triggerRef.current?.getBoundingClientRect();
    if (!rect) return;
    const panelWidth = 276;
    const maxLeft = Math.max(12, window.innerWidth - panelWidth - 12);
    const left = Math.min(Math.max(12, rect.left), maxLeft);
    const openUp = rect.top > 240 || window.innerHeight - rect.bottom < 260;
    setPanelPos({
      top: rect.bottom + 6,
      left,
      bottom: Math.max(12, window.innerHeight - rect.top + 8),
      openUp,
    });
  }

  function toggle() {
    if (disabled) return;
    if (!open) {
      setQuery("");
      computePosition();
    }
    setOpen((current) => !current);
  }

  useEffect(() => {
    if (!open) return;
    requestAnimationFrame(() => searchRef.current?.focus());
    const onMouseDown = (event: MouseEvent) => {
      const target = event.target as Node;
      if (triggerRef.current?.contains(target)) return;
      if (panelRef.current?.contains(target)) return;
      setOpen(false);
    };
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") {
        event.stopPropagation();
        setOpen(false);
        triggerRef.current?.focus();
      }
    };
    const onResize = () => computePosition();
    document.addEventListener("mousedown", onMouseDown);
    document.addEventListener("keydown", onKeyDown);
    window.addEventListener("resize", onResize);
    return () => {
      document.removeEventListener("mousedown", onMouseDown);
      document.removeEventListener("keydown", onKeyDown);
      window.removeEventListener("resize", onResize);
    };
  }, [open]);

  function handleSelect(libraryId: string) {
    setOpen(false);
    if (libraryId === activeLibrary?.library_id) return;
    void onSwitch(libraryId);
  }

  function handleOpenSetup() {
    setOpen(false);
    onOpenSetup({ initialMode: "create" });
  }

  const panelStyle: React.CSSProperties = {
    position: "fixed",
    left: panelPos.left,
    ...(panelPos.openUp ? { bottom: panelPos.bottom } : { top: panelPos.top }),
  };

  const panel = open && createPortal(
    <div
      ref={panelRef}
      className="project-switcher-panel"
      role="dialog"
      aria-label="切换学习项目"
      style={panelStyle}
    >
      <div className="project-switcher-head">
        <strong>学习项目</strong>
        <small>{availableCount} 个本地文件夹</small>
      </div>
      <label className="project-switcher-search">
        <Search size={13} />
        <input
          ref={searchRef}
          type="text"
          value={query}
          onChange={(event) => setQuery(event.target.value)}
          placeholder="搜索学习项目…"
          aria-label="搜索学习项目"
        />
      </label>
      <div className="project-switcher-list" role="listbox" aria-label="学习项目列表">
        {filtered.length > 0 ? filtered.map((library) => {
          const isActive = library.library_id === activeLibrary?.library_id;
          return (
            <button
              key={library.library_id}
              type="button"
              role="option"
              aria-selected={isActive}
              disabled={!library.available}
              className={`project-switcher-item${isActive ? " active" : ""}`}
              onClick={() => handleSelect(library.library_id)}
            >
              {isActive ? <FolderOpen size={15} /> : <Folder size={15} />}
              <span className="project-switcher-item-body">
                <strong>{library.name}</strong>
                {!library.available && <small>目录暂不可用</small>}
              </span>
              {isActive && <Check size={14} className="project-switcher-check" />}
            </button>
          );
        }) : (
          <p className="project-switcher-empty">
            {safeLibraries.length ? "没有匹配的学习项目" : "还没有学习项目"}
          </p>
        )}
      </div>
      <div className="project-switcher-footer">
        <button type="button" className="project-switcher-create" onClick={handleOpenSetup}>
          <FolderPlus size={14} />
          <span>新建学习项目 / 打开本地文件夹…</span>
        </button>
      </div>
    </div>,
    document.body,
  );

  if (variant === "sidebar") {
    return (
      <>
        <button
          ref={triggerRef}
          type="button"
          className={`project-switcher-trigger is-sidebar${open ? " open" : ""}`}
          aria-haspopup="dialog"
          aria-expanded={open}
          aria-label={`切换学习项目（当前：${activeLibrary?.name || "尚未选择"}）`}
          title="切换学习项目或打开本地文件夹"
          disabled={disabled}
          onClick={toggle}
        >
          <span className="profile-avatar" aria-hidden="true"><Folder size={14} /></span>
          <span className="project-switcher-sidebar-copy">
            <strong>{activeLibrary?.name || "尚未选择学习项目"}</strong>
            <small>{subtitle || "点击切换项目"}</small>
          </span>
          <ChevronsUpDown size={14} className="project-switcher-chevron" />
        </button>
        {panel}
      </>
    );
  }

  return (
    <>
      <button
        ref={triggerRef}
        type="button"
        className={`project-switcher-trigger is-composer${open ? " open" : ""}`}
        aria-haspopup="dialog"
        aria-expanded={open}
        aria-label={`当前学习项目：${activeLibrary?.name || "未选择"}，点击切换`}
        title="切换当前对话使用的学习项目（本地文件夹）"
        disabled={disabled}
        onClick={toggle}
      >
        <Folder size={14} />
        <span>{activeLibrary?.name || "选择学习项目"}</span>
        <ChevronDown size={13} className="project-switcher-chevron" />
      </button>
      {panel}
    </>
  );
}
