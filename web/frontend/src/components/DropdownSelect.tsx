import { useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { createPortal } from "react-dom";
import { Check, ChevronDown } from "lucide-react";

export interface DropdownOption {
  value: string;
  label: string;
  disabled?: boolean;
  hint?: string;
  icon?: ReactNode;
  meta?: string;
}

export interface DropdownGroup {
  label: string;
  options: DropdownOption[];
  icon?: ReactNode;
}

/** 主题化下拉：替代原生 select，面板跟随暖纸色设计语言。 */
export function DropdownSelect({
  value,
  onChange,
  options,
  groups,
  includeDefault = false,
  defaultLabel = "跟随默认模型",
  ariaLabel,
  disabled = false,
  className = "",
  triggerClassName = "",
  placeholder = "请选择",
  emptyHint = "暂无可选项",
}: {
  value: string;
  onChange: (value: string) => void;
  options?: DropdownOption[];
  groups?: DropdownGroup[];
  includeDefault?: boolean;
  defaultLabel?: string;
  ariaLabel: string;
  disabled?: boolean;
  className?: string;
  triggerClassName?: string;
  placeholder?: string;
  emptyHint?: string;
}) {
  const [open, setOpen] = useState(false);
  const [activeIndex, setActiveIndex] = useState(-1);
  const buttonRef = useRef<HTMLButtonElement>(null);
  const panelRef = useRef<HTMLDivElement>(null);
  const [panelPos, setPanelPos] = useState({ top: 0, bottom: 0, left: 0, minWidth: 0, up: false });

  const flatOptions = useMemo<DropdownOption[]>(() => {
    const list: DropdownOption[] = [];
    if (includeDefault) list.push({ value: "default", label: defaultLabel });
    if (groups) {
      for (const group of groups) list.push(...group.options);
    } else if (options) {
      list.push(...options);
    }
    return list;
  }, [includeDefault, defaultLabel, groups, options]);

  const currentOption = useMemo(() => {
    if (includeDefault && value === "default") return undefined;
    return flatOptions.find((option) => option.value === value);
  }, [value, flatOptions, includeDefault]);

  const currentLabel = useMemo(() => {
    if (includeDefault && value === "default") return defaultLabel;
    return currentOption?.label || placeholder;
  }, [value, currentOption, includeDefault, defaultLabel, placeholder]);

  function toggle() {
    if (disabled) return;
    if (!open && buttonRef.current) {
      const rect = buttonRef.current.getBoundingClientRect();
      const panelHeight = Math.min(320, Math.max(1, flatOptions.length) * 34 + 24);
      const spaceBelow = window.innerHeight - rect.bottom;
      const up = spaceBelow < panelHeight + 8 && rect.top > spaceBelow;
      const minWidth = Math.max(rect.width, 180);
      const clampedLeft = Math.max(8, Math.min(rect.left, window.innerWidth - minWidth - 8));
      setPanelPos({ top: rect.top, bottom: rect.bottom, left: clampedLeft, minWidth, up });
      setActiveIndex(-1);
    }
    setOpen((current) => !current);
  }

  useEffect(() => {
    if (!open) return;
    function onDown(event: MouseEvent) {
      const target = event.target as Node;
      if (buttonRef.current?.contains(target)) return;
      if (panelRef.current?.contains(target)) return;
      setOpen(false);
    }
    function onResize() { setOpen(false); }
    function onScroll(event: Event) {
      // Allow scrolling inside the dropdown list itself without closing it.
      if (panelRef.current && event.target instanceof Node && panelRef.current.contains(event.target)) return;
      setOpen(false);
    }
    document.addEventListener("mousedown", onDown);
    window.addEventListener("resize", onResize);
    window.addEventListener("scroll", onScroll, true);
    return () => {
      document.removeEventListener("mousedown", onDown);
      window.removeEventListener("resize", onResize);
      window.removeEventListener("scroll", onScroll, true);
    };
  }, [open]);

  function select(value: string) {
    onChange(value);
    setOpen(false);
  }

  function onKeyDown(event: React.KeyboardEvent) {
    if (event.key === "ArrowDown" || event.key === "ArrowUp") {
      event.preventDefault();
      if (!open) { toggle(); return; }
      const delta = event.key === "ArrowDown" ? 1 : -1;
      setActiveIndex((current) => {
        const next = (current + delta + flatOptions.length) % flatOptions.length;
        return next;
      });
    } else if (event.key === "Enter" || event.key === " ") {
      if (open && activeIndex >= 0) {
        event.preventDefault();
        const option = flatOptions[activeIndex];
        if (option && !option.disabled) select(option.value);
      }
    } else if (event.key === "Escape") {
      setOpen(false);
    }
  }

  const panelStyle: React.CSSProperties = {
    position: "fixed",
    left: panelPos.left,
    minWidth: panelPos.minWidth,
    maxWidth: 340,
  };
  if (panelPos.up) {
    panelStyle.bottom = window.innerHeight - panelPos.top + 4;
  } else {
    panelStyle.top = panelPos.bottom + 4;
  }

  const panel = open && createPortal(
    <div ref={panelRef} className="dropdown-panel" role="listbox" aria-label={ariaLabel} style={panelStyle}>
      {flatOptions.length === 0 && (
        <div className="dropdown-empty" role="status">{emptyHint}</div>
      )}
      {includeDefault && <button type="button" role="option" aria-selected={value === "default"} className={`dropdown-item ${value === "default" ? "selected" : ""} ${activeIndex === 0 ? "active" : ""}`} onClick={() => select("default")} onMouseEnter={() => setActiveIndex(0)}><span>{defaultLabel}</span>{value === "default" && <Check size={14} />}</button>}
      {groups ? groups.map((group) => (
        <div className="dropdown-group" key={group.label}>
          <div className="dropdown-group-label">
            {group.icon && <span className="dropdown-icon">{group.icon}</span>}
            <span>{group.label}</span>
          </div>
          {group.options.map((option) => {
            const flatIndex = flatOptions.findIndex((item) => item.value === option.value);
            return (
              <button type="button" role="option" aria-selected={option.value === value} key={option.value}
                className={`dropdown-item ${option.value === value ? "selected" : ""} ${flatIndex === activeIndex ? "active" : ""}`}
                disabled={option.disabled}
                onClick={() => !option.disabled && select(option.value)}
                onMouseEnter={() => setActiveIndex(flatIndex)}>
                <span className="dropdown-item-main">
                  {option.icon && <span className="dropdown-icon">{option.icon}</span>}
                  <span className="dropdown-item-label">{option.label}</span>
                </span>
                {option.hint && <small>{option.hint}</small>}
                {option.meta && <span className="dropdown-meta">{option.meta}</span>}
                {option.value === value && <Check size={14} />}
              </button>
            );
          })}
        </div>
      )) : (
        <>
          {(options || []).map((option, index) => {
            const flatIndex = includeDefault ? index + 1 : index;
            return (
              <button type="button" role="option" aria-selected={option.value === value} key={option.value}
                className={`dropdown-item ${option.value === value ? "selected" : ""} ${flatIndex === activeIndex ? "active" : ""}`}
                disabled={option.disabled}
                onClick={() => !option.disabled && select(option.value)}
                onMouseEnter={() => setActiveIndex(flatIndex)}>
                <span className="dropdown-item-main">
                  {option.icon && <span className="dropdown-icon">{option.icon}</span>}
                  <span className="dropdown-item-label">{option.label}</span>
                </span>
                {option.hint && <small>{option.hint}</small>}
                {option.meta && <span className="dropdown-meta">{option.meta}</span>}
                {option.value === value && <Check size={14} />}
              </button>
            );
          })}
        </>
      )}
    </div>,
    document.body,
  );

  return (
    <span className={`dropdown-select ${className}`}>
      <button ref={buttonRef} type="button" className={`dropdown-trigger ${triggerClassName}`}
        onClick={toggle} onKeyDown={onKeyDown} disabled={disabled}
        aria-haspopup="listbox" aria-expanded={open} aria-label={ariaLabel} title={ariaLabel}>
        {currentOption?.icon && <span className="dropdown-icon">{currentOption.icon}</span>}
        <span className="dropdown-trigger-label">{currentLabel}</span>
        <ChevronDown size={12} className="dropdown-chevron" />
      </button>
      {panel}
    </span>
  );
}
