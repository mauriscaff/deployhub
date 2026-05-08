import { cn } from "@/lib/utils";

type Variant = "ok" | "erro" | "ausente" | "expirado" | "running" | "success" | "failed" | "pending" | "info" | "warning" | "synced" | "outofsync" | "healthy" | "degraded" | "progressing";

const styles: Record<Variant, string> = {
  ok: "bg-success/15 text-success ring-success/30",
  success: "bg-success/15 text-success ring-success/30",
  synced: "bg-success/15 text-success ring-success/30",
  healthy: "bg-success/15 text-success ring-success/30",
  erro: "bg-destructive/15 text-destructive ring-destructive/30",
  failed: "bg-destructive/15 text-destructive ring-destructive/30",
  degraded: "bg-destructive/15 text-destructive ring-destructive/30",
  ausente: "bg-muted text-muted-foreground ring-border",
  pending: "bg-muted text-muted-foreground ring-border",
  expirado: "bg-warning/15 text-warning ring-warning/30",
  warning: "bg-warning/15 text-warning ring-warning/30",
  outofsync: "bg-warning/15 text-warning ring-warning/30",
  running: "bg-info/15 text-info ring-info/30",
  progressing: "bg-info/15 text-info ring-info/30",
  info: "bg-info/15 text-info ring-info/30",
};

const labels: Partial<Record<Variant, string>> = {
  ok: "OK", erro: "Erro", ausente: "Ausente", expirado: "Expirado",
  running: "Em execução", success: "Sucesso", failed: "Falhou", pending: "Pendente",
  synced: "Synced", outofsync: "OutOfSync", healthy: "Healthy", degraded: "Degraded", progressing: "Progressing",
};

interface Props {
  variant: Variant;
  children?: React.ReactNode;
  dot?: boolean;
  className?: string;
}

export function StatusBadge({ variant, children, dot = true, className }: Props) {
  return (
    <span className={cn(
      "inline-flex items-center gap-1.5 rounded-md px-2 py-0.5 text-xs font-medium ring-1 ring-inset",
      styles[variant], className
    )}>
      {dot && <span className={cn("h-1.5 w-1.5 rounded-full bg-current", variant === "running" && "animate-pulse-dot")} />}
      {children ?? labels[variant] ?? variant}
    </span>
  );
}
