import { AppLayout } from "@/components/AppLayout";
import { PageHeader, Section } from "@/components/PageHeader";
import { StatusBadge } from "@/components/StatusBadge";
import {
  AlertDialog,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogHeader,
  AlertDialogTitle,
  AlertDialogTrigger,
} from "@/components/ui/alert-dialog";
import { Button } from "@/components/ui/button";
import {
  api,
  ApplicationRead,
  ApplicationStatusRead,
  DeleteApplicationResponse,
  DeploymentEventRead,
  DeploymentPreflightRead,
  normalizeBadge,
  Paginated,
  relativeTime,
} from "@/lib/api";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { AlertTriangle, ArrowLeft, ExternalLink, GitBranch, Loader2, Package, Server, ShieldCheck, Trash2 } from "lucide-react";
import { Link, useNavigate, useParams } from "react-router-dom";

export default function AplicacaoDetalhe() {
  const { appId } = useParams();
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const [deleteError, setDeleteError] = useState<string | null>(null);
  const appQuery = useQuery({
    queryKey: ["app", appId],
    queryFn: () => api<ApplicationRead>(`/api/apps/${appId}`),
    enabled: Boolean(appId),
    retry: false,
  });
  const app = appQuery.data;
  const statusQuery = useQuery({
    queryKey: ["app-status", app?.id],
    queryFn: () => api<ApplicationStatusRead>(`/api/apps/${app?.id}/status`),
    enabled: Boolean(app?.id),
    retry: false,
  });
  const preflightQuery = useQuery({
    queryKey: ["app-preflight", app?.id],
    queryFn: () => api<DeploymentPreflightRead>(`/api/apps/${app?.id}/preflight`),
    enabled: Boolean(app?.id),
    retry: false,
  });
  const eventsQuery = useQuery({
    queryKey: ["app-events", app?.id],
    queryFn: () => api<Paginated<DeploymentEventRead>>(`/api/apps/${app?.id}/events?page=1&page_size=12`),
    enabled: Boolean(app?.id),
    retry: false,
  });

  const status = statusQuery.data;
  const preflight = preflightQuery.data;
  const events = eventsQuery.data?.items ?? [];
  const contract = preflight?.contract ?? app?.deploy_contract;
  const deleteMutation = useMutation({
    mutationFn: () =>
      api<DeleteApplicationResponse>(
        `/api/apps/${appId}?verbose=true&strict=true&preserve_gitlab=true`,
        { method: "DELETE" },
      ),
    onSuccess: async () => {
      await queryClient.cancelQueries({ queryKey: ["app", appId] });
      await queryClient.cancelQueries({ queryKey: ["app-status", appId] });
      await queryClient.cancelQueries({ queryKey: ["app-preflight", appId] });
      await queryClient.cancelQueries({ queryKey: ["app-events", appId] });
      queryClient.removeQueries({ queryKey: ["app", appId] });
      queryClient.removeQueries({ queryKey: ["app-status", appId] });
      queryClient.removeQueries({ queryKey: ["app-preflight", appId] });
      queryClient.removeQueries({ queryKey: ["app-events", appId] });
      await queryClient.invalidateQueries({ queryKey: ["apps"] });
      navigate("/aplicacoes");
    },
    onError: (error) => {
      setDeleteError(error instanceof Error ? prettifyDeleteError(error.message) : "Falha ao excluir aplicação.");
    },
  });

  if (appQuery.isLoading) {
    return (
      <AppLayout>
        <PageHeader title="Aplicação" description="Carregando dados da aplicação..." />
      </AppLayout>
    );
  }

  if (!app) {
    return (
      <AppLayout>
        <PageHeader
          title="Aplicação não encontrada"
          actions={<Button variant="outline" size="sm" asChild><Link to="/aplicacoes"><ArrowLeft className="h-3.5 w-3.5 mr-1" />Voltar</Link></Button>}
        />
      </AppLayout>
    );
  }

  const stack = [app.language, app.framework].filter(Boolean).join(" / ") || "stack nao detectada";
  const port = contract?.port ?? app.detected_port ?? "-";
  const namespace = contract?.namespace ?? app.sid;

  return (
    <AppLayout>
      <PageHeader
        title={app.name}
        description={`${app.sid} · ${stack}`}
        actions={
          <>
            <Button variant="outline" size="sm" asChild>
              <Link to="/aplicacoes"><ArrowLeft className="h-3.5 w-3.5 mr-1" />Aplicações</Link>
            </Button>
            <AlertDialog onOpenChange={(open) => open && setDeleteError(null)}>
              <AlertDialogTrigger asChild>
                <Button variant="destructive" size="sm">
                  <Trash2 className="h-3.5 w-3.5" />
                  Excluir
                </Button>
              </AlertDialogTrigger>
              <AlertDialogContent>
                <AlertDialogHeader>
                  <AlertDialogTitle className="flex items-center gap-2">
                    <AlertTriangle className="h-5 w-5 text-destructive" />
                    Excluir {app.name}?
                  </AlertDialogTitle>
                  <AlertDialogDescription>
                    Esta ação remove a aplicação do DeployHub e tenta limpar os recursos externos:
                    cards/apps do ArgoCD, repositório de imagem no Harbor e namespaces no Rancher.
                    O Git/GitLab será preservado.
                  </AlertDialogDescription>
                </AlertDialogHeader>
                <div className="rounded-md border border-border bg-muted/40 p-3 text-xs text-muted-foreground">
                  A exclusão roda em modo estrito. Se ArgoCD, Harbor ou Rancher falharem, o cadastro local fica preservado para nova tentativa.
                </div>
                {deleteError && (
                  <div className="whitespace-pre-wrap rounded-md border border-destructive/40 bg-destructive/10 p-3 text-xs text-destructive">
                    {deleteError}
                  </div>
                )}
                <AlertDialogFooter>
                  <AlertDialogCancel disabled={deleteMutation.isPending}>Cancelar</AlertDialogCancel>
                  <Button
                    variant="destructive"
                    onClick={() => deleteMutation.mutate()}
                    disabled={deleteMutation.isPending}
                  >
                    {deleteMutation.isPending ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <Trash2 className="h-3.5 w-3.5" />}
                    Excluir aplicação
                  </Button>
                </AlertDialogFooter>
              </AlertDialogContent>
            </AlertDialog>
            <Button size="sm" asChild>
              <Link to={`/novo-deploy/preflight`}>Preflight</Link>
            </Button>
          </>
        }
      />

      <div className="mb-6 grid grid-cols-2 gap-3 md:grid-cols-4">
        <Kpi icon={Server} label="Status" value={app.status} badge />
        <Kpi icon={Package} label="Imagem" value={app.image_repository ? "publicada" : "pendente"} badgeVariant={app.image_repository ? "success" : "pending"} />
        <Kpi icon={GitBranch} label="Branch" value={app.source_branch} />
        <Kpi icon={ShieldCheck} label="Preflight" value={preflight?.ready ? "pronto" : "pendente"} badgeVariant={preflight?.ready ? "success" : "warning"} />
      </div>

      <div className="grid gap-4 lg:grid-cols-3">
        <div className="lg:col-span-2">
          <Section title="Dados da aplicação" description="Identificação e origem cadastradas no DeployHub">
            <div className="grid gap-3 text-sm md:grid-cols-2">
              <Info label="Nome" value={app.name} />
              <Info label="SID" value={app.sid} />
              <Info label="Namespace" value={namespace} />
              <Info label="Porta" value={String(port)} />
              <Info label="Linguagem" value={app.language ?? "-"} />
              <Info label="Framework" value={app.framework ?? "-"} />
              <Info label="Criado por" value={app.created_by ?? "sistema"} />
              <Info label="Atualizado" value={relativeTime(app.updated_at ?? app.created_at)} />
            </div>
          </Section>

          <Section title="Repositórios e imagem">
            <div className="space-y-3 text-sm">
              <LinkRow label="Origem Git" value={app.source_git_url} />
              <LinkRow label="GitOps" value={app.gitops_repo_url ?? "-"} />
              <Info label="Imagem Harbor" value={app.image_repository ?? "-"} />
              <Info label="Sessão KubeForge" value={app.kubeforge_session_id ?? "-"} />
            </div>
          </Section>

          <Section title="Ambientes" description={statusQuery.error ? "Status externo indisponível no momento" : "Status retornado pelas integrações configuradas"}>
            {statusQuery.error && <InlineError message={statusQuery.error.message} />}
            <div className="overflow-x-auto -mx-4">
              <table className="w-full text-sm">
                <thead className="bg-muted/40 text-xs text-muted-foreground">
                  <tr>
                    <th className="text-left font-medium px-4 py-2">Ambiente</th>
                    <th className="text-left font-medium px-3 py-2">Namespace</th>
                    <th className="text-left font-medium px-3 py-2">Sync</th>
                    <th className="text-left font-medium px-3 py-2">Health</th>
                    <th className="text-left font-medium px-3 py-2">Tag</th>
                    <th className="text-left font-medium px-3 py-2">Ingress</th>
                  </tr>
                </thead>
                <tbody>
                  {(status?.environments ?? defaultEnvs(app.sid, namespace)).map((env) => (
                    <tr key={env.name} className="data-row">
                      <td className="px-4 py-2.5 mono uppercase text-xs">{env.name}</td>
                      <td className="px-3 py-2.5 mono text-xs">{env.namespace}</td>
                      <td className="px-3 py-2.5"><StatusBadge variant={normalizeBadge(env.sync_status ?? "pending") as any}>{env.sync_status ?? "pendente"}</StatusBadge></td>
                      <td className="px-3 py-2.5"><StatusBadge variant={normalizeBadge(env.health_status ?? "pending") as any}>{env.health_status ?? "pendente"}</StatusBadge></td>
                      <td className="px-3 py-2.5 mono text-xs">{env.current_image_tag ?? "-"}</td>
                      <td className="px-3 py-2.5 mono text-xs">{env.ingress_host ?? "-"}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </Section>
        </div>

        <div>
          <Section title="Contrato de deploy">
            <div className="space-y-2 text-sm">
              <Info label="Perfil" value={contract?.deploy_profile ?? "-"} compact />
              <Info label="Estratégia" value={(contract as any)?.deploy_strategy ?? "-"} compact />
              <Info label="Ingress host" value={contract?.ingress_host ?? "-"} compact />
              <Info label="Secrets requeridos" value={((contract as any)?.required_secrets ?? preflight?.required_secrets ?? []).join(", ") || "-"} compact />
            </div>
          </Section>

          <Section title="Preflight">
            {preflightQuery.error && <InlineError message={preflightQuery.error.message} />}
            <div className="space-y-3 text-sm">
              <div className="flex items-center justify-between">
                <span className="text-muted-foreground">Pronto</span>
                <StatusBadge variant={preflight?.ready ? "success" : "warning"}>{preflight?.ready ? "sim" : "não"}</StatusBadge>
              </div>
              <List label="Configuração ausente" items={preflight?.missing_config ?? []} />
              <List label="Bloqueios" items={preflight?.blockers ?? []} />
              <List label="Avisos" items={preflight?.warnings ?? []} />
            </div>
          </Section>

          <Section title="Últimos eventos">
            <ul className="space-y-2">
              {events.map((event) => (
                <li key={event.id} className="rounded-md border border-border px-3 py-2 text-xs">
                  <div className="flex items-center justify-between gap-2">
                    <StatusBadge variant={normalizeBadge(event.status) as any} dot={false}>{event.event_type}</StatusBadge>
                    <span className="mono text-muted-foreground">{relativeTime(event.timestamp)}</span>
                  </div>
                  <div className="mt-1 text-sm">{event.error_message ?? event.image_tag ?? event.status}</div>
                  <div className="mt-1 mono text-[11px] text-muted-foreground">{event.environment} · {event.triggered_by ?? "sistema"}</div>
                </li>
              ))}
              {!eventsQuery.isLoading && events.length === 0 && (
                <li className="py-6 text-center text-sm text-muted-foreground">Nenhum evento registrado para esta aplicação.</li>
              )}
            </ul>
          </Section>
        </div>
      </div>
    </AppLayout>
  );
}

function Kpi({ icon: Icon, label, value, badge, badgeVariant }: { icon: typeof Server; label: string; value: string; badge?: boolean; badgeVariant?: string }) {
  return (
    <div className="rounded-lg border border-border bg-card p-4">
      <div className="flex items-center justify-between">
        <span className="text-xs text-muted-foreground">{label}</span>
        <Icon className="h-4 w-4 text-muted-foreground" />
      </div>
      <div className="mt-3">
        {badge || badgeVariant ? <StatusBadge variant={(badgeVariant ?? normalizeBadge(value)) as any}>{value}</StatusBadge> : <div className="mono truncate text-sm font-medium">{value}</div>}
      </div>
    </div>
  );
}

function Info({ label, value, compact }: { label: string; value: string; compact?: boolean }) {
  return (
    <div className={compact ? "flex items-center justify-between gap-3 border-b border-border/60 pb-1.5" : ""}>
      <div className="text-xs text-muted-foreground">{label}</div>
      <div className="mono truncate text-sm">{value}</div>
    </div>
  );
}

function LinkRow({ label, value }: { label: string; value: string }) {
  const isUrl = value.startsWith("http");
  return (
    <div>
      <div className="text-xs text-muted-foreground">{label}</div>
      {isUrl ? (
        <a href={value} target="_blank" rel="noreferrer" className="mono inline-flex max-w-full items-center gap-1 truncate text-sm text-primary hover:underline">
          <span className="truncate">{value}</span><ExternalLink className="h-3 w-3 shrink-0" />
        </a>
      ) : (
        <div className="mono truncate text-sm">{value}</div>
      )}
    </div>
  );
}

function List({ label, items }: { label: string; items: string[] }) {
  if (!items.length) return null;
  return (
    <div>
      <div className="mb-1 text-xs text-muted-foreground">{label}</div>
      <ul className="space-y-1">
        {items.map((item) => <li key={item} className="rounded bg-muted px-2 py-1 text-xs">{item}</li>)}
      </ul>
    </div>
  );
}

function InlineError({ message }: { message: string }) {
  return <div className="mb-3 rounded-md border border-warning/40 bg-warning/10 px-3 py-2 text-xs text-warning">{message}</div>;
}

function defaultEnvs(sid: string, namespace: string) {
  return (["dev", "hom", "prd"] as const).map((name) => ({
    name,
    namespace: name === "dev" ? namespace : `${sid}-${name}`,
    sync_status: null,
    health_status: null,
    current_image_tag: null,
    ingress_host: null,
    images: [],
  }));
}

function prettifyDeleteError(message: string) {
  try {
    const detail = JSON.parse(message);
    if (detail?.message) {
      const logs = Array.isArray(detail.logs) ? `\n\n${detail.logs.join("\n")}` : "";
      return `${detail.message}${logs}`;
    }
  } catch {
    // Keep the backend message as-is when it is not JSON.
  }
  return message;
}
