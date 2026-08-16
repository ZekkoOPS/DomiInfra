# Sauvegarde et restauration

Les archives contiennent des secrets Vault et sont donc toujours chiffrées en AES-256. La phrase secrète doit être conservée hors du serveur DomiInfra, idéalement dans un coffre organisationnel.

## Sauvegarder

Créer une phrase robuste dans un fichier lisible uniquement par l'administrateur, puis lancer :

```sh
export DOMIINFRA_BACKUP_PASSPHRASE_FILE=/root/domiinfra-backup.pass
chmod 600 "$DOMIINFRA_BACKUP_PASSPHRASE_FILE"
./infrastructure/backup/backup.sh /srv/backups/domiinfra
```

La sauvegarde réalise un dump logique PostgreSQL, arrête brièvement Vault et Loki pour copier leurs volumes de façon cohérente, chiffre l'ensemble et supprime les archives locales âgées de plus de 14 jours. Vault peut être scellé après l'opération et doit alors être déverrouillé.

Copier ensuite l'archive chiffrée sur un second disque ou un partage interne. Une sauvegarde située uniquement sur le serveur applicatif ne protège pas d'une panne disque.

## Restaurer

La restauration remplace la base et les volumes actuels. Elle exige volontairement une confirmation explicite :

```sh
export DOMIINFRA_BACKUP_PASSPHRASE_FILE=/root/domiinfra-backup.pass
./infrastructure/backup/restore.sh --confirm RESTORE /srv/backups/domiinfra/domiinfra-YYYYMMDDTHHMMSSZ.tar.gz.enc
```

Après restauration : déverrouiller Vault, ouvrir **Paramètres > État du système**, vérifier la signature du catalogue, puis exécuter un test de connexion sur une cible non critique.

## Validation obligatoire avant production

Effectuer au moins une restauration sur un hôte de recette isolé. Contrôler les utilisateurs, l'inventaire, les audits, les secrets Vault, le catalogue signé et l'accès aux journaux.
