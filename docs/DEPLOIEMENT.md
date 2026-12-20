# Mettre la caisse en ligne

Ce guide couvre l'hébergement sur **Vercel** (application) + **Neon** (base PostgreSQL),
la sauvegarde de la base, et le passage depuis Render.

Rien ici ne crée de compte ni ne paie quoi que ce soit : chaque étape « Compte » est à faire par vous.

## 1. Pourquoi changer d'hébergement

| Offre | Ce qu'elle coûte | Ce qu'il faut savoir |
|---|---|---|
| Render, base Postgres gratuite | 0 F | La base **expire 30 jours** après sa création, puis 14 jours de grâce, puis elle est **supprimée avec ses données**. Pas de sauvegarde automatique. (render.com/docs/free) |
| Neon, offre gratuite | 0 F | 1 Go par projet, 100 heures de calcul par mois, la base s'endort après 5 min sans activité. Dépasser les limites met la base en pause, **sans effacer les données**. (neon.com/pricing) |
| Vercel, offre Hobby | 0 F | 1 million d'appels et 4 h de calcul par mois. L'offre Hobby est prévue pour un usage **personnel et non commercial** : à vérifier avant de facturer la caisse à un maquis (vercel.com/docs/plans/hobby). |

Une base Render créée fin août 2026 a très probablement déjà été supprimée, sauf si elle a été passée en offre payante.

## 2. Créer la base sur Neon (Compte : vous)

1. Créez un compte sur neon.com et un projet, région **Europe (Frankfurt)**, proche de Vercel `fra1`.
2. Dans *Connection details*, copiez deux adresses :
   - l'adresse **« Pooled »** (le nom d'hôte contient `-pooler`) : elle servira à l'application ;
   - l'adresse **directe** (sans `-pooler`) : elle servira aux migrations et sauvegardes.

## 3. Mettre l'application sur Vercel (Compte : vous)

1. Créez un compte sur vercel.com avec votre compte GitHub.
2. *Add New → Project*, importez le dépôt `caisse_maquis`. Vercel détecte Flask grâce à `app.py`.
3. Dans *Environment Variables*, ajoutez :

| Variable | Valeur |
|---|---|
| `DATABASE_URL` | l'adresse **Pooled** de Neon |
| `SECRET_KEY` | une longue valeur aléatoire (voir ci-dessous) |
| `CODE_INSTALLATION` | un code à vous, demandé une seule fois sur `/setup` |
| `MAQUIS_NOM`, `MAQUIS_ADRESSE`, `MAQUIS_TELEPHONE`, `MAQUIS_MESSAGE` | infos imprimées sur les tickets (facultatif) |

Pour fabriquer une clé : `python -c "import secrets; print(secrets.token_hex(32))"`.

4. Cliquez sur *Deploy*. Pendant la construction, `scripts/vercel_build.py` copie les images et styles
   dans `public/` puis crée les tables (`flask db upgrade`) dans la base Neon.
5. Ouvrez `https://<votre-projet>.vercel.app/setup`, tapez le code `CODE_INSTALLATION` et créez l'administrateur.

Si la construction n'arrive pas à joindre la base, mettez `SAUTER_MIGRATIONS=1` et lancez les migrations
depuis votre ordinateur : `DATABASE_URL="<adresse directe>" flask --app app db upgrade`.

## 4. Récupérer les données de Render (seulement si l'ancienne base existe encore)

Il faut les outils PostgreSQL (`pg_dump`, `pg_restore`) sur votre ordinateur.

```bash
SOURCE_URL="<External Database URL de Render>" \
CIBLE_URL="<adresse directe de Neon>" \
./scripts/migrer_base.sh
```

Le script garde aussi une copie dans `sauvegardes/`. Faites-le **avant** le premier `/setup` sur Vercel,
sur une base Neon vide.

## 5. Sauvegarder la base

```bash
DATABASE_URL="<adresse directe de Neon>" ./scripts/sauvegarde_base.sh
```

Le fichier `sauvegardes/caisse_<date>.dump` se restaure avec `pg_restore --no-owner -d <adresse> <fichier>`.
Une sauvegarde par semaine, gardée hors de l'ordinateur de la caisse (clé USB, Drive), suffit pour un maquis.

## 6. Ce qui change avec Vercel (fonctionnement « serverless »)

- **Ça marche** : l'impression des tickets (faite par le navigateur), les sessions JOUR/NUIT (calculées
  à chaque requête, sans minuterie), la connexion des caissiers (cookie signé), les images et styles.
- **Premier chargement lent** : après un moment sans activité, Vercel et Neon se réveillent. La première
  page peut mettre quelques secondes.
- **Aucun fichier écrit sur le serveur** : l'application n'en écrit pas aujourd'hui ; toute future
  fonction d'export doit renvoyer le fichier au navigateur, pas l'enregistrer.
- **Pas de tâche de fond** : s'il en faut un jour (rapport du soir automatique), il faudra Vercel Cron.
- **Mode hors ligne** : le service worker n'est pas encore activé dans les pages ; sans Internet, la caisse
  ne fonctionne pas.

## 7. Et Render ?

Le fichier `render.yaml` reste dans le dépôt. Si vous gardez Render, vérifiez dans ses variables
d'environnement que `SECRET_KEY` a une vraie valeur (sans elle, l'application refuse désormais de démarrer
en ligne) et ajoutez `CODE_INSTALLATION` à la main si elle n'y est pas. Un envoi sur la branche `main`
relance le déploiement Render si le déploiement automatique est actif.

## 8. Travailler sans réseau

Sur le téléphone ou la tablette de caisse, une fois la caisse ouverte une première fois avec du réseau :

- **Ce qui marche sans réseau** : nouveaux tickets, ajouts à un ticket, encaissements (espèces, Orange Money, avoir), dépenses et clôture de la session. Une bande orange « Hors ligne » s'affiche et compte les opérations gardées sur l'appareil. Les tickets créés sans réseau portent un numéro provisoire `H-1`, `H-2`… remplacé par le vrai numéro à l'envoi.
- **Envoi** : dès que le réseau revient (vérifié toutes les 30 secondes), l'appareil envoie tout, dans l'ordre. On peut aussi appuyer sur « Envoyer maintenant ». Chaque opération a un identifiant unique : l'envoyer deux fois ne la compte qu'une fois.
- **Conflits** : une vente faite reste enregistrée même si le serveur voit un problème (stock devenu insuffisant, session déjà fermée, ticket déjà encaissé ailleurs…). Elle est alors marquée « CONFLIT » dans la table `operation_hors_ligne` avec la raison, pour vérification par l'administrateur. Un second encaissement du même ticket, ou une deuxième clôture, est refusé.
- **Ce qui demande le réseau** : prendre son poste, pointage, annulation de ticket, réapprovisionnement, impression, pages administrateur. Les totaux du tableau de bord ne bougent qu'après l'envoi.
- **Session** : la connexion dure 16 heures. Si elle a expiré au retour du réseau, se reconnecter : les opérations gardées partent ensuite.
