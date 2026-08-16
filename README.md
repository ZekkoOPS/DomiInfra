# DomiInfra

DomiInfra est un centre de contrôle sécurisé pour administrer des serveurs Windows et Linux à partir d'actions prévalidées. Il n'expose aucun terminal et n'accepte aucune commande libre.

## Démarrage local

1. Copier `.env.example` vers `.env` et remplacer tous les secrets.
2. Lancer `docker compose -f compose.yml -f compose.dev.yml up --build`.
3. Ouvrir `http://localhost:8080`.

Les administrateurs disposent dans **Paramètres** d'un état technique en temps réel de PostgreSQL, Redis, Vault, Loki et de la signature du catalogue. En production, les healthchecks Docker complètent cette vue pour l'API, le frontend, la gateway, Vault, PostgreSQL et Redis.

Le port est lié à `127.0.0.1` afin de ne pas exposer directement la stack. En production, le Nginx de l'hôte doit transmettre vers cette adresse.

### Laboratoire de serveurs Linux

Deux cibles SSH locales peuvent être lancées à la demande : une saine et une volontairement dégradée. Une troisième cible, `lab-linux-agent`, valide automatiquement tout le parcours agent : jeton à usage unique, CSR, certificat client signé par Vault, ingestion Alloy en mTLS et heartbeat après réception effective d'un journal. Elles n'exposent aucun port sur l'hôte.

```powershell
docker compose -f compose.yml -f compose.dev.yml -f compose.lab.yml --profile lab up -d --build
```

`lab-agent-bootstrap` et `lab-agent-enroll` sont des conteneurs ponctuels : leur statut attendu est `Exited (0)`. `lab-agent-app`, `lab-agent-ingress` et `lab-agent-alloy` restent actifs. Le jeton brut n'est jamais affiché dans les logs et est supprimé immédiatement après sa consommation.

```powershell
docker compose -f compose.yml -f compose.dev.yml -f compose.lab.yml --profile lab ps -a
docker compose -f compose.yml -f compose.dev.yml -f compose.lab.yml --profile lab logs --tail=50 lab-agent-enroll lab-agent-ingress lab-agent-alloy
```

Dans l'inventaire DomiInfra, utiliser les valeurs suivantes :

| Nom | Hôte | Port | Utilisateur | Profil |
| --- | --- | ---: | --- | --- |
| `lab-linux-healthy` | `lab-linux-healthy` | `2222` | `domiinfra` | service actif |
| `lab-linux-degraded` | `lab-linux-degraded` | `2222` | `domiinfra` | service arrêté et journaux en erreur |

La référence Vault peut être `secret/data/domiinfra/hosts/lab-linux-healthy` ou `secret/data/domiinfra/hosts/lab-linux-degraded`. Pour le moment, la clé de laboratoire est montée en lecture seule dans le worker sous `/run/domiinfra-lab/id_ed25519`. L'exécuteur étant encore désactivé, ces cibles servent d'abord à valider l'inventaire et préparer les prochains tests d'actions.

Microsoft Entra ID avec MSAL est l’unique fournisseur d’identité. La page de connexion DomiInfra ne collecte jamais de mot de passe.

L'aperçu frontend lancé hors Docker reste volontairement en mode démonstration. L'image Docker est compilée avec l'authentification active et bascule sur les données PostgreSQL après connexion.

## Principes de sécurité

- Les utilisateurs lancent uniquement des actions présentes dans `automation/catalog/actions.yml`.
- L'API ignore tout texte de commande et valide les paramètres par schéma.
- Chaque serveur possède sa propre liste blanche de services redémarrables. Le lanceur impose un choix dans cette liste et l'API revérifie la valeur avant de créer le job.
- L'action en lecture seule `connection_check` valide SSH/WinRM, les identifiants Vault et l'élévation sudo. Elle reste disponible lorsque les actions de maintenance sont globalement désactivées et son dernier résultat apparaît dans la fiche serveur.
- Les actions sensibles de production nécessitent une approbation.
- Microsoft Entra ID fournit le SSO et le MFA ; l'API garde la décision d'autorisation finale.
- MSAL utilise Authorization Code avec PKCE et les rôles d’application Entra.
- Les identifiants d'infrastructure sont lus à la demande dans Vault et ne sont jamais stockés dans PostgreSQL.

## État actuel

Le socle fournit l'interface produit, le routage Nginx, FastAPI, PostgreSQL, Redis, Microsoft Entra, Vault, un worker isolé, les migrations, l'inventaire, les demandes d'exécution, la double approbation en production, l'audit, un catalogue d'actions et un premier playbook de diagnostic en lecture seule. Vault doit être initialisé et descellé après son premier démarrage ; aucune clé de déverrouillage n'est stockée dans Compose.

L'exécuteur Ansible sécurisé est présent mais désactivé par défaut. Il épingle les empreintes du catalogue et du playbook à la création du job, relit les identifiants dans Vault, impose la vérification de la clé d'hôte SSH ou du certificat WinRM, travaille dans un répertoire temporaire privé et nettoie/tronque les sorties. Son activation reste un acte explicite après préparation des secrets hôtes.

## Préparer l'exécution Ansible

Pour Linux, le worker impose l'utilisateur SSH `ansible`. La clé privée commune et le fichier `known_hosts` vérifié sont conservés dans le secret global `secret/domiinfra/automation/ssh`. Chaque `credential_ref` d'inventaire vise toujours `secret/domiinfra/hosts/<serveur>`, mais ce secret par machine ne contient que `become_password` lorsque `sudo` l'exige. Il peut être absent pour une machine ne nécessitant aucune élévation.

### Interface Vault locale

Le fichier `compose.dev.yml` publie l'interface officielle Vault sur le port de développement `8200` : [http://localhost:8200/ui/](http://localhost:8200/ui/). La variable `DOMIINFRA_VAULT_UI_BIND` permet de restreindre l'écoute à une adresse précise. La valeur de développement `0.0.0.0` ne doit être utilisée que sur un réseau de confiance : Vault est ici en HTTP. En production, le port est limité à la boucle locale et publié en HTTPS par le Nginx de l'hôte.

Après le premier bootstrap, créer un jeton humain court plutôt que d'utiliser le root token dans le navigateur :

```powershell
docker compose exec -e VAULT_ADDR=http://127.0.0.1:8200 vault vault policy write domiinfra-secrets-admin /vault/policies/domiinfra-secrets-admin.hcl
docker compose exec -e VAULT_ADDR=http://127.0.0.1:8200 vault vault token create -policy=domiinfra-secrets-admin -ttl=1h -explicit-max-ttl=4h
```

Dans l'interface, choisir **Token**, se connecter avec ce jeton, puis créer d'abord `secret/domiinfra/automation/ssh`. Créer ensuite sous `secret/domiinfra/hosts` un secret portant le même identifiant que la fin du `credential_ref` pour chaque serveur qui possède un mot de passe sudo.

| Plateforme | Champs obligatoires | Champ facultatif |
| --- | --- | --- |
| Linux SSH global (`automation/ssh`) | `private_key`, `known_hosts` | aucun |
| Linux par serveur (`hosts/<serveur>`) | aucun | `become_password` |
| Windows WinRM | `username`, `password` | aucun |

Le jeton UI ne peut administrer que `secret/domiinfra/*`. Il ne peut ni desceller Vault, ni modifier les politiques, ni accéder aux clés de la PKI. Fermer la session Vault après utilisation et révoquer immédiatement le jeton si nécessaire.

Sur une nouvelle installation, si `secret/` n'apparaît pas dans **Secrets Engines**, l'activer avant de créer les secrets : choisir **Enable new engine**, sélectionner **KV**, choisir la version **2** et saisir exactement `secret` comme chemin. En CLI, l'équivalent avec un jeton administrateur est :

```powershell
docker compose exec -e VAULT_ADDR=http://127.0.0.1:8200 vault vault secrets enable -path=secret kv-v2
```

### Interface Vault en production

Le profil de production conserve l'UI disponible sur `127.0.0.1:8200`, puis le Nginx de l'hôte la publie en HTTPS. Copier et adapter [l'exemple de vhost](infrastructure/nginx/vault-ui.production.conf.example), configurer `DOMIINFRA_VAULT_PUBLIC_URL` avec le sous-domaine réel et limiter idéalement ce sous-domaine au VPN ou aux adresses du réseau d'administration. Le port `8200` ne doit jamais être ouvert directement dans le pare-feu public.

« UI toujours accessible » ne signifie pas « Vault toujours déverrouillé ». Avec le mécanisme Shamir actuel, Vault se rescelle après un redémarrage et exige la clé d'unseal. Un auto-unseal sûr nécessite un KMS, un HSM ou un autre Vault de confiance ; la clé d'unseal ne doit jamais être placée dans Compose, `.env` ou un script de démarrage.

Pour Windows, le transport requis est WinRM HTTPS sur le port `5986`; le secret contient `username` et `password`, et le certificat du serveur doit être reconnu par la chaîne de confiance du worker. WinRM HTTP et la désactivation de la validation TLS sont refusés.

Après modification de la politique Vault, la réappliquer avec un jeton d'administration :

```powershell
docker compose exec -e VAULT_ADDR=http://127.0.0.1:8200 vault vault policy write domiinfra-api /vault/policies/domiinfra-api.hcl
```

Enfin, définir `DOMIINFRA_EXECUTION_ENABLED=true` dans l'environnement de déploiement et recréer `api`, `migrate` et `worker`. Le worker refusera les anciens jobs dépourvus d'empreinte ainsi que tout job dont le catalogue a changé après sa demande.

## Ajouter et valider une action

1. Déposer le playbook dans `automation/playbooks/`.
2. Déclarer l'action et ses paramètres bornés dans `automation/catalog/actions.yml`.
3. Valider le tout avant tout redémarrage :

```powershell
docker compose run --rm catalog-validator
```

Le validateur fonctionne hors réseau et échoue si le schéma est invalide, si un identifiant est dupliqué, si un rôle ou un type de paramètre est inconnu, si un chemin sort de `automation/`, si un playbook manque, ou si celui-ci utilise un module de commande libre (`shell`, `command`, `raw`, `script` et équivalents Windows). Il affiche aussi l'empreinte SHA-256 du catalogue et de chaque playbook pour faciliter la revue avant signature.

Après validation et revue, signer exactement cette version :

```powershell
# Une seule fois par environnement de confiance
docker compose run --rm catalog-keygen

# Après chaque modification validée du catalogue ou d'un playbook
docker compose run --rm catalog-signer
```

La clé privée Ed25519 est créée dans `.secrets/catalog-signing-private.pem`, dossier ignoré par Git et jamais monté dans l'API ou le worker. La clé publique est conservée dans `automation/trust/catalog-signing-public.pem`; le manifeste signé est `automation/catalog/signature.json`. Sauvegarder la clé privée dans un emplacement chiffré hors du serveur applicatif pour la production. Sa perte empêche toute nouvelle publication, et sa compromission impose une rotation immédiate.

L'API refuse de présenter ou de lancer un catalogue non signé. Le worker revérifie indépendamment la signature juste avant chaque exécution. La signature couvre le catalogue et la liste exacte de tous les playbooks référencés, avec la version, le signataire et la date UTC.

Une fois la validation réussie, actualiser les services qui chargent le catalogue :

```powershell
docker compose up -d --build --force-recreate api worker
```
# Connexion à un serveur Zabbix existant

DomiInfra utilise Zabbix en lecture seule et conserve le jeton API dans Vault.
Définir `DOMIINFRA_ZABBIX_URL` avec l'URL complète de `api_jsonrpc.php`, puis,
après avoir déverrouillé Vault et appliqué le bootstrap, enregistrer le jeton :

```powershell
Read-Host "Jeton API Zabbix" | docker compose exec -T -e VAULT_ADDR=http://127.0.0.1:8200 vault vault kv put secret/domiinfra/integrations/zabbix token=-
```

Cette forme évite d'enregistrer le jeton dans l'historique PowerShell.

Le jeton ne doit jamais être ajouté au fichier `.env`. L'AppRole `domiinfra-api`
ne dispose que du droit de lecture sur ce secret. Le rapprochement des machines
se fait par hostname, nom visible Zabbix, puis nom court. Les statuts, problèmes
actifs et métriques standards CPU/RAM/disque sont lus depuis Zabbix ; DomiInfra
garde ses données locales comme repli si un hôte ne correspond pas.
#   D o m i I n f r a  
 