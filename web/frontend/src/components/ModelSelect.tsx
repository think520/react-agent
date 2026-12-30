import { formatContextWindow } from "../lib/providerIcons";
import type { ModelKind, ProviderSummary } from "../types";
import { DropdownSelect, type DropdownGroup } from "./DropdownSelect";
import { ProviderIcon } from "./ProviderIcon";
import { resolveModelKind } from "./settings/providers/modelKind";

/** P5G.4：两级模型选择器——「供应商分组 → 模型」。value 格式 `provider::model`，按岗位能力自动过滤。 */
export function ModelSelect({ providers, value, onChange, label, includeDefault, className, bordered, kind = "chat" }: {
  providers: ProviderSummary[];
  value: string;
  onChange: (value: string) => void;
  label: string;
  includeDefault?: boolean;
  className?: string;
  bordered?: boolean;
  kind?: ModelKind;
}) {
  const [selectedProviderName, selectedModelId] = value.includes("::") ? value.split("::", 2) : ["", ""];
  const groups: DropdownGroup[] = providers
    .filter((item) => item.configured)
    .map((provider) => {
      const providerKey = provider.preset || provider.name;
      const options = (provider.models?.length ? provider.models : provider.model ? [{ id: provider.model, name: provider.model }] : [])
        .filter((model) => resolveModelKind(model) === kind)
        .map((model) => {
          const ctx = formatContextWindow(model.context_window);
          return {
            value: `${provider.name}::${model.id}`,
            label: model.name || model.id,
            icon: <ProviderIcon provider={providerKey} modelId={model.id} size={14} />,
            meta: ctx || undefined,
          };
        });
      if (
        provider.name === selectedProviderName
        && selectedModelId
        && !options.some((opt) => opt.value === value)
      ) {
        options.unshift({
          value,
          label: selectedModelId,
          icon: <ProviderIcon provider={providerKey} modelId={selectedModelId} size={14} />,
          meta: undefined,
        });
      }
      return {
        label: provider.name,
        icon: <ProviderIcon provider={providerKey} size={13} />,
        options,
      };
    })
    .filter((group) => group.options.length > 0);

  return (
    <DropdownSelect
      value={value}
      onChange={onChange}
      groups={groups}
      includeDefault={includeDefault}
      defaultLabel="跟随默认模型"
      ariaLabel={label}
      emptyHint="尚未配置可用模型，请前往「设置 → AI 与模型」配置"
      className={`${bordered ? "bordered" : ""} ${className || ""}`}
    />
  );
}
