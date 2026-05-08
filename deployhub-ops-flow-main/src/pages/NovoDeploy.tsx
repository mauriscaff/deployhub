import { AppLayout } from "@/components/AppLayout";
import { PageHeader, Section } from "@/components/PageHeader";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { api } from "@/lib/api";
import { useState } from "react";
import { useNavigate } from "react-router-dom";
import { CheckCircle2, AlertCircle, Database } from "lucide-react";
import type { ApplicationRead, Paginated } from "@/lib/api";

export default function NovoDeploy() {
  const navigate = useNavigate();
  const [form, setForm] = useState({
    repo: "",
    branch: "main",
    name: "",
    sid: "",
    namespace: "",
    port: "",
    env: "dev",
    migrateDatabase: false,
    dbEngine: "generic",
    dbMode: "dump_restore",
    dbSourceLocation: "unknown",
    dbSourceHost: "",
    dbSourcePort: "",
    dbSourceName: "",
    dbSourceSecret: "",
    dbTargetLocation: "kubernetes",
    dbTargetHost: "",
    dbTargetPort: "",
    dbTargetName: "",
    dbTargetSecret: "",
    dbCutoverWindow: "janela com parada permitida",
    dbNotes: "",
  });
  const [error, setError] = useState<string | null>(null);
  const [existingAppId, setExistingAppId] = useState<string | null>(null);
  const [submitting, setSubmitting] = useState(false);

  const update = (k: string, v: string | boolean) => {
    setExistingAppId(null);
    setForm({ ...form, [k]: v });
  };

  const validations = [
    { ok: /^https?:\/\/.+/.test(form.repo), msg: "URL do Git válida" },
    { ok: form.branch.length > 0, msg: "Branch informada" },
    { ok: /^[a-z0-9-]+$/.test(form.name), msg: "Nome em kebab-case" },
    { ok: /^[a-z0-9][a-z0-9-]*[a-z0-9]$/.test(form.sid), msg: "SID em kebab-case" },
    { ok: /^[a-z0-9-]+$/.test(form.namespace), msg: "Namespace válido" },
    { ok: Number(form.port) > 0 && Number(form.port) < 65536, msg: "Porta válida" },
  ];
  const allOk = validations.every(v => v.ok);

  async function submit() {
    setSubmitting(true);
    setError(null);
    setExistingAppId(null);
    try {
      const analysis = await api<{
        session_id: string;
        language?: string | null;
        framework?: string | null;
        port?: number | null;
        env_vars?: string[];
        matched_files?: string[];
        suggested_profile?: string | null;
        suggested_command?: string | null;
      }>("/api/analyze", {
        method: "POST",
        body: JSON.stringify({ git_url: form.repo, branch: form.branch }),
      });
      const app = await api("/api/apps", {
        method: "POST",
        body: JSON.stringify({
          name: form.name,
          sid: form.sid,
          source_git_url: form.repo,
          source_branch: form.branch,
          language: analysis.language,
          framework: analysis.framework,
          detected_port: analysis.port ?? Number(form.port),
          kubeforge_session_id: analysis.session_id,
          deploy_contract: {
            namespace: form.namespace,
            port: Number(form.port),
            required_secrets: analysis.env_vars ?? [],
            database_migration: {
              enabled: form.migrateDatabase,
              engine: form.dbEngine,
              mode: form.dbMode,
              downtime_allowed: true,
              source: {
                location: form.dbSourceLocation,
                host: form.dbSourceHost || null,
                port: form.dbSourcePort ? Number(form.dbSourcePort) : null,
                database: form.dbSourceName || null,
                secret_ref: form.dbSourceSecret || null,
              },
              target: {
                location: form.dbTargetLocation,
                host: form.dbTargetHost || null,
                port: form.dbTargetPort ? Number(form.dbTargetPort) : null,
                database: form.dbTargetName || null,
                secret_ref: form.dbTargetSecret || null,
              },
              include_roles: true,
              include_data: true,
              verify_checksums: true,
              cutover_window: form.dbCutoverWindow || null,
              notes: form.dbNotes || null,
            },
          },
        }),
      });
      sessionStorage.setItem("deployhub:new-deploy", JSON.stringify({ form, analysis, app }));
      navigate("/novo-deploy/analise");
    } catch (err) {
      const message = err instanceof Error ? err.message : "Falha ao iniciar analise.";
      if (message.includes("already exists")) {
        const apps = await api<Paginated<ApplicationRead>>("/api/apps?page=1&page_size=100");
        const existing = apps.items.find((item) => item.name === form.name);
        if (existing) {
          setExistingAppId(existing.id);
          setError(`A aplicação '${form.name}' já existe. Abra o cadastro existente ou use outro nome.`);
          return;
        }
      }
      setError(message);
    } finally {
      setSubmitting(false);
    }
  }

  return (
    <AppLayout>
      <PageHeader
        title="Importar aplicação do GitLab"
        description="Conecte um repositório, defina identificadores e dispare a análise pelo KubeForge para gerar artefatos automaticamente."
      />

      <div className="grid gap-4 lg:grid-cols-3">
        <div className="lg:col-span-2">
          <Section title="Dados do repositório">
            <div className="grid gap-4 sm:grid-cols-2">
              <Field label="URL do repositório GitLab" full>
                <Input value={form.repo} onChange={(e) => update("repo", e.target.value)} className="mono text-sm" />
              </Field>
              <Field label="Branch"><Input value={form.branch} onChange={(e) => update("branch", e.target.value)} className="mono" /></Field>
              <Field label="Nome da aplicação"><Input value={form.name} onChange={(e) => update("name", e.target.value)} className="mono" /></Field>
              <Field label="SID"><Input value={form.sid} onChange={(e) => update("sid", e.target.value)} className="mono" /></Field>
              <Field label="Namespace Kubernetes"><Input value={form.namespace} onChange={(e) => update("namespace", e.target.value)} className="mono" /></Field>
              <Field label="Porta"><Input value={form.port} onChange={(e) => update("port", e.target.value)} className="mono" /></Field>
              <Field label="Ambiente inicial">
                <select value={form.env} onChange={(e) => update("env", e.target.value)} className="h-10 w-full rounded-md border border-input bg-background px-3 text-sm mono">
                  <option value="dev">dev</option>
                  <option value="hom">hom</option>
                  <option value="prd">prd</option>
                </select>
              </Field>
            </div>

            <div className="mt-5 flex items-center justify-between border-t border-border pt-4">
              <div className="text-xs text-muted-foreground">{error ?? (allOk ? "Tudo pronto para análise." : "Corrija os campos marcados em vermelho.")}</div>
              <div className="flex gap-2">
                <Button variant="outline" size="sm">Cancelar</Button>
                {existingAppId && (
                  <Button variant="outline" size="sm" onClick={() => navigate(`/aplicacoes/${existingAppId}`)}>
                    Abrir existente
                  </Button>
                )}
                <Button size="sm" disabled={!allOk || submitting} onClick={submit}>{submitting ? "Analisando..." : "Analisar repositório"}</Button>
              </div>
            </div>
          </Section>

          <Section title="Migração de banco de dados">
            <div className="mb-4 flex items-start gap-3 rounded-md border border-border bg-muted/30 px-3 py-2.5">
              <Database className="mt-0.5 h-4 w-4 text-muted-foreground" />
              <div className="min-w-0 flex-1">
                <label className="flex items-center gap-2 text-sm font-medium">
                  <input
                    type="checkbox"
                    checked={form.migrateDatabase}
                    onChange={(e) => update("migrateDatabase", e.target.checked)}
                  />
                  Migrar banco junto com a aplicação
                </label>
                <p className="mt-1 text-xs text-muted-foreground">
                  Plano genérico para banco em VM, Docker, Kubernetes, serviço gerenciado ou origem desconhecida. Como há parada permitida, o padrão é dump/restore com corte controlado.
                </p>
              </div>
            </div>

            {form.migrateDatabase && (
              <div className="grid gap-4 sm:grid-cols-2">
                <Field label="Tipo do banco">
                  <select value={form.dbEngine} onChange={(e) => update("dbEngine", e.target.value)} className="h-10 w-full rounded-md border border-input bg-background px-3 text-sm mono">
                    <option value="generic">generic</option>
                    <option value="postgresql">postgresql</option>
                    <option value="mysql">mysql</option>
                    <option value="mariadb">mariadb</option>
                    <option value="sqlserver">sqlserver</option>
                    <option value="oracle">oracle</option>
                    <option value="mongodb">mongodb</option>
                    <option value="redis">redis</option>
                  </select>
                </Field>
                <Field label="Modo">
                  <select value={form.dbMode} onChange={(e) => update("dbMode", e.target.value)} className="h-10 w-full rounded-md border border-input bg-background px-3 text-sm mono">
                    <option value="dump_restore">dump_restore</option>
                    <option value="backup_restore">backup_restore</option>
                    <option value="replication">replication</option>
                    <option value="cdc">cdc</option>
                    <option value="manual">manual</option>
                  </select>
                </Field>
                <Field label="Origem: onde está">
                  <Input value={form.dbSourceLocation} onChange={(e) => update("dbSourceLocation", e.target.value)} className="mono" placeholder="vm, docker, kubernetes, managed" />
                </Field>
                <Field label="Origem: host">
                  <Input value={form.dbSourceHost} onChange={(e) => update("dbSourceHost", e.target.value)} className="mono" placeholder="opcional" />
                </Field>
                <Field label="Origem: porta">
                  <Input value={form.dbSourcePort} onChange={(e) => update("dbSourcePort", e.target.value)} className="mono" placeholder="opcional" />
                </Field>
                <Field label="Origem: database/schema">
                  <Input value={form.dbSourceName} onChange={(e) => update("dbSourceName", e.target.value)} className="mono" placeholder="opcional" />
                </Field>
                <Field label="Destino: onde ficará">
                  <Input value={form.dbTargetLocation} onChange={(e) => update("dbTargetLocation", e.target.value)} className="mono" placeholder="kubernetes, managed, vm" />
                </Field>
                <Field label="Destino: host">
                  <Input value={form.dbTargetHost} onChange={(e) => update("dbTargetHost", e.target.value)} className="mono" placeholder="opcional" />
                </Field>
                <Field label="Destino: porta">
                  <Input value={form.dbTargetPort} onChange={(e) => update("dbTargetPort", e.target.value)} className="mono" placeholder="opcional" />
                </Field>
                <Field label="Destino: database/schema">
                  <Input value={form.dbTargetName} onChange={(e) => update("dbTargetName", e.target.value)} className="mono" placeholder="opcional" />
                </Field>
                <Field label="Secret origem">
                  <Input value={form.dbSourceSecret} onChange={(e) => update("dbSourceSecret", e.target.value)} className="mono" placeholder="nome do secret, opcional" />
                </Field>
                <Field label="Secret destino">
                  <Input value={form.dbTargetSecret} onChange={(e) => update("dbTargetSecret", e.target.value)} className="mono" placeholder="nome do secret, opcional" />
                </Field>
                <Field label="Janela de corte" full>
                  <Input value={form.dbCutoverWindow} onChange={(e) => update("dbCutoverWindow", e.target.value)} className="mono" />
                </Field>
                <Field label="Observações" full>
                  <Input value={form.dbNotes} onChange={(e) => update("dbNotes", e.target.value)} />
                </Field>
              </div>
            )}
          </Section>
        </div>

        <div>
          <Section title="Validação em tempo real">
            <ul className="space-y-2 text-sm">
              {validations.map((v, i) => (
                <li key={i} className="flex items-start gap-2">
                  {v.ok
                    ? <CheckCircle2 className="h-4 w-4 text-success mt-0.5 shrink-0" />
                    : <AlertCircle className="h-4 w-4 text-destructive mt-0.5 shrink-0" />}
                  <span className={v.ok ? "text-foreground" : "text-destructive"}>{v.msg}</span>
                </li>
              ))}
            </ul>
          </Section>

          <Section title="O que acontece em seguida">
            <ol className="space-y-2 text-xs text-muted-foreground list-decimal pl-4">
              <li>KubeForge clona o repositório e detecta linguagem, framework e variáveis.</li>
              <li>DeployHub roda checklist de preflight contra GitLab, Harbor e ArgoCD.</li>
              <li>Materialização gera Dockerfile, .gitlab-ci.yml e overlays GitOps.</li>
              <li>Pipeline GitLab publica imagem no Harbor e ArgoCD sincroniza no cluster.</li>
            </ol>
          </Section>
        </div>
      </div>
    </AppLayout>
  );
}

function Field({ label, children, full }: { label: string; children: React.ReactNode; full?: boolean }) {
  return (
    <div className={full ? "sm:col-span-2" : ""}>
      <Label className="text-xs text-muted-foreground mb-1.5 block">{label}</Label>
      {children}
    </div>
  );
}
