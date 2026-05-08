import { AppLayout } from "@/components/AppLayout";
import { PageHeader, Section } from "@/components/PageHeader";
import { StatusBadge } from "@/components/StatusBadge";
import { Button } from "@/components/ui/button";
import {
  api,
  ApplicationRead,
  DeployResponse,
  DeploymentEventRead,
  listFromPage,
  normalizeBadge,
  Paginated,
  relativeTime,
} from "@/lib/api";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Activity, AlertTriangle, CheckCircle2, CircleDashed, ExternalLink, Loader2, Play, RotateCw, XCircle } from "lucide-react";
import { useEffect, useMemo, useState } from "react";

const eventLabels: Record<string, string> = {
  deploy_start: "Início",
  source_resolved: "GitLab origem",
  kubeforge: "KubeForge",
  runtime_secret: "Secrets",
  source_commit: "Commit CI",
  image_build: "Pipeline GitLab",
  image_publish: "Imagem Harbor",
  gitops_commit: "GitOps",
  argocd_sync: "ArgoCD",
  materialize: "Materializado",
  deploy: "Deploy",
  promote: "Promoção",
  rollback: "Rollback",
  preflight: "Preflight",
};

const phaseOrder = [
  "deploy_start",
  "source_resolved",
  "kubeforge",
  "runtime_secret",
  "source_commit",
  "image_build",
  "image_publish",
  "gitops_commit",
  "argocd_sync",
  "materialize",
];

const activeStatuses = new Set(["deploying", "pending", "started", "running"]);

export default function Pipelines() {
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [startError, setStartError] = useState<string | null>(null);
  const queryClient = useQueryClient();
  const appsQuery = useQuery({
    queryKey: ["apps", "pipelines"],
    queryFn: () => api<ApplicationRead[] | Paginated<ApplicationRead>>("/api/apps?page=1&page_size=100"),
    refetchInterval: 5000,
  });
  const apps = listFromPage(appsQuery.data);
  const selectedApp = apps.find((app) => app.id === selectedId) ?? apps[0];

  useEffect(() => {
    if (!selectedId && apps[0]) setSelectedId(apps[0].id);
  }, [apps, selectedId]);

  const eventsQuery = useQuery({
    queryKey: ["app-events", "pipeline", selectedApp?.id],
    queryFn: () => api<Paginated<DeploymentEventRead>>(`/api/apps/${selectedApp?.id}/events?page=1&page_size=50`),
    enabled: Boolean(selectedApp?.id),
    refetchInterval: 3000,
  });
  const statusQuery = useQuery({
    queryKey: ["app-status", "pipeline", selectedApp?.id],
    queryFn: () => api(`/api/apps/${selectedApp?.id}/status`),
    enabled: Boolean(selectedApp?.id),
    retry: false,
    refetchInterval: 7000,
  });

  const events = eventsQuery.data?.items ?? [];
  const latestByType = useMemo(() => latestEventsByType(events), [events]);
  const failure = useMemo(() => latestFailure(events, selectedApp), [events, selectedApp]);
  const progress = useMemo(() => publicationProgress(selectedApp, latestByType), [selectedApp, latestByType]);
  const imageApps = apps.filter((app) => app.image_repository);
  const isRefreshing = appsQuery.isFetching || eventsQuery.isFetching || statusQuery.isFetching;
  const startDeployMutation = useMutation({
    mutationFn: () =>
      api<DeployResponse>(`/api/apps/${selectedApp?.id}/deploy`, {
        method: "POST",
        body: JSON.stringify({}),
      }),
    onMutate: () => setStartError(null),
    onSuccess: async () => {
      await queryClient.invalidateQueries({ queryKey: ["apps"] });
      await queryClient.invalidateQueries({ queryKey: ["app-events"] });
    },
    onError: (error) => {
      setStartError(error instanceof Error ? error.message : "Falha ao iniciar deploy.");
      appsQuery.refetch();
      eventsQuery.refetch();
    },
  });
  const canStart = Boolean(selectedApp) && selectedApp?.status !== "deploying" && !startDeployMutation.isPending;

  return (
    <AppLayout>
      <PageHeader
        title="Publicação"
        description="Acompanhamento da materialização, pipeline GitLab, imagem Harbor, GitOps e ArgoCD."
        actions={
          <div className="flex gap-2">
            <Button variant="outline" size="sm" onClick={() => { appsQuery.refetch(); eventsQuery.refetch(); statusQuery.refetch(); }}>
              <RotateCw className="h-3.5 w-3.5" />
              Atualizar
            </Button>
            <Button size="sm" disabled={!canStart} onClick={() => startDeployMutation.mutate()}>
              {startDeployMutation.isPending ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <Play className="h-3.5 w-3.5" />}
              Start deploy
            </Button>
          </div>
        }
      />

      <div className="mb-4 grid gap-3 md:grid-cols-4">
        <Kpi label="Aplicação" value={selectedApp?.name ?? "-"} />
        <Kpi label="Status atual" value={selectedApp?.status ?? "-"} badge />
        <Kpi label="Imagem publicada" value={selectedApp?.image_repository ? "sim" : "não"} badgeVariant={selectedApp?.image_repository ? "success" : "pending"} />
        <Kpi label="Atualização" value={isRefreshing ? "consultando" : relativeTime(selectedApp?.updated_at ?? selectedApp?.created_at)} badgeVariant={isRefreshing ? "running" : "info"} />
      </div>

      <Section title="Progresso do deploy" description={progress.description}>
        <div className="flex flex-col gap-3 md:flex-row md:items-center">
          <div className="flex-1">
            <div className="mb-2 flex items-center justify-between gap-4">
              <div className="flex items-center gap-2">
                <StatusBadge variant={progress.variant as any}>{progress.label}</StatusBadge>
                <span className="text-sm text-muted-foreground">{progress.currentPhase}</span>
              </div>
              <span className="mono text-sm font-semibold">{progress.percent}%</span>
            </div>
            <div className="h-3 overflow-hidden rounded-full bg-muted">
              <div
                className={`h-full rounded-full transition-all duration-500 ${progress.variant === "failed" ? "bg-destructive" : progress.variant === "success" ? "bg-success" : "bg-info"}`}
                style={{ width: `${progress.percent}%` }}
              />
            </div>
          </div>
          <Button className="md:w-[150px]" disabled={!canStart} onClick={() => startDeployMutation.mutate()}>
            {startDeployMutation.isPending ? <Loader2 className="h-4 w-4 animate-spin" /> : <Play className="h-4 w-4" />}
            Start
          </Button>
        </div>
        {startError && (
          <div className="mt-3 rounded-md border border-destructive/40 bg-destructive/10 px-3 py-2 text-xs text-destructive">
            {startError}
          </div>
        )}
      </Section>

      {failure && <FailurePanel failure={failure} app={selectedApp} />}

      <div className="grid gap-4 lg:grid-cols-[360px_1fr]">
        <Section title="Aplicações" description="selecione uma aplicação para ver o fluxo">
          <ul className="space-y-2">
            {apps.map((app) => (
              <li key={app.id}>
                <button
                  type="button"
                  onClick={() => setSelectedId(app.id)}
                  className={`w-full rounded-md border px-3 py-2 text-left transition-colors ${selectedApp?.id === app.id ? "border-primary bg-primary/5" : "border-border hover:bg-muted/50"}`}
                >
                  <div className="flex items-center justify-between gap-3">
                    <div className="min-w-0">
                      <div className="truncate text-sm font-medium">{app.name}</div>
                      <div className="mono truncate text-[11px] text-muted-foreground">{app.source_git_url}</div>
                    </div>
                    <StatusBadge variant={normalizeBadge(app.status) as any}>{app.status}</StatusBadge>
                  </div>
                  <div className="mt-1 flex items-center justify-between gap-3 text-[11px] text-muted-foreground">
                    <span>Atualizado {relativeTime(app.updated_at ?? app.created_at)}</span>
                    <span className="mono">{app.image_repository ? "imagem ok" : "sem imagem"}</span>
                  </div>
                </button>
              </li>
            ))}
            {!appsQuery.isLoading && apps.length === 0 && (
              <li className="py-10 text-center text-sm text-muted-foreground">Nenhuma aplicação cadastrada.</li>
            )}
          </ul>
        </Section>

        <div className="space-y-4">
          <Section
            title="Linha do tempo da publicação"
            description={selectedApp ? `${selectedApp.name} · ${selectedApp.sid}` : "nenhuma aplicação selecionada"}
          >
            <ol className="grid gap-2 md:grid-cols-2 xl:grid-cols-5">
              {phaseOrder.map((phase) => (
                <PhaseCard key={phase} phase={phase} event={latestByType.get(phase)} app={selectedApp} />
              ))}
            </ol>
          </Section>

          <div className="grid gap-4 lg:grid-cols-2">
            <Section title="Eventos recentes" description="atualiza automaticamente durante a publicação">
              <ol className="max-h-[360px] space-y-2 overflow-auto pr-1">
                {events.map((event) => (
                  <li key={event.id} className="rounded-md border border-border px-3 py-2">
                    <div className="flex items-center justify-between gap-2">
                      <StatusBadge variant={normalizeBadge(event.status) as any} dot={false}>
                        {eventLabels[event.event_type] ?? event.event_type}
                      </StatusBadge>
                      <span className="mono text-[11px] text-muted-foreground">{relativeTime(event.timestamp)}</span>
                    </div>
                    <div className="mt-1 text-sm">{event.error_message ?? event.image_tag ?? event.status}</div>
                    <div className="mt-1 mono text-[11px] text-muted-foreground">
                      {event.environment || "dev"} {event.git_commit_sha ? `· ${event.git_commit_sha.slice(0, 8)}` : ""}
                    </div>
                  </li>
                ))}
                {!eventsQuery.isLoading && events.length === 0 && (
                  <li className="py-10 text-center text-sm text-muted-foreground">
                    Ainda não há eventos de publicação para esta aplicação.
                  </li>
                )}
              </ol>
            </Section>

            <Section title="Imagem e destinos" description="o que já foi produzido para runtime">
              <dl className="space-y-2 text-sm">
                <Row k="Imagem da aplicação" v={<span className="mono text-[11px]">{selectedApp?.image_repository ?? "-"}</span>} />
                <Row k="GitOps" v={<LinkValue value={selectedApp?.gitops_repo_url} />} />
                <Row k="Origem Git" v={<LinkValue value={selectedApp?.source_git_url} />} />
                <Row k="Sessão KubeForge" v={<span className="mono text-[11px]">{selectedApp?.kubeforge_session_id ?? "-"}</span>} />
                <Row k="Apps com imagem" v={<span className="mono">{imageApps.length}</span>} />
              </dl>

              <div className="mt-4 rounded-md border border-border bg-muted/40 p-3 text-xs text-muted-foreground">
                Quando falhar, olhe primeiro o último evento vermelho. Ele indica se o bloqueio está no KubeForge, pipeline GitLab, push no Harbor, GitOps, ArgoCD ou runtime.
              </div>
            </Section>
          </div>
        </div>
      </div>
    </AppLayout>
  );
}

function latestEventsByType(events: DeploymentEventRead[]) {
  const map = new Map<string, DeploymentEventRead>();
  for (const event of events) {
    if (!map.has(event.event_type)) map.set(event.event_type, event);
  }
  return map;
}

function latestFailure(events: DeploymentEventRead[], app?: ApplicationRead) {
  const eventFailure = events.find((event) => normalizeBadge(event.status) === "failed");
  if (eventFailure) return eventFailure;
  if (app?.status === "failed") {
    return {
      id: "app-status-failed",
      app_id: app.id,
      environment: "dev",
      event_type: "deploy",
      status: "failed",
      error_message: "A aplicação está marcada como failed, mas não há evento detalhado recente para esta falha.",
      timestamp: app.updated_at ?? app.created_at,
      image_tag: null,
      triggered_by: app.created_by,
      git_commit_sha: null,
    } satisfies DeploymentEventRead;
  }
  return null;
}

function FailurePanel({ failure, app }: { failure: DeploymentEventRead; app?: ApplicationRead }) {
  const phase = eventLabels[failure.event_type] ?? failure.event_type;
  const suggestions = failureSuggestions(failure);

  return (
    <Section title="Motivo do erro" description={`${app?.name ?? "aplicação"} · ${phase}`}>
      <div className="rounded-md border border-destructive/40 bg-destructive/10 p-4">
        <div className="flex flex-col gap-3 lg:flex-row lg:items-start lg:justify-between">
          <div className="min-w-0">
            <div className="flex items-center gap-2 text-sm font-semibold text-destructive">
              <AlertTriangle className="h-4 w-4" />
              Falha em {phase}
            </div>
            <pre className="mt-3 max-h-[220px] whitespace-pre-wrap rounded-md bg-background/70 p-3 text-xs text-foreground">
              {humanFailureMessage(failure)}
            </pre>
          </div>
          <dl className="grid min-w-[260px] gap-2 text-xs">
            <DiagnosticRow label="Ambiente" value={failure.environment || "dev"} />
            <DiagnosticRow label="Quando" value={relativeTime(failure.timestamp)} />
            <DiagnosticRow label="Commit" value={failure.git_commit_sha?.slice(0, 12) ?? "-"} />
            <DiagnosticRow label="Imagem/tag" value={failure.image_tag ?? app?.image_repository ?? "-"} />
            <DiagnosticRow label="Status app" value={app?.status ?? "-"} />
          </dl>
        </div>
        <div className="mt-4 grid gap-2 md:grid-cols-3">
          {suggestions.map((item) => (
            <div key={item} className="rounded-md border border-border bg-background/70 px-3 py-2 text-xs text-muted-foreground">
              {item}
            </div>
          ))}
        </div>
      </div>
    </Section>
  );
}

function DiagnosticRow({ label, value }: { label: string; value: string }) {
  return (
    <div className="flex items-center justify-between gap-3 border-b border-destructive/20 pb-1">
      <dt className="text-muted-foreground">{label}</dt>
      <dd className="mono truncate text-right">{value}</dd>
    </div>
  );
}

function failureSuggestions(failure: DeploymentEventRead) {
  const message = `${failure.event_type} ${failure.error_message ?? ""}`.toLowerCase();
  if (message.includes("kubeforge")) {
    return ["Verificar sessão KubeForge", "Confirmar acesso ao repositório GitLab", "Reexecutar análise se a sessão expirou"];
  }
  if (message.includes("pipeline") || message.includes("runner") || message.includes("image_build")) {
    return ["Abrir pipeline no GitLab", "Verificar runner disponível", "Checar variáveis HARBOR_* e secrets da aplicação"];
  }
  if (message.includes("harbor") || message.includes("image")) {
    return ["Confirmar robot account Harbor", "Verificar push da imagem", "Checar projeto Harbor e tag gerada"];
  }
  if (message.includes("argocd") || message.includes("gitops")) {
    return ["Verificar aplicação ArgoCD", "Conferir commit GitOps", "Checar permissão do token ArgoCD"];
  }
  if (message.includes("secret") || message.includes("credential")) {
    return ["Verificar credenciais runtime", "Conferir Secret no Rancher", "Preencher secrets obrigatórios antes do deploy"];
  }
  return ["Ver eventos recentes abaixo", "Checar integrações em Credenciais", "Reexecutar depois de corrigir o ponto indicado"];
}

function humanFailureMessage(failure: DeploymentEventRead) {
  const message = failure.error_message ?? "Falha registrada sem mensagem detalhada.";
  if (message.includes("'value': ['is invalid']") || message.includes('"value"')) {
    return "GitLab recusou uma variável CI porque o valor é inválido para masked variable. O DeployHub foi ajustado para mascarar apenas chaves sensíveis; tente iniciar o deploy novamente.";
  }
  if (message.includes("Application deployment is already in progress")) {
    return "Já existe um deploy em andamento para esta aplicação. Aguarde a barra finalizar ou atualize a tela.";
  }
  return message;
}

function publicationProgress(app: ApplicationRead | undefined, latestByType: Map<string, DeploymentEventRead>) {
  if (!app) {
    return { percent: 0, label: "sem app", variant: "pending", currentPhase: "Selecione uma aplicação", description: "Nenhuma aplicação selecionada." };
  }
  const failed = [...latestByType.values()].find((event) => normalizeBadge(event.status) === "failed");
  if (failed || app.status === "failed") {
    const index = Math.max(phaseOrder.indexOf(failed?.event_type ?? "deploy_start"), 0);
    return {
      percent: Math.max(10, Math.round((index / phaseOrder.length) * 100)),
      label: "falhou",
      variant: "failed",
      currentPhase: failed ? eventLabels[failed.event_type] ?? failed.event_type : "Deploy falhou",
      description: failed?.error_message ?? "O deploy registrou falha. Veja os eventos recentes.",
    };
  }
  if (["materialized", "deployed"].includes(app.status)) {
    return { percent: 100, label: "concluído", variant: "success", currentPhase: "Aplicação publicada", description: "Materialização concluída para a aplicação selecionada." };
  }
  let score = 0;
  let currentPhase = "Não iniciado";
  for (const phase of phaseOrder) {
    const event = latestByType.get(phase);
    if (!event) break;
    currentPhase = eventLabels[phase] ?? phase;
    const badge = normalizeBadge(event.status);
    if (badge === "success" || badge === "warning") {
      score += 1;
      continue;
    }
    if (badge === "running" || event.status === "started") {
      score += 0.5;
      break;
    }
    break;
  }
  const percent = Math.min(99, Math.round((score / phaseOrder.length) * 100));
  if (percent === 0) {
    return { percent, label: "não iniciado", variant: "pending", currentPhase, description: "Clique em Start deploy para iniciar a publicação." };
  }
  return { percent, label: "em andamento", variant: "running", currentPhase, description: "Deploy iniciado. A barra avança conforme os eventos chegam do backend." };
}

function PhaseCard({ phase, event, app }: { phase: string; event?: DeploymentEventRead; app?: ApplicationRead }) {
  const status = event?.status ?? inferPhaseStatus(phase, app);
  const variant = normalizeBadge(status) as any;
  const Icon = status === "failed" ? XCircle : status === "success" ? CheckCircle2 : activeStatuses.has(status) ? Activity : CircleDashed;

  return (
    <li className="rounded-md border border-border bg-card p-3">
      <div className="flex items-center justify-between gap-2">
        <Icon className={`h-4 w-4 ${activeStatuses.has(status) ? "animate-pulse text-info" : "text-muted-foreground"}`} />
        <StatusBadge variant={variant} dot={false}>{statusLabel(status)}</StatusBadge>
      </div>
      <div className="mt-3 text-sm font-medium">{eventLabels[phase] ?? phase}</div>
      <div className="mt-1 min-h-8 text-xs text-muted-foreground">
        {event?.error_message ?? phaseHint(phase)}
      </div>
    </li>
  );
}

function inferPhaseStatus(phase: string, app?: ApplicationRead) {
  if (!app) return "pending";
  if (app.status === "failed") return phase === "deploy" ? "failed" : "pending";
  if (app.status === "deploying" && phase === "deploy_start") return "started";
  if (app.image_repository && ["image_build", "image_publish"].includes(phase)) return "success";
  if (app.gitops_repo_url && ["gitops_commit", "argocd_sync", "materialize"].includes(phase)) return "success";
  return "pending";
}

function phaseHint(phase: string) {
  const hints: Record<string, string> = {
    deploy_start: "Aguardando início.",
    source_resolved: "Localiza projeto GitLab da aplicação.",
    kubeforge: "Gera manifestos Kubernetes.",
    runtime_secret: "Prepara credenciais e Secret.",
    source_commit: "Atualiza CI no repositório da aplicação.",
    image_build: "Executa pipeline e build da imagem.",
    image_publish: "Confirma imagem no Harbor.",
    gitops_commit: "Publica manifestos GitOps.",
    argocd_sync: "Sincroniza runtime pelo ArgoCD.",
    materialize: "Cadastro final no DeployHub.",
  };
  return hints[phase] ?? "Aguardando etapa.";
}

function statusLabel(status: string) {
  const labels: Record<string, string> = {
    started: "iniciado",
    pending: "pendente",
    running: "rodando",
    success: "ok",
    failed: "falhou",
    warning: "atenção",
    skipped: "skip",
    canceled: "cancelado",
  };
  return labels[status] ?? status;
}

function Kpi({ label, value, badge, badgeVariant }: { label: string; value: string; badge?: boolean; badgeVariant?: string }) {
  return (
    <div className="rounded-lg border border-border bg-card p-4">
      <div className="text-xs text-muted-foreground">{label}</div>
      <div className="mt-2">
        {badge || badgeVariant ? <StatusBadge variant={(badgeVariant ?? normalizeBadge(value)) as any}>{value}</StatusBadge> : <div className="mono truncate text-sm font-medium">{value}</div>}
      </div>
    </div>
  );
}

function Row({ k, v }: { k: string; v: React.ReactNode }) {
  return (
    <div className="flex items-center justify-between gap-4 border-b border-border/60 pb-1.5">
      <dt className="shrink-0 text-xs text-muted-foreground">{k}</dt>
      <dd className="min-w-0 text-right">{v}</dd>
    </div>
  );
}

function LinkValue({ value }: { value?: string | null }) {
  if (!value) return <span className="mono text-[11px] text-muted-foreground">-</span>;
  return (
    <a href={value} target="_blank" rel="noreferrer" className="mono inline-flex max-w-[360px] items-center justify-end gap-1 truncate text-[11px] text-primary hover:underline">
      <span className="truncate">{value}</span>
      <ExternalLink className="h-3 w-3 shrink-0" />
    </a>
  );
}
