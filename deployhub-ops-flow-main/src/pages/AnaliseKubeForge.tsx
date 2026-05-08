import { AppLayout } from "@/components/AppLayout";
import { PageHeader, Section } from "@/components/PageHeader";
import { StatusBadge } from "@/components/StatusBadge";
import { Button } from "@/components/ui/button";
import { api, normalizeBadge, SystemHealthRead } from "@/lib/api";
import { useQuery } from "@tanstack/react-query";
import { AlertTriangle, FileCode, RefreshCw } from "lucide-react";
import { useMemo } from "react";
import { Link } from "react-router-dom";

export default function AnaliseKubeForge() {
  const stored = useMemo(() => {
    try {
      return JSON.parse(sessionStorage.getItem("deployhub:new-deploy") ?? "null");
    } catch {
      return null;
    }
  }, []);
  const analysis = stored?.analysis;
  const healthQuery = useQuery({
    queryKey: ["system-health", "analysis"],
    queryFn: () => api<SystemHealthRead>("/api/system/health"),
  });
  const kubeforge = healthQuery.data?.dependencies.find((item) => item.name === "kubeforge");
  const isFallback = analysis?.session_id?.startsWith("dev-fallback-") || kubeforge?.status === "fallback";
  const statusLabel = kubeforge?.status ?? (analysis ? "ok" : "missing_config");

  return (
    <AppLayout>
      <PageHeader
        title="Análise KubeForge"
        description={isFallback ? "KubeForge não respondeu; o backend usou análise local via GitLab em desenvolvimento." : "Resultado da análise retornada pelo backend."}
        actions={
          <div className="flex gap-2">
            <Button variant="outline" size="sm" onClick={() => healthQuery.refetch()}>
              <RefreshCw className="h-3.5 w-3.5 mr-1" />Verificar backend
            </Button>
            <Button size="sm" asChild><Link to="/novo-deploy/preflight">Continuar para Preflight</Link></Button>
          </div>
        }
      />

      {isFallback && (
        <div className="mb-4 flex items-center gap-3 rounded-md border border-warning/40 bg-warning/10 px-4 py-3 text-sm">
          <AlertTriangle className="h-4 w-4 text-warning" />
          <div className="flex-1">
            <div className="font-medium text-warning">KubeForge indisponível</div>
            <div className="text-xs text-muted-foreground">{kubeforge?.error ?? "A análise abaixo veio do fallback local do backend."}</div>
          </div>
        </div>
      )}

      <div className="grid gap-4 lg:grid-cols-3">
        <Section title="Detecção de stack">
          <dl className="space-y-2 text-sm">
            <Row k="Linguagem" v={<span className="mono">{analysis?.language ?? "nao detectada"}</span>} />
            <Row k="Framework" v={<span className="mono">{analysis?.framework ?? "nao detectado"}</span>} />
            <Row k="Perfil sugerido" v={<span className="mono">{analysis?.suggested_profile ?? "-"}</span>} />
            <Row k="Comando sugerido" v={<span className="mono">{analysis?.suggested_command ?? "-"}</span>} />
            <Row k="Porta detectada" v={<span className="mono">{analysis?.port ?? stored?.form?.port ?? "-"}</span>} />
          </dl>
        </Section>

        <Section title="Variáveis encontradas">
          <ul className="space-y-1.5 text-xs">
            {(analysis?.env_vars ?? []).map((item: string) => (
              <li key={item} className="flex items-center justify-between border-b border-border/60 py-1">
                <span className="mono">{item}</span>
                <span className="text-muted-foreground text-[11px]">detectada</span>
              </li>
            ))}
            {!analysis?.env_vars?.length && (
              <li className="py-6 text-center text-sm text-muted-foreground">Nenhuma variável retornada pela análise atual.</li>
            )}
          </ul>
        </Section>

        <Section title="Backend de análise">
          <dl className="space-y-2 text-sm">
            <Row k="Status" v={<StatusBadge variant={normalizeBadge(statusLabel) as any}>{statusLabel}</StatusBadge>} />
            <Row k="Modo" v={<span className="mono text-xs">{isFallback ? "gitlab-dev-fallback" : "kubeforge"}</span>} />
            <Row k="Sessão" v={<span className="mono text-xs">{analysis?.session_id ?? "-"}</span>} />
            <Row k="Endpoint" v={<span className="mono text-xs">{kubeforge?.details ? JSON.stringify(kubeforge.details) : "-"}</span>} />
          </dl>
        </Section>
      </div>

      <Section title="Arquivos relevantes detectados">
        <ul className="divide-y divide-border text-sm">
          {(analysis?.matched_files ?? []).map((path: string) => (
            <li key={path} className="flex items-center gap-3 py-2">
              <FileCode className="h-4 w-4 text-muted-foreground shrink-0" />
              <span className="mono text-xs">{path}</span>
              <span className="ml-auto text-[11px] text-muted-foreground">detectado</span>
            </li>
          ))}
          {!analysis?.matched_files?.length && (
            <li className="py-6 text-center text-sm text-muted-foreground">Nenhum arquivo retornado pela análise atual.</li>
          )}
        </ul>
      </Section>
    </AppLayout>
  );
}

function Row({ k, v }: { k: string; v: React.ReactNode }) {
  return (
    <div className="flex items-center justify-between gap-2 border-b border-border/60 pb-1.5">
      <dt className="text-muted-foreground text-xs">{k}</dt>
      <dd className="text-sm text-right">{v}</dd>
    </div>
  );
}
