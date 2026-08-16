"use client";

import { useEffect, useState } from "react";
import { decideApproval, fetchPendingApprovals, type PendingApproval } from "../lib/api";

const labels: Record<string, string> = { purge_temp_files: "Purger les fichiers temporaires", restart_service: "Redémarrer un service", disk_usage_check: "Diagnostic système" };

export function ApprovalCenter({ accessToken, notify, onCount }: { accessToken?: string; notify: (message: string) => void; onCount: (count: number) => void }) {
  const [items, setItems] = useState<PendingApproval[]>([]);
  const [selected, setSelected] = useState<PendingApproval | null>(null);
  const [decision, setDecision] = useState<"approve" | "reject">("approve");
  const [comment, setComment] = useState("");
  const [loading, setLoading] = useState(true);
  const load = () => {
    if (!accessToken) return setLoading(false);
    setLoading(true);
    fetchPendingApprovals(accessToken).then((results) => { setItems(results); onCount(results.length); })
      .catch((error: unknown) => notify(error instanceof Error ? error.message : "Approbations indisponibles"))
      .finally(() => setLoading(false));
  };
  useEffect(load, [accessToken]);
  async function submit() {
    if (!accessToken || !selected || comment.trim().length < 5) return;
    setLoading(true);
    try {
      await decideApproval(accessToken, selected.id, decision, comment.trim());
      notify(decision === "approve" ? "Action approuvée et envoyée au worker" : "Action rejetée et demandeur informé dans l’historique");
      setSelected(null); setComment(""); load();
    } catch (error) { notify(error instanceof Error ? error.message : "Décision refusée"); setLoading(false); }
  }
  return <section className="approval-center"><div className="approval-heading"><div><span>Double validation · Production</span><h2>Approbations en attente</h2><p>Une seconde personne doit vérifier la cible, les paramètres et la justification.</p></div><strong>{items.length}</strong></div>
    {loading && !items.length ? <div className="inventory-empty">Chargement des demandes…</div> : !items.length ? <div className="approval-clear"><i>✓</i><div><strong>Aucune décision en attente</strong><span>Les opérations sensibles apparaîtront ici avant exécution.</span></div></div> : <div className="approval-list">{items.map((item) => <article key={item.id}><div className="approval-icon">◷</div><div className="approval-copy"><span>{item.environment} · {new Date(item.created_at).toLocaleString("fr-FR")}</span><strong>{labels[item.action_id] ?? item.action_id}</strong><p>{item.targets.join(", ")} · demandé par {item.requested_by}</p><blockquote>{item.reason}</blockquote></div><div className="approval-action">{item.can_decide ? <button className="primary" onClick={() => { setSelected(item); setDecision("approve"); }}>Examiner</button> : <span>Votre demande</span>}</div></article>)}</div>}
    {selected && <div className="modal-backdrop"><section className="action-modal approval-modal"><div className="modal-head"><div className="modal-symbol">◷</div><div><span>Décision irréversible</span><h2>{labels[selected.action_id] ?? selected.action_id}</h2></div><button onClick={() => setSelected(null)}>×</button></div><div className="approval-review"><div><span>Demandeur</span><strong>{selected.requested_by}</strong></div><div><span>Cibles</span><strong>{selected.targets.join(", ")}</strong></div><div><span>Environnement</span><strong>{selected.environment}</strong></div><div><span>Paramètres validés</span><strong>{Object.entries(selected.parameters).map(([key, value]) => `${key}: ${value}`).join(" · ") || "Aucun"}</strong></div></div><div className="approval-reason"><span>Justification</span><p>{selected.reason}</p></div><div className="decision-choice"><button className={decision === "approve" ? "active approve" : ""} onClick={() => setDecision("approve")}>✓ Approuver</button><button className={decision === "reject" ? "active reject" : ""} onClick={() => setDecision("reject")}>× Refuser</button></div><label className="field"><span>Commentaire de décision</span><textarea value={comment} onChange={(event) => setComment(event.target.value)} maxLength={500} placeholder="Contrôles effectués, référence de ticket ou motif du refus…" /><small>{comment.length}/500 · minimum 5 caractères</small></label><div className="modal-actions"><button className="secondary" onClick={() => setSelected(null)}>Annuler</button><button className={decision === "reject" ? "danger-action" : "primary"} disabled={loading || comment.trim().length < 5} onClick={submit}>{loading ? "Traitement…" : decision === "approve" ? "Confirmer l’approbation" : "Confirmer le refus"}</button></div></section></div>}
  </section>;
}
