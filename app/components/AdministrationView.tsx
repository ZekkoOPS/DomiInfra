"use client";

import { Fragment, useEffect, useMemo, useState } from "react";
import { fetchRolePolicies, updateRolePolicy, type RolePoliciesResponse } from "../lib/api";

const labels: Record<string, string> = { admin: "Admin", operator: "Opérateur", developer: "Développeur" };

export function AdministrationView({ accessToken, notify }: { accessToken?: string; notify: (message: string) => void }) {
  const [data, setData] = useState<RolePoliciesResponse | null>(null);
  const [drafts, setDrafts] = useState<Record<string, string[]>>({});
  const [saving, setSaving] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const load = () => {
    if (!accessToken) return;
    setError(null);
    fetchRolePolicies(accessToken).then((response) => { setData(response); setDrafts(Object.fromEntries(response.roles.map((role) => [role.id, role.permissions]))); })
      .catch((reason: unknown) => setError(reason instanceof Error ? reason.message : "Administration indisponible"));
  };
  useEffect(load, [accessToken]);
  const categories = useMemo(() => data ? [...new Set(data.permissions.map((item) => item.category))] : [], [data]);
  function toggle(role: string, permission: string) {
    if (permission === "administration.manage") return;
    setDrafts((current) => { const next = new Set(current[role] ?? []); if (next.has(permission)) next.delete(permission); else next.add(permission); return { ...current, [role]: [...next] }; });
  }
  async function save(role: string) {
    if (!accessToken) return;
    setSaving(role);
    try {
      const updated = await updateRolePolicy(accessToken, role, drafts[role] ?? []);
      setData((current) => current ? { ...current, roles: current.roles.map((item) => item.id === role ? updated : item) } : current);
      setDrafts((current) => ({ ...current, [role]: updated.permissions }));
      notify(`Droits du rôle ${labels[role]} enregistrés et audités`);
    } catch (reason) { notify(reason instanceof Error ? reason.message : "Enregistrement refusé"); }
    finally { setSaving(null); }
  }
  return <div className="inventory-view administration-view">
    <div className="inventory-hero"><div><div className="eyebrow"><span>Gouvernance des accès</span><i /></div><h1>Rôles et permissions</h1><p>Les utilisateurs sont affectés aux rôles dans Microsoft Entra. DomiInfra contrôle ici les capacités de chaque rôle.</p></div><a className="secondary entra-link" href="https://entra.microsoft.com/#view/Microsoft_AAD_IAM/StartboardApplicationsMenuBlade/~/AppAppsPreview" target="_blank" rel="noreferrer">Ouvrir Entra ↗</a></div>
    <div className="admin-security"><span>✓</span><div><strong>Séparation des responsabilités</strong><p>La gestion des droits reste verrouillée sur Admin. Chaque sauvegarde alimente le journal d’audit.</p></div></div>
    {error ? <div className="admin-denied"><strong>Accès non disponible</strong><span>{error}</span></div> : !data ? <div className="inventory-empty">Chargement de la politique d’accès…</div> : <div className="rbac-wrap"><table className="rbac-table"><thead><tr><th>Capacité</th>{data.roles.map((role) => <th key={role.id}><strong>{labels[role.id]}</strong><small>{drafts[role.id]?.length ?? 0} droits</small></th>)}</tr></thead><tbody>{categories.map((category) => <Fragment key={category}><tr className="rbac-category"><td colSpan={data.roles.length + 1}>{category}</td></tr>{data.permissions.filter((permission) => permission.category === category).map((permission) => <tr key={permission.id}><td><strong>{permission.label}</strong><small>{permission.id}</small></td>{data.roles.map((role) => { const checked = (drafts[role.id] ?? []).includes(permission.id); const locked = permission.id === "administration.manage"; return <td key={role.id}><button className={`permission-toggle ${checked ? "enabled" : ""} ${locked ? "locked" : ""}`} disabled={locked} onClick={() => toggle(role.id, permission.id)} aria-label={`${permission.label} pour ${labels[role.id]}`} aria-pressed={checked}>{checked ? "✓" : ""}</button></td>; })}</tr>)}</Fragment>)}</tbody><tfoot><tr><td>Enregistrer</td>{data.roles.map((role) => { const dirty = JSON.stringify([...(drafts[role.id] ?? [])].sort()) !== JSON.stringify([...role.permissions].sort()); return <td key={role.id}><button className="secondary rbac-save" disabled={!dirty || saving === role.id} onClick={() => save(role.id)}>{saving === role.id ? "…" : dirty ? "Sauver" : "À jour"}</button></td>; })}</tr></tfoot></table></div>}
  </div>;
}
