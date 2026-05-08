import { AppLayout } from "@/components/AppLayout";
import { PageHeader } from "@/components/PageHeader";
import { StatusBadge } from "@/components/StatusBadge";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { api, ApplicationRead, ClusterPodListRead, ClusterPodRead, listFromPage, normalizeBadge, Paginated, relativeTime } from "@/lib/api";
import { useQuery } from "@tanstack/react-query";
import { Link } from "react-router-dom";
import { Search } from "lucide-react";
import { useMemo, useState } from "react";

type InventoryRow =
  | { type: "deployhub"; key: string; app: ApplicationRead }
  | { type: "pod"; key: string; pod: ClusterPodRead };

export default function Aplicacoes() {
  const [q, setQ] = useState("");
  const appsQuery = useQuery({
    queryKey: ["apps", q],
    queryFn: () => api<ApplicationRead[] | Paginated<ApplicationRead>>(`/api/apps?page=1&page_size=50${q ? `&q=${encodeURIComponent(q)}` : ""}`),
  });
  const podsQuery = useQuery({
    queryKey: ["cluster-pods", q],
    queryFn: () => api<ClusterPodListRead>(`/api/apps/cluster-pods${q ? `?q=${encodeURIComponent(q)}` : ""}`),
    retry: false,
    refetchInterval: 15000,
  });
  const applications = useMemo(() => listFromPage(appsQuery.data), [appsQuery.data]);
  const pods = podsQuery.data?.items ?? [];
  const rows = useMemo<InventoryRow[]>(
    () => [
      ...applications.map((app) => ({ type: "deployhub" as const, key: `app:${app.id}`, app })),
      ...pods.map((pod) => ({ type: "pod" as const, key: `pod:${pod.id}`, pod })),
    ],
    [applications, pods],
  );

  return (
    <AppLayout>
      <PageHeader
        title="Aplicações"
        description="Inventário combinado: aplicações gerenciadas pelo DeployHub e pods reais descobertos no cluster conectado."
        actions={<Button size="sm" asChild><Link to="/novo-deploy">+ Importar aplicação</Link></Button>}
      />

      <div className="mb-3 flex items-center gap-2">
        <div className="relative flex-1 max-w-md">
          <Search className="absolute left-2.5 top-2.5 h-3.5 w-3.5 text-muted-foreground" />
          <Input value={q} onChange={(event) => setQ(event.target.value)} placeholder="filtrar por nome, SID ou namespace…" className="pl-8 h-9 text-sm" />
        </div>
        <Button variant="outline" size="sm">Linguagem</Button>
        <Button variant="outline" size="sm">Namespace</Button>
        <Button variant="outline" size="sm">Status</Button>
      </div>
      {podsQuery.isError && (
        <div className="mb-3 rounded-md border border-warning/40 bg-warning/10 px-3 py-2 text-xs text-warning">
          Não foi possível carregar pods do Rancher: {podsQuery.error instanceof Error ? podsQuery.error.message : "erro desconhecido"}
        </div>
      )}

      <div className="rounded-lg border border-border bg-card overflow-hidden">
        <table className="w-full text-sm">
          <thead className="bg-muted/50 text-xs text-muted-foreground">
            <tr>
              <th className="text-left font-medium px-4 py-2.5">Aplicação</th>
              <th className="text-left font-medium px-3 py-2.5">Origem</th>
              <th className="text-left font-medium px-3 py-2.5">Namespace</th>
              <th className="text-left font-medium px-3 py-2.5">Runtime</th>
              <th className="text-left font-medium px-3 py-2.5">Imagem</th>
              <th className="text-left font-medium px-3 py-2.5">dev</th>
              <th className="text-left font-medium px-3 py-2.5">hom</th>
              <th className="text-left font-medium px-3 py-2.5">prd</th>
              <th className="px-3 py-2.5"></th>
            </tr>
          </thead>
          <tbody>
            {rows.map((row) => row.type === "deployhub" ? (
              <ApplicationRow key={row.key} app={row.app} />
            ) : (
              <PodRow key={row.key} pod={row.pod} />
            ))}
            {!appsQuery.isLoading && !podsQuery.isLoading && rows.length === 0 && (
              <tr>
                <td colSpan={9} className="px-4 py-10 text-center text-sm text-muted-foreground">Nenhuma aplicação ou pod encontrado.</td>
              </tr>
            )}
          </tbody>
        </table>
      </div>
    </AppLayout>
  );
}

function ApplicationRow({ app }: { app: ApplicationRead }) {
  return (
    <tr className="data-row">
      <td className="px-4 py-3">
        <div className="font-medium">{app.name}</div>
        <div className="text-[11px] text-muted-foreground mono">{app.source_git_url}</div>
      </td>
      <td className="px-3 py-3"><StatusBadge variant="success">DeployHub</StatusBadge></td>
      <td className="px-3 py-3 mono text-xs">{app.deploy_contract?.namespace ?? app.sid}</td>
      <td className="px-3 py-3 text-xs">
        <span className="rounded bg-muted px-1.5 py-0.5 mono">{app.language ?? "-"}</span>{" "}
        <span className="text-muted-foreground">{app.framework ?? ""}</span>
        <div className="mt-1 mono text-[11px] text-muted-foreground">porta {app.deploy_contract?.port ?? app.detected_port ?? "-"}</div>
      </td>
      <td className="px-3 py-3 mono text-xs text-muted-foreground">{app.image_repository ?? "-"}</td>
      {(["dev", "hom", "prd"] as const).map((env) => (
        <td key={env} className="px-3 py-3">
          <div className="flex flex-col gap-1">
            <span className="mono text-xs">{app.image_repository ? "image" : "-"}</span>
            <StatusBadge variant={normalizeBadge(app.status) as any}>{app.status}</StatusBadge>
          </div>
        </td>
      ))}
      <td className="px-3 py-3 text-right">
        <Button variant="ghost" size="sm" className="h-7 text-xs" title={`Criado ${relativeTime(app.created_at)}`} asChild>
          <Link to={`/aplicacoes/${app.id}`}>abrir</Link>
        </Button>
      </td>
    </tr>
  );
}

function PodRow({ pod }: { pod: ClusterPodRead }) {
  const status = pod.ready ? "ready" : pod.phase ?? "not-ready";
  return (
    <tr className="data-row">
      <td className="px-4 py-3">
        <div className="font-medium">{pod.app_name ?? pod.workload ?? pod.name}</div>
        <div className="text-[11px] text-muted-foreground mono">{pod.name}</div>
      </td>
      <td className="px-3 py-3"><StatusBadge variant={pod.ready ? "running" : "warning"}>Cluster</StatusBadge></td>
      <td className="px-3 py-3 mono text-xs">{pod.namespace}</td>
      <td className="px-3 py-3 text-xs">
        <span className="rounded bg-muted px-1.5 py-0.5 mono">{pod.phase ?? "-"}</span>
        <div className="mt-1 mono text-[11px] text-muted-foreground">restarts {pod.restart_count}</div>
      </td>
      <td className="px-3 py-3 mono text-xs text-muted-foreground">
        <span className="block max-w-[260px] truncate" title={pod.image ?? undefined}>{pod.image ?? "-"}</span>
      </td>
      <td className="px-3 py-3"><StatusBadge variant={normalizeBadge(status) as any}>{status}</StatusBadge></td>
      <td className="px-3 py-3 text-muted-foreground">-</td>
      <td className="px-3 py-3 text-muted-foreground">-</td>
      <td className="px-3 py-3 text-right">
        <span className="mono text-[11px] text-muted-foreground" title={pod.node_name ?? undefined}>{pod.node_name ?? "pod"}</span>
      </td>
    </tr>
  );
}
