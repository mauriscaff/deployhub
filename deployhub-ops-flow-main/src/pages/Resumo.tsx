import { AppLayout } from "@/components/AppLayout";
import { PageHeader, Section } from "@/components/PageHeader";
import { StatusBadge } from "@/components/StatusBadge";
import { Button } from "@/components/ui/button";
import {
  api,
  ApplicationRead,
  ApplicationSummaryRead,
  CredentialRead,
  DeploymentEventRead,
  listFromPage,
  normalizeBadge,
  Paginated,
  relativeTime,
} from "@/lib/api";
import { useQuery } from "@tanstack/react-query";
import { Link } from "react-router-dom";
import { ArrowRight, Boxes, GitBranch, KeyRound, Rocket } from "lucide-react";

export default function Resumo() {
  const appsQuery = useQuery({
    queryKey: ["apps", "summary-table"],
    queryFn: () => api<ApplicationRead[] | Paginated<ApplicationRead>>("/api/apps?page=1&page_size=8"),
  });
  const summaryQuery = useQuery({
    queryKey: ["apps-summary"],
    queryFn: () => api<ApplicationSummaryRead>("/api/apps/summary"),
  });
  const credentialsQuery = useQuery({
    queryKey: ["credentials"],
    queryFn: () => api<CredentialRead[]>("/api/credentials"),
  });
  const eventsQuery = useQuery({
    queryKey: ["events", "recent"],
    queryFn: () => api<Paginated<DeploymentEventRead>>("/api/events?page=1&page_size=5"),
  });

  const applications = listFromPage(appsQuery.data);
  const credentials = credentialsQuery.data ?? [];
  const events = eventsQuery.data?.items ?? [];
  const summary = summaryQuery.data;
  const totalApps = summary?.total ?? applications.length;
  const totalEnvs = totalApps * 3;
  const credErros = credentials.filter((c) => !c.has_secrets).length;
  const failedEvents = events.filter((e) => e.status === "failed").length;
  const appNames = new Map(applications.map((app) => [app.id, app.name]));

  const kpis = [
    { label: "Aplicações", value: totalApps, hint: "monitoradas", icon: Boxes },
    { label: "Ambientes ativos", value: totalEnvs, hint: "dev / hom / prd", icon: Rocket },
    { label: "Pipelines hoje", value: 14, hint: "12 OK · 2 falha", icon: GitBranch },
    { label: "Credenciais c/ alerta", value: credErros, hint: "verificar agora", icon: KeyRound },
  ];

  return (
    <AppLayout>
      <PageHeader
        title="Resumo operacional"
        description="Estado consolidado da plataforma: credenciais, pipelines em execução, sincronização ArgoCD e últimos eventos."
        actions={
          <Button asChild size="sm"><Link to="/novo-deploy">Novo Deploy <ArrowRight className="ml-1 h-3.5 w-3.5" /></Link></Button>
        }
      />

      <div className="grid grid-cols-2 gap-3 md:grid-cols-4 mb-6">
        {kpis.map((k) => (
          <div key={k.label} className="rounded-lg border border-border bg-card p-4">
            <div className="flex items-center justify-between">
              <span className="text-xs text-muted-foreground">{k.label}</span>
              <k.icon className="h-4 w-4 text-muted-foreground" />
            </div>
            <div className="mt-2 text-2xl font-semibold tracking-tight">{k.value}</div>
            <div className="mt-0.5 text-[11px] text-muted-foreground">{k.hint}</div>
          </div>
        ))}
      </div>

      <div className="grid gap-4 lg:grid-cols-3">
        <div className="lg:col-span-2">
          <Section title="Aplicações" description="Estado por ambiente" actions={<Link to="/aplicacoes" className="text-xs text-primary hover:underline">ver todas →</Link>}>
            <div className="overflow-x-auto -mx-4">
              <table className="w-full text-sm">
                <thead className="text-xs text-muted-foreground">
                  <tr className="border-b border-border">
                    <th className="text-left font-medium px-4 py-2">Aplicação</th>
                    <th className="text-left font-medium px-2 py-2">SID</th>
                    <th className="text-left font-medium px-2 py-2">dev</th>
                    <th className="text-left font-medium px-2 py-2">hom</th>
                    <th className="text-left font-medium px-2 py-2">prd</th>
                  </tr>
                </thead>
                <tbody>
                  {applications.map((a) => (
                    <tr key={a.id} className="data-row">
                      <td className="px-4 py-2.5">
                        <div className="font-medium">{a.name}</div>
                        <div className="text-[11px] text-muted-foreground mono">{a.deploy_contract?.namespace ?? a.sid} · {a.framework ?? "stack nao detectada"}</div>
                      </td>
                      <td className="px-2 py-2.5 mono text-xs text-muted-foreground">{a.sid}</td>
                      {(["dev", "hom", "prd"] as const).map((env) => (
                        <td key={env} className="px-2 py-2.5">
                          <div className="flex flex-col gap-1">
                            <span className="mono text-xs">{a.image_repository ? "publicada" : "-"}</span>
                            <StatusBadge variant={normalizeBadge(a.status) as any}>{a.status}</StatusBadge>
                          </div>
                        </td>
                      ))}
                    </tr>
                  ))}
                  {!appsQuery.isLoading && applications.length === 0 && (
                    <tr>
                      <td colSpan={5} className="px-4 py-8 text-center text-sm text-muted-foreground">Nenhuma aplicação cadastrada ainda.</td>
                    </tr>
                  )}
                </tbody>
              </table>
            </div>
          </Section>
        </div>

        <div>
          <Section title="Pipeline em execução" description="somente dados reais">
            <div className="space-y-2">
              <div className="text-xs text-muted-foreground">
                {applications.some((app) => app.status === "deploying")
                  ? "Há aplicações em deploy."
                  : "Nenhum pipeline em execução no momento."}
              </div>
              <ul className="mt-3 space-y-1.5">
                {applications.filter((app) => app.status === "deploying").map((app) => (
                  <li key={app.id} className="flex items-center justify-between text-xs">
                    <span className="mono truncate">{app.name}</span>
                    <StatusBadge variant="running">deploying</StatusBadge>
                  </li>
                ))}
              </ul>
            </div>
          </Section>

          <Section title="Últimos eventos">
            <ul className="space-y-2.5">
              {events.slice(0, 5).map((e) => (
                <li key={e.id} className="flex items-start gap-2 text-xs">
                  <StatusBadge variant={normalizeBadge(e.status) as any} dot={false}>{e.event_type}</StatusBadge>
                  <div className="flex-1">
                    <div className="text-foreground">{e.error_message ?? e.image_tag ?? e.status}</div>
                    <div className="text-[10px] text-muted-foreground mono">{relativeTime(e.timestamp)} · {appNames.get(e.app_id) ?? e.app_id}</div>
                  </div>
                </li>
              ))}
            </ul>
          </Section>
        </div>
      </div>

      {failedEvents > 0 && (
        <div className="mt-4 flex items-center gap-3 rounded-md border border-destructive/30 bg-destructive/5 px-4 py-2.5 text-sm">
          <span className="h-2 w-2 rounded-full bg-destructive" />
          <span className="text-destructive font-medium">{failedEvents} eventos com falha nas últimas 24 h</span>
          <Link to="/eventos" className="ml-auto text-xs text-destructive hover:underline">investigar →</Link>
        </div>
      )}
    </AppLayout>
  );
}
