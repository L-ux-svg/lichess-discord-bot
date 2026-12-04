# Bot Discord Lichess — Python

Bot Discord en Python utilisant l'API publique Lichess. Il propose les commandes `/profil`,
`/lier`, `/classement`, `/parties`, `/stats`, `/suivre`, `/notifications` et `/delier`.

## 1. Prérequis

- Python 3.10 ou plus récent
- Un compte Discord
- Un serveur Discord où tu peux ajouter une application/bot
- Le bot doit rester lancé sur ton PC pour envoyer les notifications

## 2. Créer le bot Discord

1. Ouvre https://discord.com/developers/applications
2. Clique sur **New Application**, donne-lui un nom.
3. Va dans **Bot**, puis crée/réinitialise le token.
4. Copie le token et garde-le secret. Ne le partage jamais et ne le publie pas sur GitHub.
5. Dans **OAuth2 > URL Generator**, coche les scopes `bot` et `applications.commands`.
6. Dans les permissions du bot, coche au minimum `Send Messages`, `Embed Links` et `View Channels`.
7. Ouvre l'URL générée pour inviter le bot sur ton serveur.

Aucun intent privilégié (membres, présence ou contenu des messages) n'est nécessaire.

## 3. Installer le projet

Décompresse l'archive, puis ouvre un terminal dans le dossier du projet.

### Windows

```powershell
py -3 -m venv .venv
.venv\Scripts\Activate.ps1
py -m pip install -r requirements.txt
copy .env.example .env
```

Si PowerShell bloque l'activation, utilise l'invite de commandes :
```bat
.venv\Scripts\activate.bat
```

### macOS / Linux

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
cp .env.example .env
```

## 4. Configurer le token

Ouvre le fichier `.env` et remplace la valeur de `DISCORD_TOKEN` par le token du bot.

Optionnel : renseigne `DEV_GUILD_ID` avec l'identifiant de ton serveur Discord
(active le mode développeur dans Discord, puis clic droit sur le serveur > Copier l'identifiant).
Cela synchronise les commandes sur ce serveur de test. Laisse vide pour une synchronisation globale.

## 5. Démarrer le bot

```bash
python bot.py
```

Garde la fenêtre du terminal ouverte. Au premier démarrage, le fichier `lichess_bot.db` est créé automatiquement.

## 6. Première utilisation sur Discord

1. Dans un salon, utilise `/notifications` et choisis le salon où envoyer les annonces (permission Gérer le serveur requise).
2. Chaque membre utilise `/lier pseudo_lichess`.
3. `/profil joueur` affiche un profil public.
4. `/classement` affiche les membres inscrits, par défaut en Blitz.
5. `/classement format:Rapide` permet de changer de format.
6. `/parties joueur nombre:5` affiche les dernières parties.
7. `/stats joueur` calcule des statistiques sur les 30 dernières parties disponibles.
8. `/suivre` réactive le suivi si nécessaire ; `/delier` supprime l'association.

## Notes et limites

- Le bot lit les données publiques Lichess : aucun mot de passe ou token Lichess n'est demandé.
- Les notifications et le suivi Elo ne fonctionnent que lorsque le programme tourne.
- Le premier cycle initialise les valeurs de référence ; les notifications commencent lors des changements détectés ensuite.
- Les contrôles sont périodiques, pas instantanés. La fréquence par défaut est de 10 minutes.
- L'API Lichess applique des limites de débit. Le bot espace les appels et attend une minute après une réponse HTTP 429. Évite de réduire `POLL_MINUTES` sous 5.
- Le classement du serveur concerne les comptes associés via `/lier`.
- Le bot ne joue pas aux échecs et n'a pas besoin d'un compte Lichess bot.
- Si les commandes globales n'apparaissent pas immédiatement, attends quelques minutes ou renseigne temporairement `DEV_GUILD_ID`.
