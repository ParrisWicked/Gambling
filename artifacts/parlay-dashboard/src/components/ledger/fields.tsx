/* eslint-disable @typescript-eslint/no-explicit-any */
import type { ReactNode } from "react";
import type { UseFormReturn } from "react-hook-form";
import { AlertTriangle, CheckCircle2 } from "lucide-react";
import { FormControl, FormDescription, FormField, FormItem, FormLabel, FormMessage } from "@/components/ui/form";
import { Input } from "@/components/ui/input";
import { Textarea } from "@/components/ui/textarea";
import { Checkbox } from "@/components/ui/checkbox";
import { cn } from "@/lib/utils";
import { COMMON_TZ } from "@/lib/ledger";

type F = UseFormReturn<any>;
const lab = "text-[11px] font-semibold uppercase tracking-wider text-muted-foreground";

export function TF({ form, name, label, hint, type, placeholder, mono, prefix, className, disabled }: { form: F; name: string; label: string; hint?: ReactNode; type?: string; placeholder?: string; mono?: boolean; prefix?: string; className?: string; disabled?: boolean }) {
  return (
    <FormField control={form.control} name={name} render={({ field }) => (
      <FormItem className={className}>
        <FormLabel className={lab}>{label}</FormLabel>
        <FormControl>
          <div className="relative">
            {prefix && <span className="pointer-events-none absolute left-2.5 top-1/2 -translate-y-1/2 font-mono text-xs text-muted-foreground">{prefix}</span>}
            <Input {...field} value={field.value ?? ""} type={type} placeholder={placeholder} disabled={disabled} data-testid={`input-${name}`}
              className={cn("h-9 bg-card", mono && "font-mono tnum", prefix && "pl-6")} />
          </div>
        </FormControl>
        {hint && <FormDescription className="text-[11px] leading-snug">{hint}</FormDescription>}
        <FormMessage className="text-[11px]" />
      </FormItem>
    )} />
  );
}

export function TA({ form, name, label, hint, placeholder, rows = 2 }: { form: F; name: string; label: string; hint?: ReactNode; placeholder?: string; rows?: number }) {
  return (
    <FormField control={form.control} name={name} render={({ field }) => (
      <FormItem>
        <FormLabel className={lab}>{label}</FormLabel>
        <FormControl><Textarea {...field} value={field.value ?? ""} rows={rows} placeholder={placeholder} data-testid={`input-${name}`} className="bg-card text-sm" /></FormControl>
        {hint && <FormDescription className="text-[11px]">{hint}</FormDescription>}
        <FormMessage className="text-[11px]" />
      </FormItem>
    )} />
  );
}

export function SF({ form, name, label, options, hint, disabled, className }: { form: F; name: string; label: string; options: { value: string; label: string }[]; hint?: ReactNode; disabled?: boolean; className?: string }) {
  return (
    <FormField control={form.control} name={name} render={({ field }) => (
      <FormItem className={className}>
        <FormLabel className={lab}>{label}</FormLabel>
        <FormControl>
          <select {...field} value={field.value ?? ""} disabled={disabled} data-testid={`select-${name}`}
            className="h-9 w-full rounded-md border border-input bg-card px-2.5 text-sm focus:outline-none focus:ring-2 focus:ring-ring disabled:opacity-60">
            {options.map((o) => <option key={o.value} value={o.value}>{o.label}</option>)}
          </select>
        </FormControl>
        {hint && <FormDescription className="text-[11px]">{hint}</FormDescription>}
        <FormMessage className="text-[11px]" />
      </FormItem>
    )} />
  );
}

export function CF({ form, name, label, hint }: { form: F; name: string; label: string; hint?: ReactNode }) {
  return (
    <FormField control={form.control} name={name} render={({ field }) => (
      <FormItem className="flex items-start gap-2.5 space-y-0 rounded-md border bg-card/60 p-2.5">
        <FormControl><Checkbox checked={!!field.value} onCheckedChange={(v) => field.onChange(v === true)} data-testid={`checkbox-${name}`} className="mt-0.5" /></FormControl>
        <div className="space-y-0.5">
          <FormLabel className="text-sm font-medium">{label}</FormLabel>
          {hint && <FormDescription className="text-[11px]">{hint}</FormDescription>}
          <FormMessage className="text-[11px]" />
        </div>
      </FormItem>
    )} />
  );
}

/** datetime-local + IANA timezone pair. */
export function WhenField({ form, name, tzName, label }: { form: F; name: string; tzName: string; label: string }) {
  return (
    <div className="grid grid-cols-[1fr_150px] gap-2">
      <TF form={form} name={name} label={label} type="datetime-local" mono />
      <FormField control={form.control} name={tzName} render={({ field }) => (
        <FormItem>
          <FormLabel className={lab}>Timezone</FormLabel>
          <FormControl><Input {...field} list="ledger-tz-list" data-testid={`input-${tzName}`} className="h-9 bg-card font-mono text-xs" /></FormControl>
          <FormMessage className="text-[11px]" />
          <datalist id="ledger-tz-list">{COMMON_TZ.map((z) => <option key={z} value={z} />)}</datalist>
        </FormItem>
      )} />
    </div>
  );
}

export function Notice({ tone = "warn", children, testid }: { tone?: "warn" | "error" | "ok" | "info"; children: ReactNode; testid?: string }) {
  const Icon = tone === "ok" ? CheckCircle2 : AlertTriangle;
  return (
    <div data-testid={testid} className={cn("rise flex items-start gap-2 rounded-md border px-3 py-2 text-xs leading-relaxed",
      tone === "error" && "border-destructive/30 bg-destructive/[0.06] text-destructive",
      tone === "warn" && "border-[hsl(var(--stale))]/30 bg-[hsl(var(--stale))]/[0.07] text-foreground/85",
      tone === "ok" && "border-[hsl(var(--fresh))]/30 bg-[hsl(var(--fresh))]/[0.07] text-foreground/85",
      tone === "info" && "border-primary/20 bg-primary/[0.04] text-foreground/80")}>
      <Icon className={cn("mt-0.5 h-3.5 w-3.5 shrink-0", tone === "ok" ? "text-[hsl(var(--fresh))]" : tone === "warn" ? "text-[hsl(var(--stale))]" : tone === "info" ? "text-primary" : "")} />
      <div className="min-w-0">{children}</div>
    </div>
  );
}

export function Tag({ tone = "muted", children, testid }: { tone?: "muted" | "warn" | "ok" | "bad" | "ink"; children: ReactNode; testid?: string }) {
  return (
    <span data-testid={testid} className={cn("inline-flex items-center rounded px-1.5 py-0.5 font-mono text-[10px] font-semibold uppercase tracking-wider",
      tone === "muted" && "bg-muted text-muted-foreground",
      tone === "warn" && "bg-[hsl(var(--stale))]/15 text-[hsl(var(--stale))]",
      tone === "ok" && "bg-[hsl(var(--fresh))]/15 text-[hsl(var(--fresh))]",
      tone === "bad" && "bg-destructive/12 text-destructive",
      tone === "ink" && "bg-primary/10 text-primary")}>{children}</span>
  );
}

export function SubmitBtn({ pending, children, testid, variant = "primary", type = "submit", onClick, disabled }: { pending: boolean; children: ReactNode; testid: string; variant?: "primary" | "ghost" | "danger"; type?: "submit" | "button"; onClick?: () => void; disabled?: boolean }) {
  return (
    <button type={type} onClick={onClick} disabled={pending || disabled} data-testid={testid}
      className={cn("inline-flex items-center justify-center gap-2 rounded-md px-3.5 py-2 text-sm font-semibold transition-all active:scale-[.97] disabled:cursor-not-allowed disabled:opacity-50",
        variant === "primary" && "bg-primary text-primary-foreground hover:bg-primary/90",
        variant === "ghost" && "border bg-card hover:border-primary/40",
        variant === "danger" && "bg-destructive text-destructive-foreground hover:bg-destructive/90")}>
      {pending && <span className="h-3 w-3 animate-spin rounded-full border-2 border-current border-t-transparent" />}
      {children}
    </button>
  );
}
