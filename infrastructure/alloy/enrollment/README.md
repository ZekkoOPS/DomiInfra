# Enrôlement Alloy DomiInfra

Ces modèles sont destinés aux vrais serveurs. Ils ne contiennent aucun secret et ne doivent pas être utilisés avant que le point d'ingestion HTTPS avec authentification mTLS soit configuré.

## Principes de sécurité

- un certificat client distinct par serveur, révocable individuellement ;
- interface HTTP Alloy limitée à `127.0.0.1` ;
- télémétrie Alloy désactivée avec `--disable-reporting` ;
- compte de service dédié et non administrateur ;
- accès en lecture accordé uniquement aux journaux approuvés ;
- clé privée lisible uniquement par le compte Alloy ;
- URL Loki publiée par le reverse proxy, jamais le port Loki interne.

## Installation Linux

Le script configure le dépôt officiel Grafana, installe la version épinglée et laisse APT/DNF vérifier la signature du paquet. Depuis le kit décompressé :

```bash
sudo DOMIINFRA_URL='https://domiinfra.example.internal' \
  DOMIINFRA_ENROLLMENT_TOKEN='TOKEN' \
  DOMIINFRA_SERVER_ID='web-prod-01' \
  DOMIINFRA_ENVIRONMENT='production' \
  DOMIINFRA_ALLOY_VERSION='1.18.0' \
  ./install-linux.sh
```

Les fichiers applicatifs supplémentaires doivent être ajoutés explicitement à `local.file_match`. Ne jamais accepter un chemin fourni depuis l'interface web.

## Installation Windows

Depuis PowerShell 7 lancé comme administrateur, WinGet installe la version épinglée puis le script vérifie la signature Authenticode du binaire :

```powershell
.\install-windows.ps1 -DomiInfraUrl 'https://domiinfra.example.internal' `
  -EnrollmentToken 'TOKEN' -ServerId 'web-prod-01' `
  -Environment 'production' -AlloyVersion '1.18.0'
```

Sur un serveur sans WinGet, télécharger préalablement le MSI/EXE officiel et ajouter `-AlloyInstallerPath '.\alloy-installer.exe'`. Une signature valide émise à Grafana reste obligatoire.

Les canaux `Application` et `System` sont les seuls activés par défaut. Le canal `Security` nécessite une décision explicite et des droits supplémentaires ; il reste désactivé.
## Cycle de vie du certificat

L'enrôlement initial consomme un jeton à usage unique et génère la clé privée
directement sur la machine. Les installateurs configurent ensuite un contrôle
quotidien. La rotation ne démarre que lorsque le certificat expire dans moins
de 30 jours et s'authentifie en mTLS avec le certificat courant.

- Linux : `domiinfra-alloy-renew.timer` avec un délai aléatoire maximal de 2 h.
- Windows : tâche SYSTEM `DomiInfra-Alloy-Certificate-Renewal` à 03:00.
- L'ancien certificat reste accepté par DomiInfra pendant 24 h afin qu'une
  réponse réseau perdue ne bloque pas l'agent.
- Une révocation administrative supprime immédiatement le certificat courant
  et celui conservé pendant la période de grâce.
