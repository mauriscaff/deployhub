export interface DeployContract {
  port?: number | null;
  namespace?: string | null;
  ingress_host?: string | null;
  deploy_profile?: string | null;
  database_migration?: DatabaseMigrationConfig | null;
}

export interface DatabaseMigrationEndpoint {
  location: string;
  host?: string | null;
  port?: number | null;
  database?: string | null;
  schema_name?: string | null;
  secret_ref?: string | null;
  connection_url_secret_key?: string | null;
}

export interface DatabaseMigrationConfig {
  enabled: boolean;
  engine: "postgresql" | "mysql" | "mariadb" | "sqlserver" | "oracle" | "mongodb" | "redis" | "generic";
  mode: "dump_restore" | "replication" | "cdc" | "backup_restore" | "manual";
  downtime_allowed: boolean;
  source: DatabaseMigrationEndpoint;
  target: DatabaseMigrationEndpoint;
  include_roles: boolean;
  include_data: boolean;
  verify_checksums: boolean;
  cutover_window?: string | null;
  notes?: string | null;
}

export interface DatabaseMigrationPlanRead {
  app_id: string;
  enabled: boolean;
  engine: string;
  mode: string;
  downtime_allowed: boolean;
  summary: string;
  phases: string[];
  commands: string[];
  validations: string[];
  rollback: string[];
  warnings: string[];
  source: DatabaseMigrationEndpoint;
  target: DatabaseMigrationEndpoint;
}

export interface ApplicationRead {
  id: string;
  name: string;
  sid: string;
  source_git_url: string;
  source_branch: string;
  language?: string | null;
  framework?: string | null;
  detected_port?: number | null;
  image_repository?: string | null;
  gitops_repo_url?: string | null;
  kubeforge_session_id?: string | null;
  deploy_contract?: DeployContract | null;
  status: string;
  created_by?: string | null;
  created_at: string;
  updated_at?: string | null;
}

export interface ClusterPodRead {
  id: string;
  cluster_id: string;
  cluster_name?: string | null;
  namespace: string;
  name: string;
  workload?: string | null;
  app_name?: string | null;
  phase?: string | null;
  ready: boolean;
  restart_count: number;
  image?: string | null;
  node_name?: string | null;
  created_at?: string | null;
  labels: Record<string, string>;
}

export interface ClusterPodListRead {
  items: ClusterPodRead[];
  total: number;
}

export interface ApplicationSummaryRead {
  total: number;
  by_status: Record<string, number>;
  pending_review: number;
  deploying: number;
  materialized: number;
  image_published: number;
  deployed: number;
  failed: number;
}

export interface CredentialRead {
  id: string;
  service: string;
  base_url?: string | null;
  config: Record<string, unknown>;
  has_secrets: boolean;
  created_at: string;
  updated_at?: string | null;
}

export interface GitLabGroupConfig {
  group_id: number;
  name?: string | null;
  description?: string | null;
}

export interface GitLabGroupConfigList {
  primary_group_id: number;
  groups: GitLabGroupConfig[];
}

export interface GitLabDiscoveredGroup {
  group_id: number;
  name: string;
  full_path?: string | null;
  web_url?: string | null;
  description?: string | null;
}

export interface GitLabDiscoveredGroupList {
  items: GitLabDiscoveredGroup[];
  total: number;
}

export interface DependencyHealthRead {
  name: string;
  status: string;
  details?: Record<string, unknown> | null;
  error?: string | null;
  missing?: string[] | null;
}

export interface SystemHealthRead {
  status: string;
  dependencies: DependencyHealthRead[];
}

export interface SystemContextRead {
  env: string;
  kubeforge_url: string;
  harbor_project?: string | null;
  ingress_domain?: string | null;
  ingress_node_hostname?: string | null;
  harbor_image_pull_secret_name?: string | null;
}

export interface DeploymentEventRead {
  id: string;
  app_id: string;
  environment: string;
  event_type: string;
  image_tag?: string | null;
  triggered_by?: string | null;
  timestamp: string;
  status: string;
  error_message?: string | null;
  git_commit_sha?: string | null;
}

export interface DeploymentPreflightRead {
  app_id: string;
  ready: boolean;
  missing_config: string[];
  blockers: string[];
  warnings: string[];
  env: Record<string, string>;
  egress: string[];
  secret_findings: string[];
  supported_profiles: string[];
  supported_strategies: string[];
  required_secrets: string[];
  database_migration?: DatabaseMigrationPlanRead | null;
  contract?: DeployContract | null;
}

export interface DeployResponse {
  app: ApplicationRead;
  gitops_repo_url: string;
  argocd_app_name: string;
  namespace: string;
}

export interface EnvironmentStatusRead {
  name: string;
  namespace: string;
  current_image_tag?: string | null;
  argocd_app_name?: string | null;
  sync_status?: string | null;
  health_status?: string | null;
  images: string[];
  ingress_host?: string | null;
}

export interface ApplicationStatusRead {
  app_id: string;
  app_name: string;
  status: string;
  delivery_phase: string;
  image_published: boolean;
  image_tags: { tag: string; pushed_at?: string | null; digest?: string | null }[];
  blockers: string[];
  environments: EnvironmentStatusRead[];
}

export interface DeleteApplicationResponse {
  status: "deleted" | "deleted_with_warnings";
  warnings: string[];
  logs: string[];
}

export interface Paginated<T> {
  items: T[];
  total: number;
  page: number;
  page_size: number;
}

export async function api<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await fetch(path, {
    headers: { "Content-Type": "application/json", ...(init?.headers ?? {}) },
    ...init,
  });
  if (!response.ok) {
    let detail = response.statusText;
    try {
      const body = await response.json();
      detail = typeof body.detail === "string" ? body.detail : JSON.stringify(body.detail ?? body);
    } catch {
      detail = await response.text();
    }
    throw new Error(detail || `HTTP ${response.status}`);
  }
  if (response.status === 204) {
    return undefined as T;
  }
  return response.json() as Promise<T>;
}

export function listFromPage<T>(value: T[] | Paginated<T> | undefined): T[] {
  if (!value) return [];
  return Array.isArray(value) ? value : value.items;
}

export function relativeTime(value?: string | null): string {
  if (!value) return "-";
  const then = new Date(value).getTime();
  if (Number.isNaN(then)) return value;
  const seconds = Math.max(1, Math.floor((Date.now() - then) / 1000));
  if (seconds < 60) return `ha ${seconds}s`;
  const minutes = Math.floor(seconds / 60);
  if (minutes < 60) return `ha ${minutes} min`;
  const hours = Math.floor(minutes / 60);
  if (hours < 24) return `ha ${hours} h`;
  return `ha ${Math.floor(hours / 24)} d`;
}

export function normalizeBadge(value?: string | null): string {
  const normalized = (value ?? "info").toLowerCase().replace(/[^a-z0-9]/g, "");
  const aliases: Record<string, string> = {
    ok: "success",
    pendingreview: "pending",
    materialized: "success",
    imagepublished: "success",
    deployed: "success",
    deploying: "running",
    ready: "success",
    running: "running",
    succeeded: "success",
    pending: "pending",
    started: "running",
    imagepending: "pending",
    clusterpending: "pending",
    imagefailed: "failed",
    runtimedegraded: "degraded",
    missingconfig: "warning",
    skipped: "warning",
    canceled: "warning",
    outofsync: "outofsync",
  };
  return aliases[normalized] ?? normalized;
}
