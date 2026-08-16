# Passage en production de l'enrôlement Alloy

La présence des fichiers de production ne suffit pas à autoriser une mise en service. Les étapes ci-dessous sont intentionnellement explicites et nécessitent une validation administrateur.

## 1. Préparer les secrets

Générer un secret aléatoire d'au moins 32 octets pour `DOMIINFRA_INGESTION_INTERNAL_SECRET`. L'injecter dans l'API avec le mécanisme de secrets du serveur et remplacer le placeholder correspondant dans la configuration Nginx. Ne pas le versionner.

## 2. Initialiser la PKI Vault

Vault doit être initialisé, déverrouillé et sauvegardé. Exécuter `bootstrap-pki.sh` une seule fois avec un jeton privilégié à durée courte. Le script crée :

- le moteur `pki_int` ;
- le rôle de certificat client `domiinfra-agent` limité à 90 jours ;
- la politique minimale `domiinfra-api` ;
- l'AppRole utilisé par l'API.

Récupérer le RoleID et créer un SecretID enveloppé. Injecter les valeurs dans `DOMIINFRA_VAULT_ROLE_ID` et `DOMIINFRA_VAULT_SECRET_ID`. Révoquer immédiatement le jeton privilégié de bootstrap.

Pour une installation durable, remplacer la CA générée dans Vault par une CA intermédiaire signée par une racine organisationnelle hors ligne.

## 3. Configurer Loki et Nginx

- utiliser `infrastructure/loki/config.prod.yml` ;
- monter `/loki` sur un volume dédié de 50 à 100 Go ;
- intégrer `production-mtls.conf.example` dans le virtual host HTTPS de l'hôte ;
- exporter la CA publique Vault dans `/etc/nginx/domiinfra-pki/alloy-ca.crt` ;
- vérifier que le port 3100 reste lié exclusivement à `127.0.0.1` ;
- vider dans le proxy public tous les en-têtes d'identité mentionnés dans l'exemple.

Chaque CN de certificat devient un tenant Loki distinct. Les agents ne disposent que de l'endpoint `push`; les requêtes restent internes à l'API.

## 4. Enrôler une machine

Depuis l'écran **Agents**, créer un jeton valable 15 minutes. Copier sur la machine le modèle et l'installateur correspondant. Installer d'abord le paquet Alloy officiel signé, puis exécuter l'installateur avec l'URL HTTPS, le nom exact d'inventaire, l'environnement et le jeton.

La clé privée est créée sur la machine et ne la quitte jamais. L'API vérifie le CSR, Vault signe le certificat, et le jeton devient immédiatement inutilisable.

## 5. Vérifications obligatoires

- certificat refusé après révocation ;
- impossible d'envoyer avec un tenant différent du CN ;
- endpoint Loki de lecture inaccessible depuis le réseau agent ;
- statut `offline` après cinq minutes sans ingestion ;
- alerte certificat avant expiration ;
- suppression effective des données après 48 heures ;
- restauration documentée des volumes PostgreSQL, Vault et Loki ;
- test de charge représentatif avant les 90 agents.

## 6. Sauvegarde et restauration

Configurer et tester les scripts documentés dans `infrastructure/backup/README.md`. Les archives sont chiffrées et doivent être recopiées sur un second support interne. Une restauration complète sur une machine de recette est obligatoire avant l'ouverture de la production.

## 7. Durcissement des conteneurs

Le profil `compose.prod.yml` impose la rotation des journaux Docker (5 fichiers de 10 Mo), des limites CPU, mémoire et processus, des délais d'arrêt propres et des systèmes de fichiers en lecture seule lorsque les images le permettent. L'API, le worker et le scheduler abandonnent toutes les capacités Linux.

La configuration initiale représente environ 7 Go de mémoire maximale cumulée, principalement pour PostgreSQL et Loki. Ce sont des plafonds de sécurité, pas une réservation. Après une semaine de métriques réelles, ajuster les limites sans jamais retirer celles de PostgreSQL, Loki ou du worker.

Valider la fusion des fichiers avant chaque livraison :

```sh
docker compose -f compose.yml -f compose.prod.yml config --quiet
docker compose -f compose.yml -f compose.prod.yml up -d --build
docker compose -f compose.yml -f compose.prod.yml ps
```

Tous les services persistants doivent être `Up`; PostgreSQL, Redis, Vault, l'API, le frontend et la gateway doivent devenir `healthy`. Un Vault scellé reste volontairement `unhealthy` jusqu'à son déverrouillage.

## 8. Tests de sécurité

Avant chaque livraison, exécuter la suite isolée sans accès réseau :

```sh
docker compose --profile test run --rm --build security-tests
```

Elle contrôle notamment les rôles par défaut, le tenant et l'application Entra, l'interdiction d'auto-approbation, la signature du catalogue et le masquage des secrets. Aucun déploiement ne doit continuer si un test échoue.
