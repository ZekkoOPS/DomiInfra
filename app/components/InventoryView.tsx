"use client";

import { useEffect, useMemo, useState } from "react";
import { createServer, deleteServer, fetchServers, updateServer, type ActionHistoryItem, type InventoryServer, type ServerPayload } from "../lib/api";

type Props = { accessToken?: string; dataMode: "demo" | "live" | "loading"; notify: (message: string) => void; actionJobs: ActionHistoryItem[]; onDiagnose: (server: InventoryServer) => void; onConnectionTest: (server: InventoryServer) => void; canManage: boolean; canDiagnose: boolean; canOperate: boolean };
type InventoryForm = Omit<ServerPayload, "enabled">;
const emptyForm: InventoryForm = { name: "", hostname: "", ip_address: "", operating_system: "Ubuntu 24.04", os_family: "Linux", role: "Application", description: "", environment: "production", transport: "ssh", connection_port: 22, credential_ref: "", allowed_services: [] };

export function InventoryView({ accessToken, dataMode, notify, actionJobs, onDiagnose, onConnectionTest, canManage, canDiagnose, canOperate }: Props) {
  const [items, setItems] = useState<InventoryServer[]>([]);
  const [loading, setLoading] = useState(false);
  const [open, setOpen] = useState(false);
  const [editingId, setEditingId] = useState<string | null>(null);
  const [selected, setSelected] = useState<InventoryServer | null>(null);
  const [filter, setFilter] = useState("all");
  const [form, setForm] = useState(emptyForm);
  const [serviceDraft, setServiceDraft] = useState("");
  const [serviceError, setServiceError] = useState("");
  const visible = useMemo(() => filter === "all" ? items : items.filter((server) => server.environment === filter), [items, filter]);
  const latestConnectionTest = selected ? actionJobs.find((job) => job.action_id === "connection_check" && job.targets.some((target) => target.server === selected.name)) : undefined;

  useEffect(() => {
    if (!accessToken || dataMode !== "live") return;
    const timer = window.setTimeout(() => {
      setLoading(true);
      fetchServers(accessToken).then(setItems).catch((error: unknown) => notify(error instanceof Error ? error.message : "Inventaire indisponible")).finally(() => setLoading(false));
    }, 0);
    return () => window.clearTimeout(timer);
  }, [accessToken, dataMode]);

  function changeFamily(family: "Linux" | "Windows") { setForm((current) => ({ ...current, os_family: family, transport: family === "Windows" ? "winrm" : "ssh", connection_port: family === "Windows" ? 5986 : 22, operating_system: family === "Windows" ? "Windows Server 2022" : "Ubuntu 24.04" })); }
  function openCreate() { setEditingId(null); setForm(emptyForm); setServiceDraft(""); setServiceError(""); setOpen(true); }
  function openEdit(server: InventoryServer) { setEditingId(server.id); setForm({ name: server.name, hostname: server.hostname, ip_address: server.ip, operating_system: server.os, os_family: server.os_family, role: server.role, description: server.description, environment: server.environment, transport: server.transport, connection_port: server.port, credential_ref: server.credential_ref, allowed_services: [...server.allowed_services] }); setServiceDraft(""); setServiceError(""); setOpen(true); }
  function payload(): ServerPayload { const pending = serviceDraft.split(",").map((value) => value.trim()).filter(Boolean); return { ...form, credential_ref: form.credential_ref || `secret/data/domiinfra/hosts/${form.name}`, allowed_services: [...new Set([...form.allowed_services, ...pending])] }; }
  function addServices(raw = serviceDraft) {
    const candidates = raw.split(",").map((value) => value.trim()).filter(Boolean);
    if (!candidates.length) return;
    const invalid = candidates.find((value) => !/^[A-Za-z0-9][A-Za-z0-9_.@:-]{0,127}$/.test(value));
    if (invalid) { setServiceError(`« ${invalid} » n’est pas un nom technique valide.`); return; }
    const merged = [...form.allowed_services];
    for (const service of candidates) if (!merged.includes(service)) merged.push(service);
    if (merged.length > 50) { setServiceError("Maximum 50 services autorisés par serveur."); return; }
    setForm((current) => ({ ...current, allowed_services: merged })); setServiceDraft(""); setServiceError("");
  }
  function removeService(service: string) { setForm((current) => ({ ...current, allowed_services: current.allowed_services.filter((item) => item !== service) })); }

  async function submit() {
    if (!accessToken) return notify("Connectez-vous pour modifier l’inventaire");
    const pending = serviceDraft.split(",").map((value) => value.trim()).filter(Boolean);
    const invalid = pending.find((value) => !/^[A-Za-z0-9][A-Za-z0-9_.@:-]{0,127}$/.test(value));
    if (invalid) { setServiceError(`« ${invalid} » n’est pas un nom technique valide.`); return; }
    if (new Set([...form.allowed_services, ...pending]).size > 50) { setServiceError("Maximum 50 services autorisés par serveur."); return; }
    setLoading(true);
    try {
      if (editingId) { const updated = await updateServer(accessToken, editingId, payload()); setItems((current) => current.map((item) => item.id === editingId ? updated : item)); notify("Serveur modifié et opération auditée"); }
      else { const created = await createServer(accessToken, payload()); setItems((current) => [...current, created]); notify("Serveur ajouté et opération auditée"); }
      setOpen(false); setEditingId(null); setForm(emptyForm);
    } catch (error) { notify(error instanceof Error ? error.message : "Modification refusée"); }
    finally { setLoading(false); }
  }

  async function remove(server: InventoryServer) {
    if (!accessToken || !window.confirm(`Supprimer définitivement ${server.name} de l’inventaire ?`)) return;
    setLoading(true);
    try { await deleteServer(accessToken, server.id); setItems((current) => current.filter((item) => item.id !== server.id)); notify("Serveur supprimé et opération auditée"); }
    catch (error) { notify(error instanceof Error ? error.message : "Suppression refusée"); }
    finally { setLoading(false); }
  }

  return <div className={`inventory-view ${canManage ? "" : "inventory-readonly"} ${canDiagnose ? "" : "diagnostics-hidden"}`}>
    <div className="inventory-hero"><div><div className="eyebrow"><span>Inventaire sécurisé</span><i /></div><h1>Serveurs</h1><p>Gérez les cibles autorisées sans jamais stocker leurs secrets dans l’application.</p></div><button className="primary" onClick={openCreate}>＋ Ajouter un serveur</button></div>
    <div className="inventory-toolbar"><div className="inventory-tabs">{[["all","Tous"],["production","Production"],["staging","Préproduction"],["development","Développement"]].map(([value,label]) => <button key={value} className={filter === value ? "active" : ""} onClick={() => setFilter(value)}>{label}</button>)}</div><span>{visible.length} cible{visible.length > 1 ? "s" : ""}</span></div>
    {loading && !items.length ? <div className="inventory-empty">Chargement de l’inventaire…</div> : !accessToken ? <div className="inventory-empty"><strong>Connexion requise</strong><span>Connectez-vous avec Microsoft pour consulter et modifier l’inventaire.</span></div> : !visible.length ? <div className="inventory-empty"><strong>Aucun serveur</strong><span>Ajoutez une cible explicitement autorisée pour commencer.</span></div> : <div className="inventory-table-wrap"><table className="inventory-table"><thead><tr><th>Serveur</th><th>Système</th><th>Connexion</th><th>Environnement</th><th>État</th><th>Actions</th></tr></thead><tbody>{visible.map((server) => <tr key={server.id}><td><button className="server-identity server-link" onClick={() => setSelected(server)}><span>{server.os_family === "Windows" ? "⊞" : "⌁"}</span><div><strong>{server.name}</strong><small>{server.hostname} · {server.ip}</small></div></button></td><td><strong>{server.os}</strong><small>{server.role}</small></td><td><code>{server.transport.toUpperCase()} : {server.port}</code><small>Secret Vault référencé</small></td><td><span className={`env-pill ${server.environment}`}>{server.environment}</span></td><td><span className={`status ${server.status}`}><i />{server.status === "unknown" ? "Non vérifié" : server.status}</span></td><td><div className="inventory-row-actions"><button onClick={() => openEdit(server)}>Modifier</button><button className="danger" onClick={() => remove(server)}>Supprimer</button></div></td></tr>)}</tbody></table></div>}
    {selected && <div className="modal-backdrop"><section className="action-modal server-detail" role="dialog" aria-modal="true"><div className="modal-head"><div className="modal-symbol">◇</div><div><span>Fiche serveur</span><h2>{selected.name}</h2></div><button onClick={() => setSelected(null)} aria-label="Fermer">×</button></div>
      <div className="detail-status"><span className={`status ${selected.status}`}><i />{selected.status === "healthy" ? "Opérationnel" : selected.status === "critical" ? "Critique" : selected.status}</span><span>Dernier contact : {selected.last_seen_at ? new Date(selected.last_seen_at).toLocaleString("fr-FR") : "jamais"}</span></div>
      <div className="detail-metrics">{[["CPU",selected.cpu],["Mémoire",selected.ram],["Disque",selected.disk]].map(([label,value]) => <div key={String(label)}><span>{label}</span><strong>{value}%</strong><i><b style={{width:`${value}%`}} /></i></div>)}</div>
      <div className="detail-grid"><div><span>Système</span><strong>{selected.os}</strong><small>{selected.role}</small></div><div><span>Connexion</span><strong>{selected.transport.toUpperCase()} · {selected.port}</strong><small>{selected.hostname}</small></div><div><span>Environnement</span><strong>{selected.environment}</strong><small>{selected.ip}</small></div><div><span>Secret</span><strong>Référence Vault</strong><small>{selected.credential_ref}</small></div></div>
      <div className={`connection-readiness ${latestConnectionTest?.state ?? "untested"}`}><span>{latestConnectionTest?.state === "succeeded" ? "✓" : latestConnectionTest?.state === "failed" ? "!" : "◇"}</span><div><strong>{latestConnectionTest?.state === "succeeded" ? "Connexion prête" : latestConnectionTest?.state === "failed" ? "Connexion à corriger" : "Connexion non testée"}</strong><small>{latestConnectionTest ? `Dernier test : ${new Date(latestConnectionTest.created_at).toLocaleString("fr-FR")}` : "Vérifiez Vault, le transport et l’élévation avant toute maintenance."}</small></div></div>
      <div className="detail-services"><div><span>Services redémarrables</span><strong>{selected.allowed_services.length} autorisé{selected.allowed_services.length > 1 ? "s" : ""}</strong></div>{selected.allowed_services.length ? <div className="service-chips readonly">{selected.allowed_services.map((service) => <span key={service}>{service}</span>)}</div> : <p>Aucun service ne peut être redémarré sur ce serveur.</p>}</div>
      <div className="detail-history"><h3>Derniers diagnostics</h3>{actionJobs.filter((job) => job.targets.some((target) => target.server === selected.name)).slice(0,3).map((job) => <div key={job.id}><span className={`job-state ${job.state}`}>{job.state}</span><strong>{new Date(job.created_at).toLocaleString("fr-FR")}</strong><small>{job.targets[0]?.output.includes("stopped") ? "Service arrêté" : job.targets[0]?.output.includes("running") ? "Service actif" : "Diagnostic système"}</small></div>)}{!actionJobs.some((job) => job.targets.some((target) => target.server === selected.name)) && <p>Aucun diagnostic enregistré.</p>}</div>
      <div className="modal-actions server-detail-actions"><button className="secondary" onClick={() => { setSelected(null); openEdit(selected); }}>Modifier</button>{canOperate && <button className="secondary" onClick={() => { setSelected(null); onConnectionTest(selected); }}>Tester la connexion</button>}<button className="primary" onClick={() => { setSelected(null); onDiagnose(selected); }}>Collecter un diagnostic</button></div>
    </section></div>}
    {open && <div className="modal-backdrop"><section className="action-modal inventory-modal" role="dialog" aria-modal="true" aria-labelledby="server-modal-title"><div className="modal-head"><div className="modal-symbol">◇</div><div><span>{editingId ? "Modification contrôlée" : "Nouvelle cible"}</span><h2 id="server-modal-title">{editingId ? "Modifier le serveur" : "Ajouter un serveur"}</h2></div><button onClick={() => setOpen(false)} aria-label="Fermer">×</button></div><div className="modal-security"><span>✓</span><div><strong>Aucun secret en base</strong><p>Seule une référence vers Vault sera enregistrée.</p></div></div>
      <div className="os-choice"><button className={form.os_family === "Linux" ? "active" : ""} onClick={() => changeFamily("Linux")}>⌁ Linux</button><button className={form.os_family === "Windows" ? "active" : ""} onClick={() => changeFamily("Windows")}>⊞ Windows</button></div>
      <div className="field-grid"><label className="field"><span>Nom court</span><input value={form.name} onChange={(e) => setForm({...form,name:e.target.value})} /></label><label className="field"><span>Rôle</span><input value={form.role} onChange={(e) => setForm({...form,role:e.target.value})} /></label></div>
      <label className="field"><span>Nom DNS complet</span><input value={form.hostname} onChange={(e) => setForm({...form,hostname:e.target.value})} /></label>
      <div className="field-grid"><label className="field"><span>Adresse IP</span><input value={form.ip_address} onChange={(e) => setForm({...form,ip_address:e.target.value})} /></label><label className="field"><span>Port {form.transport.toUpperCase()}</span><input type="number" value={form.connection_port} onChange={(e) => setForm({...form,connection_port:Number(e.target.value)})} /></label></div>
      <div className="field-grid"><label className="field"><span>Système</span><input value={form.operating_system} onChange={(e) => setForm({...form,operating_system:e.target.value})} /></label><label className="field"><span>Environnement</span><select value={form.environment} onChange={(e) => setForm({...form,environment:e.target.value})}><option value="production">Production</option><option value="staging">Préproduction</option><option value="development">Développement</option></select></label></div>
      <div className="service-editor"><div className="service-editor-heading"><div><span>Services redémarrables</span><small>Liste blanche propre à ce serveur</small></div><strong>{form.allowed_services.length}/50</strong></div><div className="service-entry"><input value={serviceDraft} placeholder={form.os_family === "Windows" ? "Ex. W3SVC" : "Ex. nginx"} onChange={(event) => { setServiceDraft(event.target.value); setServiceError(""); }} onKeyDown={(event) => { if (event.key === "Enter" || event.key === ",") { event.preventDefault(); addServices(); } }} /><button type="button" onClick={() => addServices()} disabled={!serviceDraft.trim()}>＋ Ajouter</button></div>{serviceError && <p className="service-error">{serviceError}</p>}<div className="service-chips">{form.allowed_services.map((service) => <span key={service}><code>{service}</code><button type="button" onClick={() => removeService(service)} aria-label={`Retirer ${service}`}>×</button></span>)}{!form.allowed_services.length && <p>Aucun service autorisé. Les actions de redémarrage seront refusées.</p>}</div><small className="service-help">Utilisez le nom technique exact {form.os_family === "Windows" ? "de Get-Service" : "de systemd"}. Entrée ou virgule pour ajouter.</small></div>
      <label className="field"><span>Référence Vault</span><input value={form.credential_ref} onChange={(e) => setForm({...form,credential_ref:e.target.value})} /></label>
      <div className="modal-actions"><button className="secondary" onClick={() => setOpen(false)}>Annuler</button><button className="primary" disabled={loading || !form.name || !form.hostname || !form.ip_address} onClick={submit}>{loading ? "Validation…" : editingId ? "Enregistrer" : "Ajouter à l’inventaire"}</button></div>
    </section></div>}
  </div>;
}
