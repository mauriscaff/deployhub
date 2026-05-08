import { AppLayout } from "@/components/AppLayout";
import { PageHeader, Section } from "@/components/PageHeader";
import { StatusBadge } from "@/components/StatusBadge";
import { Button } from "@/components/ui/button";
import { api, ApplicationRead, listFromPage, normalizeBadge, Paginated } from "@/lib/api";
import { useQuery } from "@tanstack/react-query";
import { GitMerge, RefreshCw } from "lucide-react";

export default function GitOps() {
  const appsQuery = useQuery({
    queryKey: ["apps", "gitops"],
    queryFn: () => api<ApplicationRead[] | Paginated<ApplicationRead>>("/api/apps?page=1&page_size=100"),
  });
  const apps = listFromPage(appsQuery.data).filter((app) => app.gitops_repo_url);

  return (
    <AppLayout>
      <PageHeader
        title="GitOps & ArgoCD"
        description="Estado real dos repositórios GitOps e das aplicações gerenciadas pelo DeployHub."
      />

      <Section title="Repositórios GitOps" description="sem dados demonstrativos">
        <div className="space-y-2">
          {apps.map((app) => (
            <div key={app.id} className="flex flex-wrap items-center gap-3 rounded-md border border-border px-3 py-2">
              <GitMerge className="h-5 w-5 text-muted-foreground" />
              <span className="mono min-w-0 flex-1 truncate text-sm">{app.gitops_repo_url}</span>
              <StatusBadge variant={normalizeBadge(app.status) as any}>{app.status}</StatusBadge>
            </div>
          ))}
          {!appsQuery.isLoading && apps.length === 0 && (
            <div className="py-10 text-center text-sm text-muted-foreground">
              Nenhum repositório GitOps foi materializado ainda.
            </div>
          )}
        </div>
      </Section>

      <Section title="Apps ArgoCD">
        <div className="overflow-x-auto -mx-4">
          <table className="w-full text-sm">
            <thead className="bg-muted/40 text-xs text-muted-foreground">
              <tr>
                <th className="text-left font-medium px-4 py-2.5">Aplicação</th>
                <th className="text-left font-medium px-3 py-2.5">SID</th>
                <th className="text-left font-medium px-3 py-2.5">Branch</th>
                <th className="text-left font-medium px-3 py-2.5">Status</th>
                <th className="text-left font-medium px-3 py-2.5">Imagem</th>
                <th className="px-3 py-2.5"></th>
              </tr>
            </thead>
            <tbody>
              {apps.map((app) => (
                <tr key={app.id} className="data-row">
                  <td className="px-4 py-3 font-medium">{app.name}</td>
                  <td className="px-3 py-3 mono text-xs">{app.sid}</td>
                  <td className="px-3 py-3 mono text-xs text-muted-foreground">{app.source_branch}</td>
                  <td className="px-3 py-3"><StatusBadge variant={normalizeBadge(app.status) as any}>{app.status}</StatusBadge></td>
                  <td className="px-3 py-3 mono text-xs text-muted-foreground">{app.image_repository ?? "-"}</td>
                  <td className="px-3 py-3 text-right">
                    <Button size="sm" variant="outline" className="h-7 text-xs" disabled>
                      <RefreshCw className="h-3 w-3 mr-1" />Sincronizar
                    </Button>
                  </td>
                </tr>
              ))}
              {!appsQuery.isLoading && apps.length === 0 && (
                <tr>
                  <td colSpan={6} className="px-4 py-10 text-center text-sm text-muted-foreground">Sem apps ArgoCD registrados.</td>
                </tr>
              )}
            </tbody>
          </table>
        </div>
      </Section>
    </AppLayout>
  );
}
