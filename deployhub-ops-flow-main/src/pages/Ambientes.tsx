import { AppLayout } from "@/components/AppLayout";
import { PageHeader } from "@/components/PageHeader";
import { StatusBadge } from "@/components/StatusBadge";
import { Button } from "@/components/ui/button";
import { api, ApplicationRead, listFromPage, normalizeBadge, Paginated } from "@/lib/api";
import { useQuery } from "@tanstack/react-query";
import { ArrowUpRight, Undo2, Activity } from "lucide-react";

const colors: Record<string, string> = {
  dev: "from-info/10 to-transparent border-info/30",
  hom: "from-warning/10 to-transparent border-warning/30",
  prd: "from-success/10 to-transparent border-success/30",
};

export default function Ambientes() {
  const appsQuery = useQuery({
    queryKey: ["apps", "ambientes"],
    queryFn: () => api<ApplicationRead[] | Paginated<ApplicationRead>>("/api/apps?page=1&page_size=100"),
  });
  const apps = listFromPage(appsQuery.data);
  const envs = (["dev", "hom", "prd"] as const).map((name) => ({
    name,
    apps: apps.length,
    ready: apps.filter((app) => app.status === "deployed").length,
  }));
  return (
    <AppLayout>
      <PageHeader
        title="Ambientes"
        description="Visão consolidada por ambiente: imagem em execução, sincronização ArgoCD e ações de promoção/rollback."
      />

      <div className="grid gap-4 md:grid-cols-3">
        {envs.map((e) => (
          <div key={e.name} className={`rounded-lg border bg-gradient-to-b bg-card overflow-hidden ${colors[e.name]}`}>
            <div className="px-4 py-3 border-b border-border flex items-center justify-between">
              <div>
                <div className="text-[10px] uppercase tracking-wider text-muted-foreground">Ambiente</div>
                <div className="text-lg font-semibold mono">{e.name}</div>
              </div>
              <StatusBadge variant={e.ready ? "success" : "pending"} />
            </div>
            <div className="p-4 space-y-3">
              <Row k="Aplicações" v={<span className="mono text-xs">{e.apps}</span>} />
              <Row k="Deploy concluído" v={<span className="mono font-medium">{e.ready}</span>} />
              <Row k="Status" v={<StatusBadge variant={e.ready ? "success" : "pending"}>{e.ready ? "com deploy" : "sem deploy"}</StatusBadge>} />
              <div>
                <div className="text-[11px] text-muted-foreground mb-1">Imagem</div>
                <div className="mono text-[11px] bg-muted rounded px-2 py-1 truncate">{apps.find((app) => app.image_repository)?.image_repository ?? "-"}</div>
              </div>
              <Row k="Origem" v={<span className="text-xs">API DeployHub</span>} />
            </div>
            <div className="border-t border-border p-3 flex items-center gap-2">
              <Button size="sm" className="h-7 text-xs flex-1" disabled={e.name === "prd"}>
                <ArrowUpRight className="h-3 w-3 mr-1" />Promover
              </Button>
              <Button size="sm" variant="outline" className="h-7 text-xs flex-1">
                <Undo2 className="h-3 w-3 mr-1" />Rollback
              </Button>
              <Button size="sm" variant="ghost" className="h-7 text-xs">
                <Activity className="h-3 w-3" />
              </Button>
            </div>
          </div>
        ))}
      </div>

      <div className="mt-6 rounded-lg border border-border bg-card overflow-hidden">
        <div className="px-4 py-2.5 border-b border-border text-sm font-semibold">Tabela comparativa</div>
        <table className="w-full text-sm">
          <thead className="bg-muted/40 text-xs text-muted-foreground">
            <tr>
              <th className="text-left font-medium px-4 py-2">Ambiente</th>
              <th className="text-left font-medium px-3 py-2">Namespace</th>
              <th className="text-left font-medium px-3 py-2">Tag</th>
              <th className="text-left font-medium px-3 py-2">Sync</th>
              <th className="text-left font-medium px-3 py-2">Health</th>
              <th className="text-left font-medium px-3 py-2">Último deploy</th>
            </tr>
          </thead>
          <tbody>
            {envs.map((e) => (
              <tr key={e.name} className="data-row">
                <td className="px-4 py-2.5 mono uppercase text-xs">{e.name}</td>
                <td className="px-3 py-2.5 mono text-xs">{apps.map((app) => app.deploy_contract?.namespace ?? `${app.sid}-${e.name}`).join(", ") || "-"}</td>
                <td className="px-3 py-2.5 mono text-xs">{apps.find((app) => app.image_repository)?.image_repository ? "imagem publicada" : "-"}</td>
                <td className="px-3 py-2.5"><StatusBadge variant={normalizeBadge(apps[0]?.status) as any}>{apps[0]?.status ?? "sem apps"}</StatusBadge></td>
                <td className="px-3 py-2.5"><StatusBadge variant={e.ready ? "success" : "pending"} /></td>
                <td className="px-3 py-2.5 text-xs text-muted-foreground">dados reais</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </AppLayout>
  );
}

function Row({ k, v }: { k: string; v: React.ReactNode }) {
  return (
    <div className="flex items-center justify-between">
      <span className="text-xs text-muted-foreground">{k}</span>
      <span>{v}</span>
    </div>
  );
}
