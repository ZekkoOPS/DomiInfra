export type ApiServer = {
  id: string; name: string; os: string; role: string; ip: string;
  allowed_services?: string[];
  status: "healthy" | "warning" | "critical" | "unknown"; cpu: number; ram: number; disk: number;
  monitoring_source?: "zabbix" | "domiinfra";
  zabbix?: { host_id: string; problems: number; highest_severity: number; available: number } | null;
};

export type InventoryServer = ApiServer & {
  hostname: string; os_family: "Linux" | "Windows"; description: string; environment: string;
  transport: "ssh" | "winrm"; port: number; credential_ref: string; allowed_services: string[]; enabled: boolean;
  last_seen_at: string | null;
};

export type DashboardResponse = {
  summary: { servers: number; healthy: number; warnings: number; critical: number; active_jobs: number };
  servers: ApiServer[];
  viewer: { username: string; roles: string[] };
  monitoring: { provider: "zabbix"; connected: boolean; error: string | null };
};

export type CurrentUser = { id: string; username: string; roles: string[]; permissions: string[] };
export type SystemComponent = { id: string; name: string; state: "operational" | "unavailable"; latency_ms: number | null; detail: string | null };
export type SystemStatus = { status: "operational" | "degraded"; environment: string; execution_enabled: boolean; checked_at: string; components: SystemComponent[] };

export async function fetchSystemStatus(accessToken: string): Promise<SystemStatus> {
  const response = await fetch("/api/v1/system/status", { credentials: "same-origin", headers: { Authorization: `Bearer ${accessToken}`, Accept: "application/json" } });
  if (!response.ok) throw await apiError(response, "État technique indisponible");
  return response.json() as Promise<SystemStatus>;
}

export async function fetchCurrentUser(accessToken: string): Promise<CurrentUser> {
  const response = await fetch("/api/v1/me", { credentials: "same-origin", headers: { Authorization: `Bearer ${accessToken}`, Accept: "application/json" } });
  if (!response.ok) throw await apiError(response, "Impossible de charger vos autorisations");
  return response.json() as Promise<CurrentUser>;
}

export async function fetchDashboard(accessToken: string, environment: string, signal?: AbortSignal): Promise<DashboardResponse> {
  const response = await fetch(`/api/v1/dashboard?environment=${encodeURIComponent(environment)}`, {
    headers: { Authorization: `Bearer ${accessToken}`, Accept: "application/json" },
    credentials: "same-origin",
    signal,
  });
  if (!response.ok) throw new Error(response.status === 401 ? "Session expirée" : "Impossible de charger l’infrastructure");
  return response.json() as Promise<DashboardResponse>;
}

export async function executeAction(accessToken: string, payload: {
  action_id: string; target_ids: string[]; environment: string; parameters: Record<string, string>; reason: string;
}): Promise<{ id: string; state: string }> {
  const response = await fetch("/api/v1/actions/execute", {
    method: "POST",
    headers: { Authorization: `Bearer ${accessToken}`, "Content-Type": "application/json", Accept: "application/json" },
    credentials: "same-origin",
    body: JSON.stringify(payload),
  });
  if (!response.ok) {
    const error = await response.json().catch(() => ({ detail: "Action refusée" })) as { detail?: string };
    throw new Error(error.detail ?? "Action refusée");
  }
  return response.json() as Promise<{ id: string; state: string }>;
}

export type ActionJobDetail = {
  id: string; action_id: string; state: string;
  result_summary: { targets?: number; failed?: number } | null;
  targets: Array<{ server: string; state: string; output: string }>;
};

export type ActionHistoryItem = ActionJobDetail & {
  requested_by: string; created_at: string; finished_at: string | null;
};

export type PendingApproval = { id: string; action_id: string; environment: string; parameters: Record<string, string>;
  reason: string; requested_by: string; requested_by_subject: string; created_at: string; targets: string[]; can_decide: boolean };

export async function fetchPendingApprovals(accessToken: string): Promise<PendingApproval[]> {
  const response = await fetch("/api/v1/actions/approvals/pending", { credentials: "same-origin",
    headers: { Authorization: `Bearer ${accessToken}`, Accept: "application/json" } });
  if (!response.ok) throw await apiError(response, "Impossible de charger les approbations");
  return response.json() as Promise<PendingApproval[]>;
}

export async function decideApproval(accessToken: string, id: string, decision: "approve" | "reject", comment: string): Promise<void> {
  const response = await fetch(`/api/v1/actions/${id}/${decision}`, { method: "POST", credentials: "same-origin",
    headers: { Authorization: `Bearer ${accessToken}`, "Content-Type": "application/json", Accept: "application/json" },
    body: JSON.stringify({ comment }) });
  if (!response.ok) throw await apiError(response, decision === "approve" ? "Approbation refusée" : "Rejet impossible");
}

export type CatalogParameter = { type: string; minimum?: number | null; maximum?: number | null; catalog?: string | null };
export type CatalogAction = { id: string; name: string; description: string; runner: string; playbook: string; permissions: string[];
  timeout_seconds: number; max_parallel_targets: number; approval: { production: boolean }; parameters: Record<string, CatalogParameter> };
export type CatalogResponse = { version: number; actions: CatalogAction[] };
export type CatalogSignature = { valid: boolean; signer: string | null; signed_at: string | null; fingerprint: string | null; error: string | null };

export async function fetchCatalog(accessToken: string): Promise<CatalogResponse & { signature: CatalogSignature }> {
  const response = await fetch("/api/v1/catalog", { credentials: "same-origin", headers: { Authorization: `Bearer ${accessToken}`, Accept: "application/json" } });
  if (!response.ok) throw await apiError(response, "Impossible de charger le catalogue");
  return response.json() as Promise<CatalogResponse & { signature: CatalogSignature }>;
}

export async function fetchActionHistory(accessToken: string, page = 1): Promise<{ items: ActionHistoryItem[]; total: number; limit: number; offset: number }> {
  const response = await fetch(`/api/v1/actions?limit=10&offset=${(Math.max(1, page) - 1) * 10}`, {
    headers: { Authorization: `Bearer ${accessToken}`, Accept: "application/json" },
    credentials: "same-origin",
  });
  if (!response.ok) throw await apiError(response, "Impossible de charger l’historique des actions");
  return response.json() as Promise<{ items: ActionHistoryItem[]; total: number; limit: number; offset: number }>;
}

export async function waitForActionJob(accessToken: string, id: string): Promise<ActionJobDetail> {
  const finalStates = new Set(["succeeded", "failed", "cancelled"]);
  for (let attempt = 0; attempt < 45; attempt += 1) {
    const response = await fetch(`/api/v1/actions/${id}`, {
      headers: { Authorization: `Bearer ${accessToken}`, Accept: "application/json" },
      credentials: "same-origin",
    });
    if (!response.ok) throw await apiError(response, "Impossible de suivre l’action");
    const job = await response.json() as ActionJobDetail;
    if (finalStates.has(job.state)) return job;
    await new Promise((resolve) => window.setTimeout(resolve, 1000));
  }
  throw new Error("Le diagnostic est toujours en cours après 45 secondes");
}

export async function readServerLogs(accessToken: string, payload: { server_id: string; source: "application"; lines: 50 | 100 | 200 | 500 }): Promise<ActionJobDetail> {
  const response = await fetch("/api/v1/logs/read", {
    method: "POST",
    headers: { Authorization: `Bearer ${accessToken}`, "Content-Type": "application/json", Accept: "application/json" },
    credentials: "same-origin",
    body: JSON.stringify(payload),
  });
  if (!response.ok) throw await apiError(response, "Lecture des journaux refusée");
  const job = await response.json() as { id: string };
  return waitForActionJob(accessToken, job.id);
}

export type LokiEntry = { timestamp: string; line: string; labels: Record<string, string> };

export async function createLogSession(accessToken: string, payload: { server_id: string; source: "application"; start: string; end: string | null; level: string; search: string; limit: number }): Promise<string> {
  const response = await fetch("/api/v1/logs/sessions", { method: "POST", credentials: "same-origin",
    headers: { Authorization: `Bearer ${accessToken}`, "Content-Type": "application/json", Accept: "application/json" },
    body: JSON.stringify(payload) });
  if (!response.ok) throw await apiError(response, "Création de la recherche refusée");
  return ((await response.json()) as { id: string }).id;
}

export async function queryLogSession(accessToken: string, id: string): Promise<LokiEntry[]> {
  const response = await fetch(`/api/v1/logs/sessions/${id}`, { credentials: "same-origin",
    headers: { Authorization: `Bearer ${accessToken}`, Accept: "application/json" } });
  if (!response.ok) throw await apiError(response, "Recherche Loki indisponible");
  return ((await response.json()) as { entries: LokiEntry[] }).entries;
}

export type AgentStatus = { server_id: string; server: string; os_family: "Linux" | "Windows"; environment: string;
  status: string; version: string | null; config_version: number | null; last_seen_at: string | null;
  certificate_expires_at: string | null; last_error: string | null };

export async function fetchAgents(accessToken: string): Promise<AgentStatus[]> {
  const response = await fetch("/api/v1/agents", { credentials: "same-origin",
    headers: { Authorization: `Bearer ${accessToken}`, Accept: "application/json" } });
  if (!response.ok) throw await apiError(response, "Impossible de charger les agents");
  return response.json() as Promise<AgentStatus[]>;
}

export async function createEnrollment(accessToken: string, serverId: string): Promise<{ token: string; expires_at: string; server: string; os_family: string; environment: string; claim_url: string }> {
  const response = await fetch("/api/v1/enrollments", { method: "POST", credentials: "same-origin",
    headers: { Authorization: `Bearer ${accessToken}`, "Content-Type": "application/json", Accept: "application/json" },
    body: JSON.stringify({ server_id: serverId }) });
  if (!response.ok) throw await apiError(response, "Création de l’enrôlement refusée");
  return response.json() as Promise<{ token: string; expires_at: string; server: string; os_family: string; environment: string; claim_url: string }>;
}

export async function downloadAgentInstaller(accessToken: string, platform: "linux" | "windows"): Promise<void> {
  const response = await fetch(`/api/v1/agent-installers/${platform}`, { credentials: "same-origin",
    headers: { Authorization: `Bearer ${accessToken}`, Accept: "application/zip" } });
  if (!response.ok) throw await apiError(response, "Kit d’installation indisponible");
  const url = URL.createObjectURL(await response.blob());
  const link = document.createElement("a");
  link.href = url; link.download = `domiinfra-agent-${platform}.zip`; link.click();
  window.setTimeout(() => URL.revokeObjectURL(url), 1000);
}

export type MonitoringAlert = {
  id: string; kind: string; severity: "critical" | "warning" | "info";
  status: "open" | "acknowledged" | "resolved"; server_id: string | null; server: string;
  title: string; message: string; details: Record<string, unknown>; first_seen_at: string; last_seen_at: string;
  acknowledged_at: string | null; acknowledged_by: string | null; acknowledgement_note: string | null;
  resolved_at: string | null;
};

export async function fetchAlerts(accessToken: string, state: "active" | "history" | "all" = "active"): Promise<MonitoringAlert[]> {
  const response = await fetch(`/api/v1/alerts?state=${state}`, { credentials: "same-origin",
    headers: { Authorization: `Bearer ${accessToken}`, Accept: "application/json" } });
  if (!response.ok) throw await apiError(response, "Impossible de charger les alertes");
  return response.json() as Promise<MonitoringAlert[]>;
}

export async function acknowledgeAlert(accessToken: string, id: string, note: string): Promise<MonitoringAlert> {
  const response = await fetch(`/api/v1/alerts/${id}/acknowledge`, { method: "POST", credentials: "same-origin",
    headers: { Authorization: `Bearer ${accessToken}`, "Content-Type": "application/json", Accept: "application/json" },
    body: JSON.stringify({ note }) });
  if (!response.ok) throw await apiError(response, "Acquittement refusé");
  return response.json() as Promise<MonitoringAlert>;
}

async function apiError(response: Response, fallback: string): Promise<Error> {
  const body = await response.json().catch(() => ({ detail: fallback })) as { detail?: string | Array<{ msg?: string }> };
  const detail = Array.isArray(body.detail) ? body.detail.map((item) => item.msg).filter(Boolean).join(", ") : body.detail;
  return new Error(detail || fallback);
}

export async function fetchServers(accessToken: string): Promise<InventoryServer[]> {
  const response = await fetch("/api/v1/servers", { headers: { Authorization: `Bearer ${accessToken}`, Accept: "application/json" } });
  if (!response.ok) throw await apiError(response, "Impossible de charger l’inventaire");
  return response.json() as Promise<InventoryServer[]>;
}

export async function createServer(accessToken: string, payload: {
  name: string; hostname: string; ip_address: string; operating_system: string; os_family: "Linux" | "Windows";
  role: string; description: string; environment: string; transport: "ssh" | "winrm"; connection_port: number;
  credential_ref: string; allowed_services: string[];
}): Promise<InventoryServer> {
  const response = await fetch("/api/v1/servers", {
    method: "POST", headers: { Authorization: `Bearer ${accessToken}`, "Content-Type": "application/json", Accept: "application/json" },
    body: JSON.stringify(payload),
  });
  if (!response.ok) throw await apiError(response, "Impossible d’ajouter le serveur");
  return response.json() as Promise<InventoryServer>;
}

export type ServerPayload = {
  name: string; hostname: string; ip_address: string; operating_system: string; os_family: "Linux" | "Windows";
  role: string; description: string; environment: string; transport: "ssh" | "winrm"; connection_port: number;
  credential_ref: string; allowed_services: string[]; enabled?: boolean;
};

export async function updateServer(accessToken: string, id: string, payload: ServerPayload): Promise<InventoryServer> {
  const response = await fetch(`/api/v1/servers/${id}`, { method: "PUT", headers: { Authorization: `Bearer ${accessToken}`, "Content-Type": "application/json", Accept: "application/json" }, body: JSON.stringify(payload) });
  if (!response.ok) throw await apiError(response, "Impossible de modifier le serveur");
  return response.json() as Promise<InventoryServer>;
}

export async function deleteServer(accessToken: string, id: string): Promise<void> {
  const response = await fetch(`/api/v1/servers/${id}`, { method: "DELETE", headers: { Authorization: `Bearer ${accessToken}`, Accept: "application/json" } });
  if (!response.ok) throw await apiError(response, "Impossible de supprimer le serveur");
}

export type PermissionDefinition = { id: string; category: string; label: string };
export type RolePolicy = { id: string; permissions: string[]; updated_at: string | null; updated_by: string | null };
export type RolePoliciesResponse = { permissions: PermissionDefinition[]; roles: RolePolicy[]; assignment_source: string };

export async function fetchRolePolicies(accessToken: string): Promise<RolePoliciesResponse> {
  const response = await fetch("/api/v1/admin/roles", { credentials: "same-origin", headers: { Authorization: `Bearer ${accessToken}`, Accept: "application/json" } });
  if (!response.ok) throw await apiError(response, "Impossible de charger les droits");
  return response.json() as Promise<RolePoliciesResponse>;
}

export async function updateRolePolicy(accessToken: string, role: string, permissions: string[]): Promise<RolePolicy> {
  const response = await fetch(`/api/v1/admin/roles/${encodeURIComponent(role)}`, { method: "PUT", credentials: "same-origin",
    headers: { Authorization: `Bearer ${accessToken}`, "Content-Type": "application/json", Accept: "application/json" }, body: JSON.stringify({ permissions }) });
  if (!response.ok) throw await apiError(response, "Modification des droits refusée");
  return response.json() as Promise<RolePolicy>;
}

export type AuditEvent = { id: string; type: string; actor: string; actor_subject: string; resource_type: string;
  resource_id: string; outcome: string; details: Record<string, unknown>; source_ip: string | null; created_at: string };

export async function fetchAuditEvents(accessToken: string, filters: { type?: string; outcome?: string; actor?: string; page?: number } = {}): Promise<{ items: AuditEvent[]; total: number; limit: number; offset: number }> {
  const page = Math.max(1, filters.page ?? 1);
  const params = new URLSearchParams({ limit: "10", offset: String((page - 1) * 10) });
  if (filters.type) params.set("event_type", filters.type);
  if (filters.outcome) params.set("outcome", filters.outcome);
  if (filters.actor) params.set("actor", filters.actor);
  const response = await fetch(`/api/v1/audit?${params}`, { credentials: "same-origin", headers: { Authorization: `Bearer ${accessToken}`, Accept: "application/json" } });
  if (!response.ok) throw await apiError(response, "Impossible de charger le journal d’audit");
  return response.json() as Promise<{ items: AuditEvent[]; total: number; limit: number; offset: number }>;
}
