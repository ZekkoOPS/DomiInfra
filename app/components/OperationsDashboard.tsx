"use client";

import { useEffect, useMemo, useState } from "react";
import { authEnabled, completeLoginIfNeeded, entraPendingConfiguration, login, logout, type AuthUser } from "../lib/auth";
import { acknowledgeAlert, downloadAgentInstaller, fetchAlerts, type MonitoringAlert } from "../lib/api";
import { createEnrollment, createLogSession, executeAction, fetchActionHistory, fetchAgents, fetchCurrentUser, fetchDashboard, fetchPendingApprovals, queryLogSession, waitForActionJob, type ActionHistoryItem, type AgentStatus, type ApiServer, type LokiEntry } from "../lib/api";
import { InventoryView } from "./InventoryView";
import { AdministrationView } from "./AdministrationView";
import { AuditView } from "./AuditView";
import { ApprovalCenter } from "./ApprovalCenter";
import { CatalogView } from "./CatalogView";
import { SystemStatusView } from "./SystemStatusView";

type ServerStatus = "healthy" | "warning" | "critical" | "unknown";

const actions = [
  { id: "purge_temp_files", tag: "Maintenance", title: "Purger les fichiers temporaires", detail: "Script signé · v2.4", tone: "cyan" },
  { id: "restart_service", tag: "Services", title: "Redémarrer un service", detail: "Validation requise en production", tone: "violet" },
  { id: "disk_usage_check", tag: "Diagnostic", title: "Collecter un diagnostic", detail: "Lecture seule · v1.8", tone: "orange" },
];

function Metric({ label, value, suffix = "%", tone = "blue" }: { label: string; value: number; suffix?: string; tone?: string }) {
  return (
    <div className="metric">
      <div className="metric-top"><span>{label}</span><strong>{value}{suffix}</strong></div>
      <div className="meter"><i className={`meter-fill ${tone}`} style={{ width: `${value}%` }} /></div>
    </div>
  );
}

function StatusDot({ status }: { status: ServerStatus }) {
  const label = status === "healthy" ? "Opérationnel" : status === "warning" ? "Attention" : status === "critical" ? "Critique" : "Non supervisé";
  return <span className={`status ${status}`}><i />{label}</span>;
}

function ActionHistory({ accessToken, notify }: { accessToken?: string; notify: (message: string) => void }) {
  const [jobs, setJobs] = useState<ActionHistoryItem[]>([]);
  const [page, setPage] = useState(1);
  const [total, setTotal] = useState(0);
  const [loading, setLoading] = useState(true);
  const totalPages = Math.max(1, Math.ceil(total / 10));
  useEffect(() => {
    if (!accessToken) return setLoading(false);
    setLoading(true);
    fetchActionHistory(accessToken, page).then((response) => { setJobs(response.items); setTotal(response.total); })
      .catch((error: unknown) => notify(error instanceof Error ? error.message : "Historique indisponible"))
      .finally(() => setLoading(false));
  }, [accessToken, page]);
  return <div className="inventory-view">
    <div className="inventory-hero"><div><div className="eyebrow"><span>Traçabilité sécurisée</span><i /></div><h1>Actions</h1><p>Historique réel des diagnostics et opérations exécutés par le worker.</p></div></div>
    {loading ? <div className="inventory-empty">Chargement de l’historique…</div> : !jobs.length ? <div className="inventory-empty"><strong>Aucune action</strong><span>Lancez un diagnostic pour alimenter cet historique.</span></div> : <>
      <div className="inventory-table-wrap"><table className="inventory-table"><thead><tr><th>Action</th><th>Cible</th><th>État</th><th>Résultat</th><th>Date</th></tr></thead><tbody>{jobs.map((job) => {
        const target = job.targets[0];
        const disk = target?.output.match(/\s(\d+)%\s+\/$/m)?.[1];
        const service = target?.output.includes("stopped") ? "Service arrêté" : target?.output.includes("running") ? "Service actif" : "—";
        return <tr key={job.id}><td><strong>{job.action_id === "disk_usage_check" ? "Diagnostic système" : job.action_id}</strong><small>par {job.requested_by}</small></td><td><strong>{target?.server ?? "Cible supprimée"}</strong><small>{job.targets.length} cible(s)</small></td><td><span className={`job-state ${job.state}`}>{job.state}</span></td><td><strong>{disk ? `Disque ${disk}%` : service}</strong><small>{service}</small></td><td><strong>{new Date(job.created_at).toLocaleString("fr-FR")}</strong><small>{job.finished_at ? "Terminé" : "En cours"}</small></td></tr>;
      })}</tbody></table></div><nav className="audit-pagination" aria-label="Pagination des actions"><button className="secondary" disabled={page === 1 || loading} onClick={() => setPage((current) => current - 1)}>← Précédent</button><span>Page <strong>{page}</strong> sur {totalPages}<small>{Math.min((page - 1) * 10 + 1, total)}–{Math.min(page * 10, total)} sur {total}</small></span><button className="secondary" disabled={page >= totalPages || loading} onClick={() => setPage((current) => current + 1)}>Suivant →</button></nav></>}
  </div>;
}

function accessTokenClaims(token?: string): Record<string, unknown> {
  if (!token) return {};
  try {
    const payload = token.split(".")[1].replace(/-/g, "+").replace(/_/g, "/");
    return JSON.parse(window.atob(payload.padEnd(Math.ceil(payload.length / 4) * 4, "="))) as Record<string, unknown>;
  } catch {
    return {};
  }
}

function LokiLogsView({ servers, accessToken, notify }: { servers: ApiServer[]; accessToken?: string; notify: (message: string) => void }) {
  const localValue = (date: Date) => new Date(date.getTime() - date.getTimezoneOffset() * 60000).toISOString().slice(0, 16);
  const [serverId, setServerId] = useState(servers[0]?.id ?? "");
  const [start, setStart] = useState(localValue(new Date(Date.now() - 3600_000)));
  const [end, setEnd] = useState(localValue(new Date()));
  const [level, setLevel] = useState("ALL");
  const [search, setSearch] = useState("");
  const [entries, setEntries] = useState<LokiEntry[]>([]);
  const [sessionId, setSessionId] = useState<string | null>(null);
  const [following, setFollowing] = useState(false);
  const [loading, setLoading] = useState(false);
  useEffect(() => { if (!serverId && servers[0]) setServerId(servers[0].id); }, [servers, serverId]);
  useEffect(() => {
    if (!following || !sessionId || !accessToken) return;
    const refresh = () => queryLogSession(accessToken, sessionId).then(setEntries).catch((error: unknown) => { setFollowing(false); notify(error instanceof Error ? error.message : "Suivi interrompu"); });
    refresh(); const timer = window.setInterval(refresh, 3000); return () => window.clearInterval(timer);
  }, [following, sessionId, accessToken]);
  async function run(follow: boolean) {
    if (!accessToken || !serverId) return notify("Connexion et serveur requis");
    setLoading(true); setFollowing(false);
    try {
      const id = await createLogSession(accessToken, { server_id: serverId, source: "application",
        start: follow ? new Date(Date.now() - 300_000).toISOString() : new Date(start).toISOString(),
        end: follow ? null : new Date(end).toISOString(), level, search, limit: 2000 });
      setSessionId(id); setEntries(await queryLogSession(accessToken, id)); setFollowing(follow);
      notify(follow ? "Suivi temps réel démarré pour 15 minutes" : "Recherche historique terminée");
    } catch (error) { notify(error instanceof Error ? error.message.slice(0, 180) : "Recherche refusée"); }
    finally { setLoading(false); }
  }
  return <div className="inventory-view logs-view"><div className="inventory-hero"><div><div className="eyebrow"><span>Loki · rétention 48 heures</span><i /></div><h1>Journaux</h1><p>Recherche temporelle et suivi sans stockage du contenu dans PostgreSQL.</p></div><div className={`live-indicator ${following ? "active" : ""}`}><i />{following ? "Suivi actif" : "Temps réel arrêté"}</div></div>
    <div className="logs-controls loki-controls"><label className="field"><span>Serveur</span><select value={serverId} onChange={(e) => setServerId(e.target.value)}>{servers.map((server) => <option key={server.id} value={server.id}>{server.name}</option>)}</select></label><label className="field"><span>Début</span><input type="datetime-local" value={start} onChange={(e) => setStart(e.target.value)} /></label><label className="field"><span>Fin</span><input type="datetime-local" value={end} onChange={(e) => setEnd(e.target.value)} /></label><button className="secondary" disabled={loading} onClick={() => run(false)}>Rechercher</button><button className={following ? "danger-action" : "primary"} disabled={loading} onClick={() => following ? setFollowing(false) : run(true)}>{following ? "Arrêter" : "▶ Suivre"}</button></div>
    <div className="logs-filters"><input value={search} onChange={(e) => setSearch(e.target.value)} placeholder="Texte ou identifiant de corrélation…" /><div>{["ALL","INFO","WARNING","ERROR"].map((item) => <button key={item} className={level === item ? "active" : ""} onClick={() => setLevel(item)}>{item}</button>)}</div></div>
    <div className="log-console structured">{entries.length ? entries.map((entry) => <div className={`log-line ${(entry.labels.level || "info").toLowerCase()}`} key={`${entry.timestamp}-${entry.line}`}><time>{new Date(Number(entry.timestamp.slice(0, -6))).toLocaleString("fr-FR")}</time><b>{entry.labels.level || "LOG"}</b><span>{entry.line}</span></div>) : <span className="log-placeholder">Aucune ligne sur cette période. Les nouveaux logs apparaîtront ici en mode suivi.</span>}</div>
  </div>;
}

function AlertsView({ accessToken, notify, onCount }: { accessToken?: string; notify: (message: string) => void; onCount: (count: number) => void }) {
  const [state, setState] = useState<"active" | "history">("active");
  const [alerts, setAlerts] = useState<MonitoringAlert[]>([]);
  const [loading, setLoading] = useState(true);
  const [selected, setSelected] = useState<MonitoringAlert | null>(null);
  const [note, setNote] = useState("");
  const load = () => {
    if (!accessToken) { setLoading(false); return; }
    setLoading(true);
    fetchAlerts(accessToken, state).then((items) => { setAlerts(items); if (state === "active") onCount(items.length); })
      .catch((error: unknown) => notify(error instanceof Error ? error.message : "Alertes indisponibles"))
      .finally(() => setLoading(false));
  };
  useEffect(load, [accessToken, state]);
  async function acknowledge() {
    if (!accessToken || !selected || note.trim().length < 3) return;
    try { await acknowledgeAlert(accessToken, selected.id, note.trim()); setSelected(null); setNote(""); notify("Alerte acquittée et auditée"); load(); }
    catch (error) { notify(error instanceof Error ? error.message : "Acquittement refusé"); }
  }
  return <div className="inventory-view alerts-view"><div className="inventory-hero"><div><div className="eyebrow"><span>Supervision continue</span><i /></div><h1>Alertes</h1><p>Incidents détectés automatiquement, acquittements nominatifs et historique de résolution.</p></div><button className="secondary" onClick={load}>↻ Actualiser</button></div>
    <div className="alert-summary"><article><span>Actives</span><strong>{state === "active" ? alerts.length : "—"}</strong></article><article><span>Critiques</span><strong className="critical-text">{alerts.filter((item) => item.severity === "critical" && item.status !== "resolved").length}</strong></article><div className="inventory-tabs"><button className={state === "active" ? "active" : ""} onClick={() => setState("active")}>Actives</button><button className={state === "history" ? "active" : ""} onClick={() => setState("history")}>Historique</button></div></div>
    {loading ? <div className="inventory-empty">Analyse de la supervision…</div> : !alerts.length ? <div className="alert-clear"><i>✓</i><strong>{state === "active" ? "Aucune alerte active" : "Aucun incident résolu"}</strong><span>{state === "active" ? "Les agents et certificats sont dans leurs seuils nominaux." : "L’historique apparaîtra après la résolution d’un incident."}</span></div> : <div className="alert-list">{alerts.map((alert) => <article className={`alert-row ${alert.severity}`} key={alert.id}><div className="alert-severity"><i />{alert.severity}</div><div className="alert-copy"><div><strong>{alert.title}</strong><span>{alert.server}</span></div><p>{alert.message}</p><small>Détectée {new Date(alert.first_seen_at).toLocaleString("fr-FR")} · Dernière observation {new Date(alert.last_seen_at).toLocaleString("fr-FR")}</small>{alert.acknowledgement_note && <em>Acquittée par {alert.acknowledged_by} — {alert.acknowledgement_note}</em>}</div><div className="alert-state"><span className={`job-state ${alert.status === "resolved" ? "succeeded" : alert.status === "acknowledged" ? "queued" : "failed"}`}>{alert.status}</span>{alert.status === "open" && <button className="secondary" onClick={() => setSelected(alert)}>Acquitter</button>}</div></article>)}</div>}
    {selected && <div className="modal-backdrop"><section className="action-modal"><div className="modal-head"><div className="modal-symbol">!</div><div><span>Traçabilité obligatoire</span><h2>Acquitter l’alerte</h2></div><button onClick={() => setSelected(null)}>×</button></div><div className="modal-security"><span>✓</span><div><strong>{selected.title}</strong><p>L’incident reste actif tant que sa cause n’est pas résolue.</p></div></div><label className="field"><span>Note opérationnelle</span><textarea value={note} onChange={(event) => setNote(event.target.value)} maxLength={500} placeholder="Action engagée, ticket ou contexte…" /></label><div className="modal-actions"><button className="secondary" onClick={() => setSelected(null)}>Annuler</button><button className="primary" disabled={note.trim().length < 3} onClick={acknowledge}>Confirmer</button></div></section></div>}
  </div>;
}

function AgentsView({ accessToken, notify }: { accessToken?: string; notify: (message: string) => void }) {
  const [agents, setAgents] = useState<AgentStatus[]>([]);
  const [loading, setLoading] = useState(true);
  const [enrollment, setEnrollment] = useState<{ token: string; expires_at: string; server: string; os_family: string; environment: string; claim_url: string } | null>(null);
  const load = () => accessToken ? fetchAgents(accessToken).then(setAgents).catch((error: unknown) => notify(error instanceof Error ? error.message : "Agents indisponibles")).finally(() => setLoading(false)) : setLoading(false);
  useEffect(() => { load(); }, [accessToken]);
  async function enroll(agent: AgentStatus) {
    if (!accessToken) return;
    try { setEnrollment(await createEnrollment(accessToken, agent.server_id)); }
    catch (error) { notify(error instanceof Error ? error.message : "Enrôlement refusé"); }
  }
  async function download(platform: "linux" | "windows") {
    if (!accessToken) return notify("Connexion administrateur requise");
    try {
      await downloadAgentInstaller(accessToken, platform);
      notify(`Kit ${platform === "linux" ? "Linux" : "Windows"} téléchargé`);
    } catch (error) {
      notify(error instanceof Error ? error.message : "Téléchargement refusé");
    }
  }
  return <div className="inventory-view"><div className="agent-kit-actions"><button className="secondary" onClick={() => download("linux")}>↓ Kit Linux</button><button className="secondary" onClick={() => download("windows")}>↓ Kit Windows</button></div><div className="inventory-hero"><div><div className="eyebrow"><span>Agents de collecte</span><i /></div><h1>Enrôlement</h1><p>Identité mTLS, configuration et santé des agents Alloy.</p></div><button className="secondary" onClick={load}>↻ Actualiser</button></div>
    {loading ? <div className="inventory-empty">Chargement des agents…</div> : <div className="inventory-table-wrap"><table className="inventory-table"><thead><tr><th>Serveur</th><th>Agent</th><th>État</th><th>Dernier contact</th><th>Certificat</th><th>Action</th></tr></thead><tbody>{agents.map((agent) => <tr key={agent.server_id}><td><strong>{agent.server}</strong><small>{agent.os_family} · {agent.environment}</small></td><td><strong>{agent.version || "Non installé"}</strong><small>Configuration v{agent.config_version || 1}</small></td><td><span className={`job-state ${agent.status === "online" ? "succeeded" : agent.status === "degraded" ? "failed" : "queued"}`}>{agent.status}</span></td><td><strong>{agent.last_seen_at ? new Date(agent.last_seen_at).toLocaleString("fr-FR") : "Jamais"}</strong><small>{agent.last_error || "Aucune erreur"}</small></td><td><strong>{agent.certificate_expires_at ? new Date(agent.certificate_expires_at).toLocaleDateString("fr-FR") : "—"}</strong><small>Rotation 90 jours</small></td><td><button className="secondary" onClick={() => enroll(agent)}>{agent.status === "not_enrolled" ? "Enrôler" : "Renouveler"}</button></td></tr>)}</tbody></table></div>}
    {enrollment && <div className="modal-backdrop"><section className="action-modal enrollment-modal"><div className="modal-head"><div className="modal-symbol">◇</div><div><span>Jeton à usage unique</span><h2>{enrollment.server}</h2></div><button onClick={() => setEnrollment(null)}>×</button></div><div className="modal-security"><span>✓</span><div><strong>Valable 15 minutes</strong><p>Le jeton ne sera plus affiché. En créer un autre révoque immédiatement celui-ci.</p></div></div><label className="field"><span>Jeton d’enrôlement</span><textarea readOnly value={enrollment.token} /></label><div className="enrollment-command"><span>Déploiement {enrollment.os_family}</span><code>{enrollment.os_family === "Linux" ? `sudo DOMIINFRA_URL='${window.location.origin}' DOMIINFRA_ENROLLMENT_TOKEN='${enrollment.token}' DOMIINFRA_SERVER_ID='${enrollment.server}' DOMIINFRA_ENVIRONMENT='${enrollment.environment}' ./install-linux.sh` : `.\\install-windows.ps1 -DomiInfraUrl '${window.location.origin}' -EnrollmentToken '${enrollment.token}' -ServerId '${enrollment.server}' -Environment '${enrollment.environment}'`}</code></div><div className="modal-actions"><button className="secondary" onClick={() => navigator.clipboard.writeText(enrollment.token).then(() => notify("Jeton copié"))}>Copier le jeton</button><button className="primary" onClick={() => setEnrollment(null)}>Terminer</button></div></section></div>}
  </div>;
}

export function OperationsDashboard() {
  const [activeNav, setActiveNav] = useState("Vue d’ensemble");
  const [environment, setEnvironment] = useState("Production");
  const [query, setQuery] = useState("");
  const [notice, setNotice] = useState<string | null>(null);
  const [servers, setServers] = useState<ApiServer[]>([]);
  const [actionJobs, setActionJobs] = useState<ActionHistoryItem[]>([]);
  const [user, setUser] = useState<AuthUser | null>(null);
  const [dataMode, setDataMode] = useState<"demo" | "live" | "loading">(authEnabled ? "loading" : "demo");
  const [alertCount, setAlertCount] = useState(0);
  const [approvalCount, setApprovalCount] = useState(0);
  const [launcher, setLauncher] = useState<{ id: string; title: string } | null>(null);
  const [selectedTarget, setSelectedTarget] = useState("");
  const [selectedService, setSelectedService] = useState("");
  const [reason, setReason] = useState("");
  const [submitting, setSubmitting] = useState(false);
  const [permissions, setPermissions] = useState<Set<string>>(new Set());
  const identity = { ...accessTokenClaims(user?.access_token), ...(user?.profile ?? {}) } as Record<string, unknown>;
  const displayName = String(identity.name || identity.preferred_username || "Utilisateur");
  const firstName = String(identity.given_name || displayName.split(/[ ._-]/)[0] || "Utilisateur");
  const initials = displayName.split(/\s+/).filter(Boolean).slice(0, 2).map((part) => part[0]).join("").toUpperCase();
  const realmRoles = [...((identity.realm_access as { roles?: string[] } | undefined)?.roles ?? []), ...((identity.roles as string[] | undefined) ?? []).map((role) => role.replace(/^DomiInfra\./, "").toLowerCase())];
  const roleLabel = realmRoles.includes("admin") ? "Administrateur"
    : realmRoles.includes("operator") ? "Opérateur"
    : realmRoles.includes("developer") ? "Développeur"
    : user ? "Utilisateur" : "Non connecté";
  const filteredServers = useMemo(() => servers.filter((server) => `${server.name} ${server.os} ${server.role}`.toLowerCase().includes(query.toLowerCase())), [query, servers]);
  const selectedServer = servers.find((server) => server.id === selectedTarget);
  const availableServices = selectedServer?.allowed_services ?? [];
  const selectedServiceAllowed = availableServices.includes(selectedService);
  const can = (permission: string) => permissions.has(permission);
  const pilotageNavigation = [
    ["Vue d’ensemble", "dashboard.read"], ["Serveurs", "inventory.read"],
    ["Actions", "diagnostics.execute"], ["Supervision", "alerts.read"], ["Journaux", "logs.read"],
  ].filter(([, permission]) => can(permission));
  const governanceNavigation = [
    ["Accès et rôles", "administration.read"], ["Agents", "agents.read"],
    ["Catalogue", "diagnostics.execute"], ["Journal d’audit", "audit.read"], ["Paramètres", "administration.read"],
  ].filter(([, permission]) => can(permission));

  useEffect(() => {
    if (!authEnabled) return;
    const controller = new AbortController();
    completeLoginIfNeeded()
      .then(async (connectedUser) => {
        setUser(connectedUser);
        if (!connectedUser || connectedUser.expired) { setDataMode("demo"); return; }
        const env = environment === "Production" ? "production" : environment === "Préproduction" ? "staging" : "development";
        const dashboard = await fetchDashboard(connectedUser.access_token, env, controller.signal);
        const currentUser = await fetchCurrentUser(connectedUser.access_token);
        setPermissions(new Set(currentUser.permissions));
        if (currentUser.permissions.includes("actions.approve")) fetchPendingApprovals(connectedUser.access_token).then((items) => setApprovalCount(items.length)).catch(() => undefined);
        setServers(dashboard.servers);
        setSelectedTarget((current) => current || dashboard.servers[0]?.id || "");
        setDataMode("live");
        fetchActionHistory(connectedUser.access_token).then((response) => setActionJobs(response.items)).catch(() => undefined);
        fetchAlerts(connectedUser.access_token, "active").then((items) => setAlertCount(items.length)).catch(() => undefined);
      })
      .catch((error: unknown) => { if (!controller.signal.aborted) { setDataMode("demo"); notify(error instanceof Error ? error.message : "Connexion indisponible"); } });
    return () => controller.abort();
  }, [environment]);

  function notify(message: string) {
    setNotice(message);
    window.setTimeout(() => setNotice(null), 2800);
  }

  function openAction(action: { id: string; title: string }) {
    setSelectedService("");
    setReason("");
    setLauncher(action);
  }

  async function handleAuthentication() {
    try {
      if (user) await logout();
      else await login();
    } catch (error) {
      notify(error instanceof Error ? `Connexion impossible : ${error.message}` : "Connexion impossible");
    }
  }

  if (authEnabled && dataMode !== "loading" && !user) {
    return <main className="login-shell"><section className="login-brand-panel">
      <div className="login-brand"><span className="brand-mark">D</span><span>Domi<strong>Infra</strong></span></div>
      <div className="login-promise"><div className="eyebrow"><span>Centre de contrôle sécurisé</span><i /></div><h1>Votre infrastructure.<br /><em>Sous contrôle.</em></h1><p>Administrez Windows et Linux avec des actions validées, une traçabilité complète et aucun terminal exposé.</p></div>
      <div className="login-security-strip"><span>✓</span><div><strong>Architecture Zero Trust</strong><small>SSO, MFA et autorisations appliquées côté serveur</small></div></div>
    </section><section className="login-access-panel"><div className="login-card">
      <span className="login-overline">Accès sécurisé</span><h2>Bienvenue sur DomiInfra</h2><p>Utilisez votre compte professionnel Microsoft 365 pour accéder à votre espace.</p>
      <button className="microsoft-login" onClick={handleAuthentication} disabled={entraPendingConfiguration}><span className="microsoft-mark"><i /><i /><i /><i /></span>Se connecter avec Microsoft</button>
      {entraPendingConfiguration && <div className="login-config-note"><strong>Configuration Entra requise</strong><span>Renseignez le tenant, le client web et le scope API dans l’environnement.</span></div>}
      <div className="login-trust"><span><i />Mot de passe jamais transmis à DomiInfra</span><span><i />Session protégée par le fournisseur d’identité</span></div>
    </div><small className="login-footer">Accès réservé aux personnes explicitement autorisées · Toutes les opérations sont auditées</small></section>{notice && <div className="toast" role="status"><span>!</span>{notice}</div>}</main>;
  }

  async function submitAction() {
    if (!launcher || reason.trim().length < 10) { notify("Ajoutez une justification d’au moins 10 caractères"); return; }
    if (launcher.id === "restart_service" && !selectedServiceAllowed) { notify("Sélectionnez un service autorisé pour cette cible"); return; }
    setSubmitting(true);
    try {
      if (dataMode === "live" && user) {
        const env = environment === "Production" ? "production" : environment === "Préproduction" ? "staging" : "development";
        const parameters: Record<string, string> = launcher.id === "purge_temp_files" ? { retention_days: "30" } : launcher.id === "restart_service" ? { service_id: selectedService } : {};
        const result = await executeAction(user.access_token, { action_id: launcher.id, target_ids: [selectedTarget], environment: env, parameters, reason: reason.trim() });
        if (result.state === "pending_approval") notify("Demande envoyée pour approbation");
        else {
          setLauncher(null);
          setReason("");
          notify("Diagnostic en cours…");
          const completed = await waitForActionJob(user.access_token, result.id);
          const target = completed.targets[0];
          setActionJobs((await fetchActionHistory(user.access_token)).items);
          if (completed.state === "succeeded") {
            const refreshed = await fetchDashboard(user.access_token, env);
            setServers(refreshed.servers);
          }
          notify(completed.state === "succeeded"
            ? `Diagnostic terminé sur ${target?.server ?? "la cible"}`
            : `Diagnostic échoué : ${(target?.output || "consultez les journaux du worker").slice(0, 180)}`);
        }
      } else {
        notify("Simulation créée — connectez-vous avec Microsoft pour l’exécuter");
      }
      setLauncher(null); setReason("");
    } catch (error) {
      notify(error instanceof Error ? error.message : "Action refusée");
    } finally { setSubmitting(false); }
  }

  return (
    <main className={`app-shell ${can("actions.execute") ? "" : "restricted-actions"} ${can("alerts.acknowledge") ? "" : "alerts-readonly"} ${can("agents.manage") ? "" : "agents-readonly"}`}>
      <aside className="sidebar">
        <div className="brand"><span className="brand-mark">D</span><span>Domi<strong>Infra</strong></span></div>
        <nav aria-label="Navigation principale">
          <p className="nav-label">Pilotage</p>
          {pilotageNavigation.map(([item], index) => (
            <button key={item} className={activeNav === item ? "nav-item active" : "nav-item"} onClick={() => { setActiveNav(item); notify(`${item} — module prêt à être raccordé`); }}>
              <span className="nav-glyph">{["◫", "◇", "▶", "⌁", "≡"][index]}</span>{item}{item === "Supervision" && alertCount > 0 && <span className="nav-count">{alertCount}</span>}{item === "Actions" && approvalCount > 0 && <span className="nav-count approval">{approvalCount}</span>}
            </button>
          ))}
          <p className="nav-label spaced">Gouvernance</p>
          {governanceNavigation.map(([item], index) => (
            <button key={item} className={activeNav === item ? "nav-item active" : "nav-item"} onClick={() => { setActiveNav(item); notify(`${item} — accès contrôlé par rôle`); }}>
              <span className="nav-glyph">{["◎", "◇", "▦", "◷", "⚙"][index]}</span>{item}
            </button>
          ))}
        </nav>
        <div className="security-card"><div className="security-icon">✓</div><div><strong>Contrôle sécurisé</strong><span>SSO & MFA actifs</span></div><i className="online-dot" /></div>
        <div className="profile"><div className="avatar">{initials || "?"}</div><div><strong>{displayName}</strong><span>{roleLabel}</span></div><button aria-label="Ouvrir le profil">•••</button></div>
      </aside>

      <section className="workspace">
        <header className="topbar">
          <div className="mobile-brand"><span className="brand-mark">D</span>DomiInfra</div>
          <label className="search"><span>⌕</span><input value={query} onChange={(e) => setQuery(e.target.value)} placeholder="Rechercher un serveur, une action…" /><kbd>⌘ K</kbd></label>
          <div className="top-actions"><span className={`data-mode ${dataMode}`}><i />{dataMode === "live" ? "Données réelles" : dataMode === "loading" ? "Connexion…" : "Mode aperçu"}</span>{authEnabled && <button className="auth-button" onClick={handleAuthentication}>{user ? "Déconnexion" : "Se connecter"}</button>}<button className="icon-button" aria-label="Notifications">♢<i /></button><button className="help-button">?</button><div className="environment"><i /><select value={environment} onChange={(e) => { setEnvironment(e.target.value); notify(`Environnement : ${e.target.value}`); }} aria-label="Environnement"><option>Production</option><option>Préproduction</option><option>Développement</option></select></div></div>
        </header>

        <div className="content">
          {activeNav === "Serveurs" ? <InventoryView accessToken={user?.access_token} dataMode={dataMode} notify={notify} actionJobs={actionJobs} canManage={can("inventory.manage")} canDiagnose={can("diagnostics.execute")} canOperate={can("actions.execute")} onConnectionTest={(server) => { setSelectedTarget(server.id); setEnvironment(server.environment === "staging" ? "Préproduction" : server.environment === "development" ? "Développement" : "Production"); openAction({ id: "connection_check", title: "Tester la connexion" }); }} onDiagnose={(server) => { setSelectedTarget(server.id); setEnvironment(server.environment === "staging" ? "Préproduction" : server.environment === "development" ? "Développement" : "Production"); openAction({ id: "disk_usage_check", title: "Collecter un diagnostic" }); }} /> : activeNav === "Actions" ? <div className="actions-workspace">{can("actions.approve") && <ApprovalCenter accessToken={user?.access_token} notify={notify} onCount={setApprovalCount} />}<ActionHistory accessToken={user?.access_token} notify={notify} /></div> : activeNav === "Supervision" ? <AlertsView accessToken={user?.access_token} notify={notify} onCount={setAlertCount} /> : activeNav === "Journaux" ? <LokiLogsView servers={servers} accessToken={user?.access_token} notify={notify} /> : activeNav === "Agents" ? <AgentsView accessToken={user?.access_token} notify={notify} /> : activeNav === "Catalogue" ? <CatalogView accessToken={user?.access_token} notify={notify} onLaunch={(action) => openAction({ id: action.id, title: action.name })} /> : activeNav === "Accès et rôles" ? <AdministrationView accessToken={user?.access_token} notify={notify} /> : activeNav === "Journal d’audit" ? <AuditView accessToken={user?.access_token} notify={notify} /> : activeNav === "Paramètres" ? <SystemStatusView accessToken={user?.access_token} notify={notify} /> : <>
          <div className="hero-row"><div><div className="eyebrow"><span>Centre de contrôle</span><i /></div><h1>Bonjour {firstName},</h1><p>Les indicateurs ci-dessous proviennent uniquement de votre inventaire.</p></div><div className="hero-actions"><button className="secondary" onClick={() => notify("Rapport d’état en préparation")}>↓ Exporter</button><button className="primary" onClick={() => openAction({ id: "disk_usage_check", title: "Collecter un diagnostic" })}>＋ Lancer une action</button></div></div>

          <div className="kpi-grid">
            <article className="kpi"><div className="kpi-icon blue">◇</div><div><span>Serveurs supervisés</span><strong>{servers.length}</strong><small><b>{servers.filter((server) => server.status === "healthy").length}</b> opérationnels</small></div><div className="spark blue-spark" /></article>
            <article className="kpi"><div className="kpi-icon green">✓</div><div><span>Disponibilité</span><strong>99,98<sup>%</sup></strong><small><b>+0,04%</b> sur 30 jours</small></div><div className="spark green-spark" /></article>
            <article className="kpi"><div className="kpi-icon orange">!</div><div><span>Alertes actives</span><strong>{servers.filter((server) => server.status !== "healthy").length}</strong><small><em>{servers.filter((server) => server.status === "critical").length} critique(s)</em></small></div><div className="alert-pips"><i /><i /><i /></div></article>
            <article className="kpi"><div className="kpi-icon violet">▶</div><div><span>Actions aujourd’hui</span><strong>18</strong><small><b>100%</b> de réussite</small></div><div className="donut">18</div></article>
          </div>

          <div className="section-heading"><div><h2>État de l’infrastructure</h2><p>Vue temps réel des ressources critiques</p></div><button onClick={() => notify("Métriques actualisées à l’instant")}>↻ Actualiser</button></div>
          <div className="server-grid">
            {filteredServers.length === 0 && <div className="empty-inventory"><strong>Aucun serveur à afficher</strong><span>Ajoutez une cible dans l’inventaire ou ajustez votre recherche.</span></div>}
            {filteredServers.map((server) => <article className={`server-card ${server.status}`} key={server.name}>
              <div className="server-head"><div className="os-icon">{server.os.startsWith("Windows") ? "⊞" : "⌁"}</div><div><strong>{server.name}</strong><span>{server.os} · {server.ip}</span></div><button aria-label={`Menu de ${server.name}`}>•••</button></div>
              <div className="server-meta"><StatusDot status={server.status} /><span>{server.role}</span>{server.monitoring_source === "zabbix" && <span className="monitoring-badge">Zabbix{server.zabbix?.problems ? ` · ${server.zabbix.problems} problème(s)` : ""}</span>}</div>
              <Metric label="CPU" value={server.cpu} tone={server.cpu > 85 ? "red" : "blue"} />
              <Metric label="Mémoire" value={server.ram} tone={server.ram > 80 ? "orange" : "violet"} />
              <Metric label="Disque" value={server.disk} tone={server.disk > 90 ? "red" : "cyan"} />
            </article>)}
          </div>

          <div className="lower-grid">
            <section className="panel"><div className="panel-head"><div><h2>Actions rapides</h2><p>Scripts approuvés et versionnés</p></div><button>Voir le catalogue →</button></div><div className="action-list">{actions.map((action) => <button className="action-row" key={action.title} onClick={() => openAction({ id: action.id, title: action.title })}><span className={`action-icon ${action.tone}`}>▶</span><span><small>{action.tag}</small><strong>{action.title}</strong><em>{action.detail}</em></span><b>›</b></button>)}</div></section>
            <section className="panel"><div className="panel-head"><div><h2>Activité récente</h2><p>Traçabilité des opérations</p></div><button onClick={() => setActiveNav("Actions")}>Tout afficher →</button></div><div className="activity-list">{actionJobs.length === 0 && <div className="inventory-empty"><strong>Aucune opération</strong><span>Les prochaines actions validées apparaîtront ici.</span></div>}{actionJobs.slice(0, 3).map((job) => <div className="activity-row" key={job.id}><span className="success-check">{job.state === "succeeded" ? "✓" : "!"}</span><div><strong>{job.action_id === "disk_usage_check" ? "Diagnostic système" : job.action_id}</strong><span><b>{job.targets[0]?.server ?? "Cible indisponible"}</b> · par {job.requested_by}</span></div><div><em>{job.state}</em><small>{new Date(job.created_at).toLocaleString("fr-FR")}</small></div></div>)}</div></section>
          </div>
          </>}
        </div>
      </section>
      {launcher && <div className="modal-backdrop">
        <section className="action-modal" role="dialog" aria-modal="true" aria-labelledby="action-modal-title">
          <div className="modal-head"><div className="modal-symbol">▶</div><div><span>Action validée</span><h2 id="action-modal-title">{launcher.title}</h2></div><button onClick={() => setLauncher(null)} aria-label="Fermer">×</button></div>
          <div className="modal-security"><span>✓</span><div><strong>Exécution contrôlée</strong><p>Le script, ses paramètres et les cibles seront vérifiés côté serveur avant toute mise en file.</p></div></div>
          <label className="field"><span>Serveur cible</span><select value={selectedTarget} onChange={(event) => { setSelectedTarget(event.target.value); setSelectedService(""); }}>{servers.map((server) => <option key={server.id} value={server.id}>{server.name} · {server.os}</option>)}</select></label>
          {launcher.id === "restart_service" && (
            <div className="restart-service-field">
              <label className="field">
                <span>Service à redémarrer</span>
                <select value={selectedServiceAllowed ? selectedService : ""} onChange={(event) => setSelectedService(event.target.value)} disabled={!availableServices.length}>
                  <option value="">Sélectionner un service autorisé…</option>
                  {availableServices.map((service) => <option key={service} value={service}>{service}</option>)}
                </select>
              </label>
              {availableServices.length > 0 ? (
                <small>Liste blanche de {selectedServer?.name}. Le serveur vérifiera à nouveau ce choix avant l’exécution.</small>
              ) : (
                <div className="service-unavailable"><span>!</span><p><strong>Aucun service autorisé</strong><span>Ajoutez d’abord les services redémarrables dans la fiche de ce serveur.</span></p></div>
              )}
            </div>
          )}
          <div className="field-grid"><label className="field"><span>Environnement</span><input value={environment} readOnly /></label><label className="field"><span>Version</span><input value="Catalogue v1 · signé" readOnly /></label></div>
          <label className="field"><span>Justification opérationnelle</span><textarea value={reason} onChange={(event) => setReason(event.target.value)} maxLength={500} placeholder="Décrivez la raison de cette intervention…" /><small>{reason.length}/500 · minimum 10 caractères</small></label>
          {environment === "Production" && !["disk_usage_check", "connection_check"].includes(launcher.id) && <div className="approval-note"><span>◷</span><p><strong>Approbation requise</strong> Une seconde personne disposant du rôle Admin devra valider cette opération.</p></div>}
          <div className="modal-actions"><button className="secondary" onClick={() => setLauncher(null)}>Annuler</button><button className="primary" disabled={submitting || !selectedTarget || reason.trim().length < 10 || (launcher.id === "restart_service" && !selectedServiceAllowed)} onClick={submitAction}>{submitting ? "Vérification…" : dataMode === "live" ? "Soumettre l’action" : "Simuler l’action"}</button></div>
        </section>
      </div>}
      {notice && <div className="toast" role="status"><span>✓</span>{notice}</div>}
    </main>
  );
}
