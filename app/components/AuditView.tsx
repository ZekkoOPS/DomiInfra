"use client";

import { useEffect, useMemo, useState } from "react";
import { fetchAuditEvents, type AuditEvent } from "../lib/api";

const eventLabels: Record<string, string> = {
  "auth.login": "Connexion réussie",
  "server.created": "Serveur ajouté", "server.updated": "Serveur modifié", "server.deleted": "Serveur supprimé",
  "action.requested": "Action demandée", "action.approved": "Action approuvée", "action.rejected": "Action refusée", "logs.session_started": "Consultation de journaux",
  "alert.acknowledged": "Alerte acquittée", "agent.enrolled": "Agent enrôlé", "agent.revoked": "Agent révoqué",
  "agent.enrollment_created": "Jeton d’enrôlement créé", "rbac.policy_updated": "Droits modifiés",
};

export function AuditView({ accessToken, notify }: { accessToken?: string; notify: (message: string) => void }) {
  const [events, setEvents] = useState<AuditEvent[]>([]);
  const [loading, setLoading] = useState(true);
  const [query, setQuery] = useState("");
  const [outcome, setOutcome] = useState("");
  const [page, setPage] = useState(1);
  const [total, setTotal] = useState(0);
  const [selected, setSelected] = useState<AuditEvent | null>(null);
  const load = () => {
    if (!accessToken) return setLoading(false);
    setLoading(true);
    fetchAuditEvents(accessToken, { outcome, page }).then((response) => { setEvents(response.items); setTotal(response.total); })
      .catch((error: unknown) => notify(error instanceof Error ? error.message : "Audit indisponible"))
      .finally(() => setLoading(false));
  };
  useEffect(load, [accessToken, outcome, page]);
  useEffect(() => setPage(1), [outcome]);
  const visible = useMemo(() => events.filter((event) => `${event.type} ${event.actor} ${event.resource_type} ${event.resource_id}`.toLowerCase().includes(query.toLowerCase())), [events, query]);
  const totalPages = Math.max(1, Math.ceil(total / 10));
  return <div className="inventory-view audit-view">
    <div className="inventory-hero"><div><div className="eyebrow"><span>Traçabilité immuable</span><i /></div><h1>Journal d’audit</h1><p>Chaque opération sensible conserve son auteur, sa cible, son résultat et son origine.</p></div><button className="secondary" onClick={load}>↻ Actualiser</button></div>
    <div className="audit-summary"><article><span>Événements au total</span><strong>{total}</strong></article><article><span>Acteurs sur cette page</span><strong>{new Set(visible.map((event) => event.actor)).size}</strong></article><article><span>Opérations refusées sur cette page</span><strong className="critical-text">{visible.filter((event) => event.outcome !== "accepted" && event.outcome !== "succeeded").length}</strong></article></div>
    <div className="audit-toolbar"><label><span>⌕</span><input value={query} onChange={(event) => setQuery(event.target.value)} placeholder="Rechercher un acteur, une cible ou un événement…" /></label><select value={outcome} onChange={(event) => setOutcome(event.target.value)}><option value="">Tous les résultats</option><option value="accepted">Acceptés</option><option value="succeeded">Réussis</option><option value="failed">Échoués</option><option value="rejected">Refusés</option></select></div>
    {loading ? <div className="inventory-empty">Chargement de la piste d’audit…</div> : !visible.length ? <div className="inventory-empty"><strong>Aucun événement</strong><span>Aucune trace ne correspond aux filtres sélectionnés.</span></div> : <><div className="audit-timeline">{visible.map((event) => <button key={event.id} className="audit-row" onClick={() => setSelected(event)}><span className={`audit-dot ${event.outcome}`} /><div><strong>{eventLabels[event.type] ?? event.type}</strong><small>{event.resource_type} · {event.resource_id}</small></div><div><strong>{event.actor}</strong><small>{event.source_ip || "Origine interne"}</small></div><span className={`job-state ${event.outcome === "failed" || event.outcome === "rejected" ? "failed" : "succeeded"}`}>{event.outcome}</span><time>{new Date(event.created_at).toLocaleString("fr-FR")}</time><b>›</b></button>)}</div><nav className="audit-pagination" aria-label="Pagination du journal"><button className="secondary" disabled={page === 1 || loading} onClick={() => setPage((current) => current - 1)}>← Précédent</button><span>Page <strong>{page}</strong> sur {totalPages}<small>{Math.min((page - 1) * 10 + 1, total)}–{Math.min(page * 10, total)} sur {total}</small></span><button className="secondary" disabled={page >= totalPages || loading} onClick={() => setPage((current) => current + 1)}>Suivant →</button></nav></>}
    {selected && <div className="modal-backdrop"><section className="action-modal audit-detail"><div className="modal-head"><div className="modal-symbol">◷</div><div><span>Événement audité</span><h2>{eventLabels[selected.type] ?? selected.type}</h2></div><button onClick={() => setSelected(null)}>×</button></div><div className="audit-detail-grid"><div><span>Auteur</span><strong>{selected.actor}</strong><small>{selected.actor_subject}</small></div><div><span>Origine</span><strong>{selected.source_ip || "Interne"}</strong><small>{new Date(selected.created_at).toLocaleString("fr-FR")}</small></div><div><span>Ressource</span><strong>{selected.resource_type}</strong><small>{selected.resource_id}</small></div><div><span>Résultat</span><strong>{selected.outcome}</strong><small>Identifiant {selected.id}</small></div></div><div className="audit-json"><span>Détails sécurisés</span><pre>{JSON.stringify(selected.details, null, 2)}</pre></div><div className="modal-actions"><button className="primary" onClick={() => setSelected(null)}>Fermer</button></div></section></div>}
  </div>;
}
