"use client";

import { useEffect, useState } from "react";
import { fetchSystemStatus, type SystemStatus } from "../lib/api";

export function SystemStatusView({ accessToken, notify }: { accessToken?: string; notify: (message: string) => void }) {
  const [status, setStatus] = useState<SystemStatus | null>(null);
  const [loading, setLoading] = useState(true);
  const load = () => {
    if (!accessToken) return setLoading(false);
    setLoading(true);
    fetchSystemStatus(accessToken).then(setStatus)
      .catch((error: unknown) => notify(error instanceof Error ? error.message : "État technique indisponible"))
      .finally(() => setLoading(false));
  };
  useEffect(load, [accessToken]);

  return <div className="inventory-view system-status-view">
    <div className="inventory-hero"><div><div className="eyebrow"><span>Exploitation de la plateforme</span><i /></div><h1>État du système</h1><p>Disponibilité des composants internes nécessaires au fonctionnement de DomiInfra.</p></div><button className="secondary" disabled={loading} onClick={load}>{loading ? "Vérification…" : "↻ Actualiser"}</button></div>
    {!status ? <div className="inventory-empty">Vérification des composants…</div> : <>
      <section className={`system-summary ${status.status}`}><span>{status.status === "operational" ? "✓" : "!"}</span><div><strong>{status.status === "operational" ? "Tous les systèmes sont opérationnels" : "La plateforme fonctionne en mode dégradé"}</strong><small>Contrôle du {new Date(status.checked_at).toLocaleString("fr-FR")} · environnement {status.environment}</small></div><em className={status.execution_enabled ? "enabled" : "disabled"}>Exécution {status.execution_enabled ? "activée" : "désactivée"}</em></section>
      <div className="system-grid">{status.components.map((component) => <article key={component.id} className={`system-component ${component.state}`}><div><i /><strong>{component.name}</strong></div><span>{component.state === "operational" ? "Opérationnel" : "Indisponible"}</span><p>{component.detail || "Aucun détail"}</p><small>{component.latency_ms == null ? "Contrôle local" : `${component.latency_ms} ms`}</small></article>)}</div>
      <div className="system-note"><strong>Ce contrôle ne remplace pas la supervision externe.</strong><span>Zabbix devra également surveiller l’URL `/health`, les conteneurs, l’espace disque et l’état scellé de Vault.</span></div>
    </>}
  </div>;
}
