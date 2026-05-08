import { NavLink, useLocation } from "react-router-dom";
import {
  Bell, Boxes, Cloud, GitBranch, GitMerge, KeyRound, LayoutDashboard, Loader2, Rocket, ScrollText, Server,
} from "lucide-react";
import { cn } from "@/lib/utils";
import { api, GitLabDiscoveredGroup, GitLabDiscoveredGroupList, GitLabGroupConfigList, SystemContextRead } from "@/lib/api";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Button } from "@/components/ui/button";
import { Popover, PopoverContent, PopoverTrigger } from "@/components/ui/popover";

const nav = [
  { to: "/", label: "Resumo", icon: LayoutDashboard, end: true },
  { to: "/aplicacoes", label: "Aplicações", icon: Boxes },
  { to: "/novo-deploy", label: "Novo Deploy", icon: Rocket },
  { to: "/credenciais", label: "Credenciais", icon: KeyRound },
  { to: "/pipelines", label: "Pipelines", icon: GitBranch },
  { to: "/gitops", label: "GitOps", icon: GitMerge },
  { to: "/ambientes", label: "Ambientes", icon: Server },
  { to: "/eventos", label: "Eventos", icon: ScrollText },
];

export function AppLayout({ children }: { children: React.ReactNode }) {
  const { pathname } = useLocation();
  const current = nav.find(n => (n.end ? pathname === n.to : pathname.startsWith(n.to)));
  const contextQuery = useQuery({
    queryKey: ["system-context"],
    queryFn: () => api<SystemContextRead>("/api/system/context"),
    staleTime: 60_000,
  });
  const context = contextQuery.data;
  const clusterLabel = context?.ingress_node_hostname
    ? `Node: ${context.ingress_node_hostname}`
    : context?.ingress_domain
      ? `Ingress: ${context.ingress_domain}`
      : "Ambiente local";
  return (
    <div className="flex min-h-screen w-full bg-background">
      <aside className="fixed inset-y-0 left-0 z-30 flex w-60 flex-col bg-sidebar text-sidebar-foreground border-r border-sidebar-border">
        <div className="flex h-14 items-center gap-2 px-4 border-b border-sidebar-border">
          <div className="flex h-8 w-8 items-center justify-center rounded-md bg-sidebar-primary/15 ring-1 ring-sidebar-primary/40">
            <Cloud className="h-4 w-4 text-sidebar-primary" />
          </div>
          <div className="leading-tight">
            <div className="text-sm font-semibold text-sidebar-accent-foreground">DeployHub</div>
            <div className="text-[10px] uppercase tracking-wider text-sidebar-foreground/60">Portal operacional</div>
          </div>
        </div>
        <nav className="flex-1 overflow-y-auto px-2 py-3">
          <div className="px-2 py-1 text-[10px] font-semibold uppercase tracking-wider text-sidebar-foreground/50">
            Operação
          </div>
          {nav.map((item) => (
            <NavLink
              key={item.to}
              to={item.to}
              end={item.end}
              className={({ isActive }) =>
                cn(
                  "group flex items-center gap-2.5 rounded-md px-2.5 py-2 text-sm transition-colors",
                  isActive
                    ? "bg-sidebar-accent text-sidebar-accent-foreground border-l-2 border-sidebar-primary pl-2"
                    : "text-sidebar-foreground hover:bg-sidebar-accent/60 hover:text-sidebar-accent-foreground"
                )
              }
            >
              <item.icon className="h-4 w-4 shrink-0" />
              <span className="truncate">{item.label}</span>
            </NavLink>
          ))}
        </nav>
        <div className="border-t border-sidebar-border p-3 text-xs text-sidebar-foreground/70">
          <div className="flex items-center justify-between">
            <span><span className="text-sidebar-accent-foreground mono">{clusterLabel}</span></span>
            <span className="inline-flex items-center gap-1">
              <span className="h-1.5 w-1.5 rounded-full bg-success animate-pulse-dot" />
              <span>{context?.env ?? "local"}</span>
            </span>
          </div>
          <div className="mt-1 mono text-[10px] text-sidebar-foreground/50">{context?.ingress_domain ?? "contexto nao carregado"}</div>
        </div>
      </aside>

      <div className="flex flex-1 flex-col pl-60">
        <header className="sticky top-0 z-20 flex h-14 items-center justify-between border-b border-border bg-card/90 backdrop-blur px-6">
          <div>
            <div className="text-[11px] uppercase tracking-wider text-muted-foreground">DeployHub</div>
            <h1 className="text-sm font-semibold text-foreground">{current?.label ?? "Página"}</h1>
          </div>
          <div className="flex items-center gap-3">
            <GitLabGroupNotifications />
            <div className="flex items-center gap-2 text-xs">
              <div className="h-7 w-7 rounded-full bg-primary/15 text-primary flex items-center justify-center font-semibold">DH</div>
              <div className="leading-tight hidden sm:block">
                <div className="font-medium">Operador</div>
                <div className="text-muted-foreground text-[10px]">Sessão local</div>
              </div>
            </div>
          </div>
        </header>
        <main className="flex-1 px-6 py-6">{children}</main>
      </div>
    </div>
  );
}

function GitLabGroupNotifications() {
  const queryClient = useQueryClient();
  const discoveredQuery = useQuery({
    queryKey: ["gitlab-discovered-groups"],
    queryFn: () => api<GitLabDiscoveredGroupList>("/api/credentials/gitlab/discovered-groups"),
    refetchInterval: 30_000,
    retry: false,
  });
  const groupsQuery = useQuery({
    queryKey: ["gitlab-groups"],
    queryFn: () => api<GitLabGroupConfigList>("/api/credentials/gitlab/groups"),
    staleTime: 30_000,
    retry: false,
  });
  const addMutation = useMutation({
    mutationFn: (group: GitLabDiscoveredGroup) => {
      const current = groupsQuery.data;
      if (!current) throw new Error("Configuração GitLab ainda não carregada.");
      return api<GitLabGroupConfigList>("/api/credentials/gitlab/groups", {
        method: "PUT",
        body: JSON.stringify({
          primary_group_id: current.primary_group_id,
          groups: [
            ...current.groups,
            {
              group_id: group.group_id,
              name: group.full_path ?? group.name,
              description: group.description ?? "Descoberto automaticamente no GitLab",
            },
          ],
        }),
      });
    },
    onSuccess: async () => {
      await queryClient.invalidateQueries({ queryKey: ["gitlab-groups"] });
      await queryClient.invalidateQueries({ queryKey: ["gitlab-discovered-groups"] });
      await queryClient.invalidateQueries({ queryKey: ["credentials"] });
    },
  });
  const groups = discoveredQuery.data?.items ?? [];
  const count = groups.length;

  return (
    <Popover>
      <PopoverTrigger asChild>
        <Button variant="ghost" size="sm" className="relative h-8 w-8 px-0" title="Notificações">
          <Bell className="h-4 w-4" />
          {count > 0 && (
            <span className="absolute -right-0.5 -top-0.5 flex h-4 min-w-4 items-center justify-center rounded-full bg-destructive px-1 text-[10px] font-semibold text-destructive-foreground">
              {count}
            </span>
          )}
        </Button>
      </PopoverTrigger>
      <PopoverContent align="end" className="w-96 p-0">
        <div className="border-b border-border px-4 py-3">
          <div className="text-sm font-semibold">Notificações</div>
          <div className="text-[11px] text-muted-foreground">Descoberta de grupos GitLab acessíveis ao token.</div>
        </div>
        <div className="max-h-[360px] overflow-y-auto p-2">
          {discoveredQuery.isError ? (
            <div className="rounded-md border border-warning/40 bg-warning/10 px-3 py-2 text-xs text-warning">
              Não foi possível verificar grupos GitLab.
            </div>
          ) : discoveredQuery.isLoading ? (
            <div className="flex items-center gap-2 px-2 py-6 text-xs text-muted-foreground">
              <Loader2 className="h-3.5 w-3.5 animate-spin" /> Verificando GitLab...
            </div>
          ) : count === 0 ? (
            <div className="px-2 py-6 text-center text-xs text-muted-foreground">
              Nenhum grupo novo encontrado.
            </div>
          ) : (
            groups.map((group) => (
              <div key={group.group_id} className="rounded-md border border-border p-3">
                <div className="flex items-start justify-between gap-3">
                  <div className="min-w-0">
                    <div className="truncate text-sm font-medium">{group.full_path ?? group.name}</div>
                    <div className="mono mt-0.5 text-[11px] text-muted-foreground">group_id {group.group_id}</div>
                  </div>
                  <Button
                    size="sm"
                    className="h-7 shrink-0 text-xs"
                    onClick={() => addMutation.mutate(group)}
                    disabled={addMutation.isPending || !groupsQuery.data}
                  >
                    {addMutation.isPending ? <Loader2 className="h-3 w-3 animate-spin" /> : null}
                    Adicionar
                  </Button>
                </div>
                {group.description && (
                  <div className="mt-2 line-clamp-2 text-[11px] text-muted-foreground">{group.description}</div>
                )}
              </div>
            ))
          )}
        </div>
      </PopoverContent>
    </Popover>
  );
}
