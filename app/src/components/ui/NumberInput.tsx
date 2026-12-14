import { useState } from "react";
import { checkNumber, type NumberRules } from "@/lib/schema";
import { cn } from "@/lib/utils";

/** 编辑时保留原文，只提交合法值。失焦后始终显示实际使用的值。 */
export function NumberInput({ rules, label, value, onChange, className, disabled, error, showHint }: {
  rules: NumberRules;
  label: string;
  value: unknown;
  onChange: (v: number | null) => void;
  className?: string;
  disabled?: boolean;
  error?: string;
  showHint?: boolean;
}) {
  const [text, setText] = useState<string | null>(null);
  const problem = text === null ? null : checkNumber(rules, text.trim());
  const { minimum: min, maximum: max } = rules;
  const range = min !== undefined && max !== undefined ? `${min}–${max}`
    : min !== undefined ? `≥ ${min}` : max !== undefined ? `≤ ${max}` : "";
  const input = (
    <input
      className={cn("field num text-right", className)}
      inputMode={rules.kind === "integer" ? "numeric" : "decimal"}
      value={text ?? String(value ?? "")}
      disabled={disabled}
      aria-label={label}
      aria-invalid={!!(problem || error)}
      title={problem ?? range}
      placeholder={rules.nullable ? "不限" : undefined}
      onChange={(e) => {
        const t = e.target.value.trim();
        setText(e.target.value);
        if (!checkNumber(rules, t)) onChange(t === "" ? null : Number(t));
      }}
      onBlur={() => setText(null)}
    />
  );
  if (!showHint) return input;
  return (
    <div className="flex flex-col items-end gap-0.5">
      {input}
      <span className={cn("text-[11px]", problem ? "text-bad" : "text-faint")}>{problem ?? range}</span>
    </div>
  );
}
