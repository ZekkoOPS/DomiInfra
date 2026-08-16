"use client";

import { useEffect, useMemo, useState } from "react";
import { fetchCatalog, type CatalogAction, type CatalogSignature } from "../lib/api";

const roleLabels: Record<string, string> = { admin: "Admin", operator: "Opérateur", developer: "Développeur" };

export function CatalogView({ accessToken, notify, onLaunch }: { accessToken?: string; notify: (message: string) => void; onLaunch: (action: CatalogAction) => void }) {
  const [actions, setActions] = useState<CatalogAction[]>([]);
  const [version, setVersion] = useState(0);
  const [signature, setSignature] = useState<CatalogSignature | null>(null);
  const [selected, setSelected] = useState<CatalogAction | null>(null);
  const [query, setQuery] = useState("");
  const [filter, setFilter] = useState<"all" | "readonly" | "approval">("all");
  const [loading, setLoading] = useState(true);
  useEffect(() => {
    if (!accessToken) return setLoading(false);
    fetchCatalog(accessToken).then((result) => { setActions(result.actions); setVersion(result.version); setSignature(result.signature); })
      .catch((error: unknown) => notify(error instanceof Error ? error.message : "Catalogue indisponible"))
      .finally(() => setLoading(false));
  }, [accessToken]);
  const visible = useMemo(() => actions.filter((action) => `${action.name} ${action.description} ${action.id}`.toLowerCase().includes(query.toLowerCase()) && (filter === "all" || filter === "approval" && action.approval.production || filter === "readonly" && !action.approval.production)), [actions, query, filter]);
  return <div className="inventory-view catalog-view"><div className="inventory-hero"><div><div className="eyebrow"><span>Scripts approuvés et versionnés</span><i /></div><h1>Catalogue d’actions</h1><p>Aucune commande libre : seules les opérations validées ci-dessous peuvent être exécutées.</p></div><div className={`catalog-version ${signature?.valid ? "verified" : "invalid"}`}><span>{signature?.valid ? "✓ Signature Ed25519 valide" : "Signature indisponible"}</span><strong>v{version}</strong>{signature?.valid && <small>{signature.signer} · {signature.signed_at ? new Date(signature.signed_at).toLocaleString("fr-FR") : ""}</small>}</div></div>
    <div className="catalog-toolbar"><label><span>⌕</span><input value={query} onChange={(event) => setQuery(event.target.value)} placeholder="Rechercher une action…" /></label><div className="inventory-tabs"><button className={filter === "all" ? "active" : ""} onClick={() => setFilter("all")}>Toutes</button><button className={filter === "readonly" ? "active" : ""} onClick={() => setFilter("readonly")}>Sans approbation</button><button className={filter === "approval" ? "active" : ""} onClick={() => setFilter("approval")}>Approbation requise</button></div></div>
    {loading ? <div className="inventory-empty">Vérification du catalogue…</div> : <div className="catalog-grid">{visible.map((action) => <article key={action.id}><div className="catalog-card-head"><span className={action.approval.production ? "sensitive" : "readonly"}>{action.approval.production ? "Contrôlée" : "Lecture seule"}</span><i>Actif</i></div><div className="catalog-symbol">▶</div><h2>{action.name}</h2><p>{action.description}</p><div className="catalog-specs"><span><small>Moteur</small><strong>{action.runner}</strong></span><span><small>Timeout</small><strong>{action.timeout_seconds}s</strong></span><span><small>Cibles max.</small><strong>{action.max_parallel_targets}</strong></span></div><div className="catalog-roles">{action.permissions.map((role) => <span key={role}>{roleLabels[role] ?? role}</span>)}</div><button className="secondary" onClick={() => setSelected(action)}>Voir la fiche →</button></article>)}</div>}
    {selected && <div className="modal-backdrop"><section className="action-modal catalog-detail"><div className="modal-head"><div className="modal-symbol">▶</div><div><span>Action validée · Catalogue v{version}</span><h2>{selected.name}</h2></div><button onClick={() => setSelected(null)}>×</button></div><div className="modal-security"><span>✓</span><div><strong>Définition contrôlée</strong><p>Le playbook et ses paramètres sont validés côté serveur avant la mise en file.</p></div></div><p className="catalog-description">{selected.description}</p><div className="approval-review"><div><span>Exécuteur</span><strong>{selected.runner}</strong></div><div><span>Définition</span><strong>{selected.playbook}</strong></div><div><span>Timeout</span><strong>{selected.timeout_seconds} secondes</strong></div><div><span>Production</span><strong>{selected.approval.production ? "Double approbation" : "Exécution directe"}</strong></div></div><div className="catalog-parameter-list"><span>Paramètres autorisés</span>{Object.entries(selected.parameters).length ? Object.entries(selected.parameters).map(([name, parameter]) => <div key={name}><code>{name}</code><strong>{parameter.type}</strong><small>{parameter.minimum != null ? `min ${parameter.minimum}` : ""}{parameter.maximum != null ? ` · max ${parameter.maximum}` : ""}{parameter.catalog ? `Référence : ${parameter.catalog}` : ""}</small></div>) : <p>Aucun paramètre requis.</p>}</div><div className="modal-actions"><button className="secondary" onClick={() => setSelected(null)}>Fermer</button><button className="primary" onClick={() => { setSelected(null); onLaunch(selected); }}>Lancer cette action</button></div></section></div>}
  </div>;
}
