import { AppLayout } from "@/components/AppLayout";
import { PageHeader } from "@/components/PageHeader";
import { StatusBadge } from "@/components/StatusBadge";
import { Button } from "@/components/ui/button";
import { api, ApplicationRead, listFromPage, normalizeBadge, Paginated } from "@/lib/api";
import { useQuery } from "@tanstack/react-query";
import { Link } from "react-router-dom";

export default function Materializacao() {
  const appsQuery = useQuery({
    queryKey: ["apps", "materializacao"],
    queryFn: () => api<ApplicationRead[] | Paginated<ApplicationRead>>("/api/apps?page=1&page_size=20"),
  });
  const apps = listFromPage(appsQuery.data);

  return (
    <AppLayout>
      <PageHeader
        title="Materialização de artefatos"
        description="Acompanhamento das aplicações reais materializadas pelo DeployHub."
        actions={<Button size="sm" asChild><Link to="/pipelines">Acompanhar Pipeline</Link></Button>}
      />

      <ol className="relative ml-4 border-l border-border space-y-4">
        {apps.map((app) => (
          <li key={app.id} className="pl-6 relative">
            <span className="absolute -left-[7px] top-1.5 h-3 w-3 rounded-full bg-muted-foreground/40 ring-2 ring-background" />
            <div className="rounded-lg border border-border bg-card">
              <div className="flex items-center justify-between border-b border-border px-4 py-2.5">
                <div>
                  <div className="text-sm font-semibold">{app.name}</div>
                  <div className="text-[11px] text-muted-foreground mono">{app.gitops_repo_url ?? app.source_git_url}</div>
                </div>
                <StatusBadge variant={normalizeBadge(app.status) as any}>{app.status}</StatusBadge>
              </div>
              <div className="grid gap-2 p-3 text-xs md:grid-cols-3">
                <Info label="SID" value={app.sid} />
                <Info label="Branch" value={app.source_branch} />
                <Info label="Imagem" value={app.image_repository ?? "-"} />
                <Info
                  label="Banco"
                  value={
                    app.deploy_contract?.database_migration?.enabled
                      ? `${app.deploy_contract.database_migration.engine}/${app.deploy_contract.database_migration.mode}`
                      : "sem migração"
                  }
                />
              </div>
            </div>
          </li>
        ))}
        {!appsQuery.isLoading && apps.length === 0 && (
          <li className="pl-6">
            <div className="rounded-lg border border-border bg-card px-4 py-10 text-center text-sm text-muted-foreground">
              Nenhuma materialização foi executada ainda.
            </div>
          </li>
        )}
      </ol>
    </AppLayout>
  );
}

function Info({ label, value }: { label: string; value: string }) {
  return (
    <div>
      <div className="text-[10px] uppercase tracking-wider text-muted-foreground">{label}</div>
      <div className="mono truncate">{value}</div>
    </div>
  );
}
