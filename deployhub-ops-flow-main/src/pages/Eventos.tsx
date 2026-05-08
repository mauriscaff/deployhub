import { AppLayout } from "@/components/AppLayout";
import { PageHeader } from "@/components/PageHeader";
import { StatusBadge } from "@/components/StatusBadge";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { api, ApplicationRead, DeploymentEventRead, listFromPage, normalizeBadge, Paginated, relativeTime } from "@/lib/api";
import { useQuery } from "@tanstack/react-query";
import { Search, Download } from "lucide-react";
import { useState } from "react";

const typeLabel: Record<string, string> = {
  deploy: "deploy", promote: "promote", rollback: "rollback", analise: "análise",
  erro_pipeline: "erro pipeline", erro_harbor: "erro harbor", erro_argocd: "erro argocd",
};

export default function Eventos() {
  const [q, setQ] = useState("");
  const [type, setType] = useState<string>("all");
  const [status, setStatus] = useState<string>("all");
  const eventsQuery = useQuery({
    queryKey: ["events", type, status],
    queryFn: () => {
      const params = new URLSearchParams({ page: "1", page_size: "100" });
      if (type !== "all") params.set("event_type", type);
      if (status !== "all") params.set("status", status);
      return api<Paginated<DeploymentEventRead>>(`/api/events?${params.toString()}`);
    },
  });
  const appsQuery = useQuery({
    queryKey: ["apps", "event-names"],
    queryFn: () => api<ApplicationRead[] | Paginated<ApplicationRead>>("/api/apps?page=1&page_size=100"),
  });
  const apps = listFromPage(appsQuery.data);
  const appNames = new Map(apps.map((app) => [app.id, app.name]));
  const events = eventsQuery.data?.items ?? [];

  const filtered = events.filter((e) => {
    const appName = appNames.get(e.app_id) ?? e.app_id;
    const matchQ = !q || `${appName} ${e.error_message ?? ""} ${e.triggered_by ?? ""} ${e.image_tag ?? ""}`.toLowerCase().includes(q.toLowerCase());
    const matchT = type === "all" || e.event_type === type;
    const matchS = status === "all" || e.status === status;
    return matchQ && matchT && matchS;
  });

  return (
    <AppLayout>
      <PageHeader
        title="Eventos"
        description="Trilha auditável de todas as ações operacionais: deploys, promoções, rollbacks e erros."
        actions={<Button variant="outline" size="sm"><Download className="h-3.5 w-3.5 mr-1" />Exportar</Button>}
      />

      <div className="mb-4 flex flex-wrap items-center gap-2">
        <div className="relative flex-1 max-w-md">
          <Search className="absolute left-2.5 top-2.5 h-3.5 w-3.5 text-muted-foreground" />
          <Input value={q} onChange={(e) => setQ(e.target.value)} placeholder="filtrar por app, mensagem ou usuário…" className="pl-8 h-9 text-sm" />
        </div>
        <select value={type} onChange={(e) => setType(e.target.value)} className="h-9 rounded-md border border-input bg-background px-2.5 text-xs mono">
          <option value="all">todos os tipos</option>
          {Object.entries(typeLabel).map(([k, v]) => <option key={k} value={k}>{v}</option>)}
        </select>
        <select value={status} onChange={(e) => setStatus(e.target.value)} className="h-9 rounded-md border border-input bg-background px-2.5 text-xs mono">
          <option value="all">todos os status</option>
          <option value="success">success</option>
          <option value="failed">failed</option>
          <option value="info">info</option>
        </select>
        <select className="h-9 rounded-md border border-input bg-background px-2.5 text-xs mono">
          <option>todos os ambientes</option>
          <option>dev</option><option>hom</option><option>prd</option>
        </select>
      </div>

      <div className="rounded-lg border border-border bg-card">
        <ol className="divide-y divide-border">
          {filtered.map((e) => (
            <li key={e.id} className="grid grid-cols-[140px_120px_1fr_auto] items-center gap-3 px-4 py-3">
              <div className="mono text-[11px] text-muted-foreground">{relativeTime(e.timestamp)}</div>
              <StatusBadge variant={normalizeBadge(e.status) as any} dot={false}>{typeLabel[e.event_type] ?? e.event_type}</StatusBadge>
              <div className="min-w-0">
                <div className="text-sm">{e.error_message ?? (e.image_tag ? `Imagem ${e.image_tag}` : e.status)}</div>
                <div className="text-[11px] text-muted-foreground mono truncate">
                  {appNames.get(e.app_id) ?? e.app_id} {e.environment && <>· <span className="uppercase">{e.environment}</span></>} · por {e.triggered_by ?? "sistema"}
                </div>
              </div>
              <Button variant="ghost" size="sm" className="h-7 text-xs">detalhes</Button>
            </li>
          ))}
          {filtered.length === 0 && (
            <li className="px-4 py-10 text-center text-sm text-muted-foreground">Nenhum evento encontrado para os filtros selecionados.</li>
          )}
        </ol>
      </div>
    </AppLayout>
  );
}
