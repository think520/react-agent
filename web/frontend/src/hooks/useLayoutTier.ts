import { useEffect, useState } from "react";

/**
 * 外壳布局只关心四个断点（768 / 972 / 1080 / 1440px），不关心具体宽度。
 * - < 768：移动端
 * - < 972：左栏自动收起
 * - < 1080：右栏工作台自动收起为浮层
 * - >= 1440：超宽桌面，支持右栏「列表 + 预览」双栏并排
 */
export interface LayoutTier {
  desktop: boolean;
  leftAutoCollapsed: boolean;
  rightAutoCollapsed: boolean;
  wideDesktop: boolean;
}

export function layoutTier(width: number): LayoutTier {
  return {
    desktop: width >= 768,
    leftAutoCollapsed: width < 972,
    rightAutoCollapsed: width < 1080,
    wideDesktop: width >= 1440,
  };
}

function sameTier(a: LayoutTier, b: LayoutTier) {
  return (
    a.desktop === b.desktop
    && a.leftAutoCollapsed === b.leftAutoCollapsed
    && a.rightAutoCollapsed === b.rightAutoCollapsed
    && a.wideDesktop === b.wideDesktop
  );
}

export function useLayoutTier(): LayoutTier {
  const [tier, setTier] = useState(() => layoutTier(window.innerWidth));
  useEffect(() => {
    const onResize = () => {
      const next = layoutTier(window.innerWidth);
      setTier((current) => (sameTier(current, next) ? current : next));
    };
    window.addEventListener("resize", onResize);
    return () => window.removeEventListener("resize", onResize);
  }, []);
  return tier;
}
