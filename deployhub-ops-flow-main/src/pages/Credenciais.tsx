import { AppLayout } from "@/components/AppLayout";
import { PageHeader } from "@/components/PageHeader";
import { StatusBadge } from "@/components/StatusBadge";
import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { api, CredentialRead, GitLabGroupConfig, GitLabGroupConfigList, normalizeBadge, relativeTime, SystemHealthRead } from "@/lib/api";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { ExternalLink, Loader2, Pencil, Plug, Plus, Trash2 } from "lucide-react";
import { useEffect, useState } from "react";

const help: Record<string, string> = {
  ok: "Conexão verificada e funcional.",
  erro: "Falha ao autenticar ou acessar endpoint.",
  expirado: "Token vencido. Renove a credencial.",
  ausente: "Nenhuma credencial cadastrada.",
};

export default function Credenciais() {
  const queryClient = useQueryClient();
  const [gitlabEditorOpen, setGitlabEditorOpen] = useState(false);
  const credentialsQuery = useQuery({
    queryKey: ["credentials"],
    queryFn: () => api<CredentialRead[]>("/api/credentials"),
  });
  const healthQuery = useQuery({
    queryKey: ["system-health"],
    queryFn: () => api<SystemHealthRead>("/api/system/health"),
  });
  const credentials = credentialsQuery.data ?? [];
  const healthByName = new Map(
    (healthQuery.data?.dependencies ?? []).map((dependency) => [
      dependency.name.toLowerCase(),
      dependency,
    ]),
  );
  const configured = new Set(credentials.map((credential) => credential.service.toLowerCase()));
  const rows = [
    ...credentials.map((credential) => ({ credential, service: credential.service })),
    ...(healthQuery.data?.dependencies ?? [])
      .filter((dependency) => !configured.has(dependency.name.toLowerCase()))
      .map((dependency) => ({ credential: null, service: dependency.name })),
  ];

  return (
    <AppLayout>
      <PageHeader
        title="Credenciais"
        description="Conexões com Rancher, GitLab, Harbor, ArgoCD e KubeForge. Segredos não são exibidos — apenas metadados."
        actions={<Button size="sm">+ Nova credencial</Button>}
      />

      <div className="grid gap-3 md:grid-cols-2 xl:grid-cols-3">
        {rows.map(({ credential: c, service }) => {
          const health = healthByName.get(service.toLowerCase());
          const status = c?.has_secrets ? normalizeBadge(health?.status ?? "ok") : "ausente";
          return (
          <div key={c?.id ?? service} className="rounded-lg border border-border bg-card p-4">
            <div className="flex items-start justify-between">
              <div className="flex items-center gap-2.5">
                <div className="flex h-9 w-9 items-center justify-center rounded-md bg-muted ring-1 ring-border">
                  <Plug className="h-4 w-4 text-muted-foreground" />
                </div>
                <div>
                  <div className="font-semibold text-sm">{service}</div>
                  <div className="text-[11px] text-muted-foreground">{c?.has_secrets ? "Credencial cadastrada" : "Sem segredo cadastrado"}</div>
                </div>
              </div>
              <StatusBadge variant={status as any} />
            </div>

            <dl className="mt-4 space-y-1.5 text-xs">
              <div className="flex items-center justify-between gap-2">
                <dt className="text-muted-foreground">URL</dt>
                <dd className="mono truncate text-right flex items-center gap-1">{c?.base_url ?? "-"} <ExternalLink className="h-3 w-3 text-muted-foreground" /></dd>
              </div>
              <div className="flex items-center justify-between">
                <dt className="text-muted-foreground">Último teste</dt>
                <dd>{relativeTime(c?.updated_at ?? c?.created_at)}</dd>
              </div>
              <div className="flex items-center justify-between">
                <dt className="text-muted-foreground">Segredo</dt>
                <dd className="mono text-muted-foreground">{c?.has_secrets ? "••••••••••••" : "ausente"}</dd>
              </div>
            </dl>

            <p className="mt-3 text-[11px] text-muted-foreground border-l-2 border-border pl-2">{health?.error ?? health?.missing?.join(", ") ?? help[status] ?? "Metadados carregados da API."}</p>

            <div className="mt-3 flex items-center gap-2">
              <Button variant="default" size="sm" className="h-7 text-xs">Testar conexão</Button>
              <Button
                variant="outline"
                size="sm"
                className="h-7 text-xs"
                onClick={() => service.toLowerCase() === "gitlab" && setGitlabEditorOpen(true)}
                disabled={service.toLowerCase() !== "gitlab"}
              >
                <Pencil className="h-3 w-3 mr-1" />Editar
              </Button>
            </div>
          </div>
        )})}
        {!credentialsQuery.isLoading && rows.length === 0 && (
          <div className="rounded-lg border border-border bg-card p-6 text-sm text-muted-foreground">Nenhuma credencial encontrada.</div>
        )}
      </div>
      <GitLabGroupsDialog
        open={gitlabEditorOpen}
        onOpenChange={setGitlabEditorOpen}
        onSaved={() => {
          queryClient.invalidateQueries({ queryKey: ["credentials"] });
          queryClient.invalidateQueries({ queryKey: ["system-health"] });
        }}
      />
    </AppLayout>
  );
}

type GroupDraft = {
  group_id: string;
  name: string;
  description: string;
};

function GitLabGroupsDialog({
  open,
  onOpenChange,
  onSaved,
}: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  onSaved: () => void;
}) {
  const [groups, setGroups] = useState<GroupDraft[]>([]);
  const [primaryGroupId, setPrimaryGroupId] = useState("");
  const [formError, setFormError] = useState<string | null>(null);
  const groupsQuery = useQuery({
    queryKey: ["gitlab-groups"],
    queryFn: () => api<GitLabGroupConfigList>("/api/credentials/gitlab/groups"),
    enabled: open,
    retry: false,
  });
  const saveMutation = useMutation({
    mutationFn: (payload: GitLabGroupConfigList) =>
      api<GitLabGroupConfigList>("/api/credentials/gitlab/groups", {
        method: "PUT",
        body: JSON.stringify(payload),
      }),
    onSuccess: () => {
      onSaved();
      onOpenChange(false);
    },
    onError: (error) => setFormError(error instanceof Error ? error.message : "Falha ao salvar grupos GitLab."),
  });

  useEffect(() => {
    if (!groupsQuery.data) return;
    setPrimaryGroupId(String(groupsQuery.data.primary_group_id));
    setGroups(groupsQuery.data.groups.map(toDraft));
    setFormError(null);
  }, [groupsQuery.data]);

  const addGroup = () => setGroups((current) => [...current, { group_id: "", name: "", description: "" }]);
  const updateGroup = (index: number, patch: Partial<GroupDraft>) =>
    setGroups((current) => current.map((group, groupIndex) => groupIndex === index ? { ...group, ...patch } : group));
  const removeGroup = (index: number) =>
    setGroups((current) => {
      const next = current.filter((_, groupIndex) => groupIndex !== index);
      if (current[index]?.group_id === primaryGroupId) setPrimaryGroupId(next[0]?.group_id ?? "");
      return next;
    });

  const save = () => {
    const parsed = groups
      .map((group) => ({
        group_id: Number(group.group_id),
        name: group.name.trim() || null,
        description: group.description.trim() || null,
      }))
      .filter((group) => Number.isInteger(group.group_id) && group.group_id > 0);
    const primary = Number(primaryGroupId || parsed[0]?.group_id);
    if (!Number.isInteger(primary) || primary <= 0) {
      setFormError("Informe pelo menos um group_id válido.");
      return;
    }
    if (!parsed.some((group) => group.group_id === primary)) {
      setFormError("O grupo padrão precisa estar na lista.");
      return;
    }
    setFormError(null);
    saveMutation.mutate({ primary_group_id: primary, groups: dedupeGroups(parsed) });
  };

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="max-w-3xl">
        <DialogHeader>
          <DialogTitle>Grupos GitLab do DeployHub</DialogTitle>
          <DialogDescription>
            Configure os namespaces GitLab usados para criar repositórios GitOps e resolver variáveis compartilhadas.
          </DialogDescription>
        </DialogHeader>

        {groupsQuery.isLoading ? (
          <div className="flex items-center gap-2 py-8 text-sm text-muted-foreground">
            <Loader2 className="h-4 w-4 animate-spin" /> Carregando grupos...
          </div>
        ) : groupsQuery.isError ? (
          <div className="rounded-md border border-destructive/40 bg-destructive/10 px-3 py-2 text-sm text-destructive">
            {groupsQuery.error instanceof Error ? groupsQuery.error.message : "Não foi possível carregar a credencial GitLab."}
          </div>
        ) : (
          <div className="space-y-3">
            <div className="grid grid-cols-[120px_1fr_1fr_80px] gap-2 px-1 text-[11px] font-medium text-muted-foreground">
              <span>Padrão</span>
              <span>Group ID</span>
              <span>Nome</span>
              <span></span>
            </div>
            {groups.map((group, index) => (
              <div key={`${group.group_id}-${index}`} className="grid grid-cols-[120px_1fr_1fr_80px] items-end gap-2">
                <label className="flex h-9 items-center gap-2 text-xs text-muted-foreground">
                  <input
                    type="radio"
                    name="primary-gitlab-group"
                    checked={primaryGroupId === group.group_id}
                    onChange={() => setPrimaryGroupId(group.group_id)}
                  />
                  principal
                </label>
                <div>
                  <Label className="sr-only">Group ID</Label>
                  <Input
                    value={group.group_id}
                    onChange={(event) => updateGroup(index, { group_id: event.target.value })}
                    inputMode="numeric"
                    placeholder="48"
                    className="h-9"
                  />
                </div>
                <div>
                  <Label className="sr-only">Nome</Label>
                  <Input
                    value={group.name}
                    onChange={(event) => updateGroup(index, { name: event.target.value })}
                    placeholder="deployhub-apps"
                    className="h-9"
                  />
                </div>
                <Button
                  variant="outline"
                  size="sm"
                  className="h-9"
                  onClick={() => removeGroup(index)}
                  disabled={groups.length <= 1}
                  title="Remover grupo"
                >
                  <Trash2 className="h-3.5 w-3.5" />
                </Button>
                <div className="col-start-2 col-span-2">
                  <Input
                    value={group.description}
                    onChange={(event) => updateGroup(index, { description: event.target.value })}
                    placeholder="descrição opcional"
                    className="h-8 text-xs"
                  />
                </div>
              </div>
            ))}
            <Button variant="outline" size="sm" onClick={addGroup}>
              <Plus className="h-3.5 w-3.5" /> Adicionar grupo
            </Button>
            {formError && (
              <div className="rounded-md border border-destructive/40 bg-destructive/10 px-3 py-2 text-xs text-destructive">
                {formError}
              </div>
            )}
          </div>
        )}

        <DialogFooter>
          <Button variant="outline" onClick={() => onOpenChange(false)}>Cancelar</Button>
          <Button onClick={save} disabled={saveMutation.isPending || groupsQuery.isError || groupsQuery.isLoading}>
            {saveMutation.isPending && <Loader2 className="h-4 w-4 animate-spin" />}
            Salvar grupos
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}

function toDraft(group: GitLabGroupConfig): GroupDraft {
  return {
    group_id: String(group.group_id),
    name: group.name ?? "",
    description: group.description ?? "",
  };
}

function dedupeGroups(groups: GitLabGroupConfig[]): GitLabGroupConfig[] {
  const seen = new Set<number>();
  return groups.filter((group) => {
    if (seen.has(group.group_id)) return false;
    seen.add(group.group_id);
    return true;
  });
}
