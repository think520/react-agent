import { PROVIDER_ICONS, resolveProviderIconKey } from "../lib/providerIcons";

export interface ProviderIconProps {
  provider?: string;
  modelId?: string;
  size?: number;
  className?: string;
}

/**
 * Single-color provider/model brand icon (fill: currentColor).
 * Unknown/custom providers fall back to a neutral geometric SVG mark.
 */
export function ProviderIcon({ provider, modelId, size = 15, className = "" }: ProviderIconProps) {
  const iconKey = resolveProviderIconKey(provider, modelId);
  const icon = iconKey ? PROVIDER_ICONS[iconKey] : undefined;
  const cls = className ? `provider-icon ${className}` : "provider-icon";

  if (!icon) {
    return (
      <svg
        className={cls}
        width={size}
        height={size}
        viewBox="0 0 24 24"
        fill="none"
        stroke="currentColor"
        strokeWidth="1.6"
        aria-hidden="true"
        data-provider-icon="fallback"
      >
        <rect x="4.5" y="4.5" width="15" height="15" rx="4" />
        <circle cx="12" cy="12" r="2.5" fill="currentColor" stroke="none" />
      </svg>
    );
  }

  return (
    <svg
      className={cls}
      width={size}
      height={size}
      viewBox={icon.viewBox}
      fill="currentColor"
      fillRule="evenodd"
      aria-hidden="true"
      data-provider-icon={iconKey}
    >
      {icon.paths.map((p, idx) => (
        <path
          key={idx}
          d={p.d}
          fillOpacity={p.fillOpacity}
          clipRule={p.clipRule}
          fillRule={p.fillRule}
        />
      ))}
    </svg>
  );
}
