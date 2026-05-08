import { AppLayout } from "@/components/AppLayout";
import { PageHeader, Section } from "@/components/PageHeader";
import { StatusBadge } from "@/components/StatusBadge";
import { Button } from "@/components/ui/button";
import { api, ApplicationRead, DeploymentPreflightRead, normalizeBadge, SystemHealthRead } from "@/lib/api";
import { useQuery } from "@tanstack/react-query";
import { Link } from "react-router-dom";

export default function Preflight() {
  const healthQuery = useQuery({
    queryKey: ["system-health", "preflight"],
    queryFn: () => api<SystemHealthRead>("/api/system/health"),
  });
  const stored = (() => {
    try {
      return JSON.parse(sessionStorage.getItem("deployhub:new-deploy") ?? "null");
    } catch {
      return null;
    }
  })();
  const app = stored?.app as ApplicationRead | undefined;
  const preflightQuery = useQuery({
    queryKey: ["deployment-preflight", app?.id],
    queryFn: () => api<DeploymentPreflightRead>(`/api/apps/${app?.id}/preflight`),
    enabled: Boolean(app?.id),
  });
  const checks = healthQuery.data?.dependencies ?? [];
  const deploymentPreflight = preflightQuery.data;
  const blocked = checks.some((check) => !["ok", "fallback"].includes(check.status)) || Boolean(deploymentPreflight?.blockers.length);
  const migration = deploymentPreflight?.database_migration;

  return (
    <AppLayout>
      <PageHeader
        title="Preflight do deploy"
        description="Validação obrigatória baseada nas integrações configuradas no DeployHub."
        actions={
          <div className="flex gap-2">
            <Button variant="outline" size="sm" onClick={() => healthQuery.refetch()}>Re-rodar checks</Button>
            <Button size="sm" disabled={blocked} asChild><Link to="/novo-deploy/materializacao">Prosseguir para Materialização</Link></Button>
          </div>
        }
      />

      {blocked && (
        <div className="mb-4 rounded-md border border-warning/40 bg-warning/10 px-4 py-2.5 text-sm text-warning">
          Existem integrações ausentes ou com erro. Corrija as credenciais para continuar.
        </div>
      )}

      <div className="rounded-lg border border-border bg-card overflow-hidden">
        <ul className="divide-y divide-border">
          {checks.map((check) => (
            <li key={check.name} className="flex items-center gap-4 px-4 py-3">
              <StatusBadge variant={normalizeBadge(check.status) as any} className="min-w-[88px] justify-center" />
              <div className="flex-1 min-w-0">
                <div className="text-sm font-medium">{check.name}</div>
                <div className="text-xs text-muted-foreground mono truncate">
                  {check.error ?? check.missing?.join(", ") ?? JSON.stringify(check.details ?? {})}
                </div>
              </div>
              {check.status === "missing_config" ? (
                <Button asChild size="sm" variant="outline" className="h-7 text-xs"><Link to="/credenciais">Configurar</Link></Button>
              ) : (
                <span className="text-[11px] text-muted-foreground">sem ação</span>
              )}
            </li>
          ))}
          {!healthQuery.isLoading && checks.length === 0 && (
            <li className="px-4 py-10 text-center text-sm text-muted-foreground">Nenhum check retornado pela API.</li>
          )}
        </ul>
      </div>

      {deploymentPreflight && (
        <Section title="Preflight da aplicação">
          <div className="grid gap-3 md:grid-cols-3">
            <Info label="Aplicação" value={app?.name ?? deploymentPreflight.app_id} />
            <Info label="Porta" value={String(deploymentPreflight.contract?.port ?? "-")} />
            <Info label="Namespace" value={deploymentPreflight.contract?.namespace ?? "-"} />
          </div>
          {[...deploymentPreflight.blockers, ...deploymentPreflight.warnings].length > 0 && (
            <ul className="mt-4 space-y-1.5 text-xs">
              {[...deploymentPreflight.blockers, ...deploymentPreflight.warnings].map((item) => (
                <li key={item} className="rounded-md border border-border bg-muted/30 px-3 py-2">{item}</li>
              ))}
            </ul>
          )}
        </Section>
      )}

      {migration && (
        <Section title="Plano de migração do banco">
          <div className="grid gap-3 md:grid-cols-4">
            <Info label="Engine" value={migration.engine} />
            <Info label="Modo" value={migration.mode} />
            <Info label="Origem" value={`${migration.source.location}${migration.source.host ? ` · ${migration.source.host}` : ""}`} />
            <Info label="Destino" value={`${migration.target.location}${migration.target.host ? ` · ${migration.target.host}` : ""}`} />
          </div>
          <div className="mt-4 rounded-md border border-border bg-muted/20 px-3 py-2 text-sm">{migration.summary}</div>
          <div className="mt-4 grid gap-4 lg:grid-cols-2">
            <PlanList title="Fases" items={migration.phases} />
            <PlanList title="Validações" items={migration.validations} />
            <PlanList title="Comandos base" items={migration.commands} mono />
            <PlanList title="Rollback" items={migration.rollback} />
          </div>
        </Section>
      )}
    </AppLayout>
  );
}

function Info({ label, value }: { label: string; value: string }) {
  return (
    <div className="rounded-md border border-border bg-card px-3 py-2">
      <div className="text-[10px] uppercase tracking-wider text-muted-foreground">{label}</div>
      <div className="mono truncate text-xs">{value}</div>
    </div>
  );
}

function PlanList({ title, items, mono }: { title: string; items: string[]; mono?: boolean }) {
  return (
    <div>
      <div className="mb-2 text-xs font-semibold uppercase tracking-wider text-muted-foreground">{title}</div>
      <ol className="space-y-1.5">
        {items.map((item, index) => (
          <li key={`${title}-${index}`} className={`rounded-md border border-border bg-card px-3 py-2 text-xs ${mono ? "mono" : ""}`}>
            {item}
          </li>
        ))}
      </ol>
    </div>
  );
}
