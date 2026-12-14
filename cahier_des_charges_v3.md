# Cahier des charges — Logiciel de gestion de caisse pour maquis

**Version V3 — Consolidée avec toute la logique métier validée**

---

## 1. Objectif

Digitaliser la gestion de caisse d'un maquis (bar) à Bobo-Dioulasso : sessions de travail, stock, commandes, paiements (Cash/Mobile Money), tickets, serveuses, passations entre caissiers, écarts, réapprovisionnements, avoirs (monnaie due), bilans.

Priorité : sécuriser la transmission de caisse et de stock entre caissiers, avec traçabilité complète des opérations.

---

## 2. Utilisateurs et rôles

### ADMIN
- Créé une seule fois, via `/setup`, au tout premier lancement du logiciel
- Gère les comptes (créer caissiers, créer serveuses, modifier, activer/désactiver)
- Gère les produits (créer, modifier prix, activer/désactiver)

### CAISSIER
- Utilisateur opérationnel principal, un compte avec mot de passe
- Prend une session de travail, effectue toutes les opérations courantes (stock, commandes, paiements, passation, fermeture)

### SERVEUR / SERVEUSE
- **Aucun compte, aucune connexion possible** — gérées entièrement par le caissier (présence, association aux commandes)
- Pendant la session JOUR : la caissière est automatiquement la serveuse par défaut, pas de serveuse à sélectionner
- Pendant la session NUIT : plusieurs serveuses peuvent être présentes, le caissier sélectionne laquelle a pris chaque commande

---

## 3. Authentification

- `/setup` (GET+POST) : tant qu'aucun `Personnel` avec `role='ADMIN'` n'existe, affiche le formulaire de création (nom, mot de passe, confirmation). Une fois l'admin créé, route inaccessible (redirige vers `/connexion`). Vérification faite à chaque requête (pas seulement au démarrage — trafic très faible, un seul maquis).
- `/connexion` (GET+POST) : nom + mot de passe, vérifiés via hash (`werkzeug.security`). Stocke `session['personnel_id']` et `session['role']`.
- `/deconnexion` : vide entièrement la session (`session.clear()`) — indispensable car le poste de caisse est partagé entre plusieurs personnes dans la journée.
- Mot de passe toujours haché, jamais stocké en clair. Seuls ADMIN et CAISSIER ont un hash (`mot_de_passe_hash` nullable, vide pour les serveuses).

---

## 4. Gestion des sessions de travail

### Règle générale
Maximum deux sessions de caisse par jour : JOUR et NUIT. Le type est **toujours déterminé automatiquement** par le logiciel, jamais choisi manuellement par le caissier.

### Détermination du type (logique validée, ne pas remettre en cause sans raison forte)
On se base sur la **dernière session du jour calendaire en cours** (recherchée dans `SessionCaisse` via `db.func.date(debut) == aujourd'hui`), pas sur un compteur de connexions :

```text
Aucune session aujourd'hui
    → type déterminé par l'heure actuelle : JOUR si < 17h, NUIT si >= 17h
    (pas de règle rigide "1ère session = toujours JOUR" : un maquis qui n'ouvre
     qu'en soirée un jour donné aurait sa 1ère session en NUIT)

Une session existe déjà aujourd'hui, encore statut OUVERTE
    → refus : la session précédente doit d'abord être clôturée

Une session existe déjà aujourd'hui, FERMEE, de type JOUR
    → si heure actuelle < 17h : refus (trop tôt pour la nuit)
    → sinon : NUIT

Une session existe déjà aujourd'hui, FERMEE, de type NUIT
    → refus : les deux sessions du jour sont déjà terminées
```

### Ouverture d'une nouvelle session — deux cas distincts

**Cas A — Jour 0 (aucune session n'a jamais existé, premier lancement du logiciel) :**
Le caissier compte physiquement le stock de départ de chaque produit et saisit le fond de caisse. Aucun bilan précédent à comparer. Création directe de la `SessionCaisse`.

**Cas B — Journée normale (une session précédente existe et est fermée) :**
Le caissier entrant voit le bilan déclaré par le sortant (cash, OM, stock par produit) et doit recompter physiquement. Une `Passation` est créée en même temps que la nouvelle session, avec les écarts éventuels enregistrés dans `CaissePassation` et `StockPassation`. **Un écart n'empêche jamais l'ouverture de la nouvelle session.**

Dans les deux cas, l'ouverture se fait en une seule route/un seul formulaire (`/stock/verifier`), sans statut intermédiaire de session type "EN_VERIFICATION" — la session est créée directement dans son statut final (`OUVERTE`) une fois le formulaire de comptage soumis.

---

## 5. Gestion de l'argent — CASH et Mobile Money (logique à deux cycles distincts)

C'est le point le plus subtil du système : **CASH et Mobile Money suivent deux logiques totalement différentes.**

### CASH — cycle fermé, fond fixe
- Un montant fixe, le **fond de caisse** (`FOND_DE_CAISSE`, actuellement 22 000 F, modifiable côté code pour l'instant, pourra devenir configurable en base plus tard si besoin) est remis par le patron à CHAQUE nouvelle session, quel que soit ce qui s'est passé avant.
- `SessionCaisse.montant_initial_cash` vaut donc **toujours** `FOND_DE_CAISSE`.
- Pendant la session, le cash théorique évolue : `montant_initial_cash + somme des paiements CASH de la session`.
- À la fermeture, le caissier sortant compte son cash réel (`montant_final_cash`) — ce total inclut le fond de caisse ET les recettes de vente cash, avant toute séparation.
- Physiquement, le sortant retire ensuite 22 000 F pour le suivant et remet le surplus (les vraies recettes) au patron — mais cette séparation physique n'affecte pas ce qui est vérifié : c'est le **total complet** (fond + ventes) que l'entrant vérifie contre la déclaration du sortant, pas seulement les 22 000 F. L'objectif de la vérification est de confirmer que les ventes cash déclarées correspondent bien à ce qui a été réellement encaissé (cohérence avec le flux de stock vendu).

### MOBILE MONEY — cycle ouvert, s'accumule dans la journée, vidé une fois par jour
- Le solde Mobile Money **ne repart jamais à 0 entre la session JOUR et la session NUIT du même jour** — il s'accumule.
- Il est vidé (remis au patron) **une seule fois par jour** : au moment où le caissier de JOUR du lendemain vérifie/valide le bilan du caissier de NUIT précédent.
- Règle de calcul de `montant_initial_om` pour une nouvelle session, selon le type de la session qu'on vient de clôturer/vérifier :
  ```text
  Si la session qu'on vient de vérifier était de type NUIT
      → montant_initial_om de la nouvelle session = 0 (vidage)
  Si la session qu'on vient de vérifier était de type JOUR
      → montant_initial_om de la nouvelle session = om_verifie (accumulation, continue)
  ```
- Précision (déc. 2026) : l'accumulation ne vaut que pour une NUIT ouverte **le même jour** que la session JOUR vérifiée. Une session JOUR qui suit une autre session JOUR (pas de nuit entre les deux), ou une NUIT ouverte un autre jour, repart à 0, car le patron a récupéré le Mobile Money entre-temps.
- Au Jour 0 (aucune session précédente) : `montant_initial_om = 0` par défaut (cas où il n'y a jamais eu de Mobile Money avant le premier lancement).

### Conséquence sur le modèle
`SessionCaisse` a deux colonnes séparées pour le départ et deux pour la fin :
`montant_initial_cash`, `montant_initial_om`, `montant_final_cash` (nullable), `montant_final_om` (nullable).

---

## 6. Gestion du stock

### Stock courant
`Produit.quantite_en_stock` est une quantité persistante, mise à jour par trois mouvements :
- **Vente** : décrémentée **au moment du paiement/encaissement**, pas à la simple création du ticket (voir compromis ci-dessous)
- **Réapprovisionnement** : incrémentée via la table `Reapprovisionnement` (produit, caissier, quantité, date/heure) — pas obligatoirement lié à une session
- **Passation** : le comptage physique du nouveau caissier devient la nouvelle référence (`quantite_en_stock = quantite_verifiee`), ce qui corrige automatiquement toute dérive accumulée

### Compromis assumé n°1 — décalage entre création du ticket et paiement
La décrémentation du stock a lieu au paiement, pas à la création du ticket. Entre ces deux moments (jusqu'à ~2h chez ce client), le stock affiché peut être en léger décalage avec la réalité physique. Compromis accepté : le frigo physique reste le vrai garde-fou (le caissier/la serveuse voit qu'il n'y a plus de bouteille, même si l'écran dit encore "disponible"). Une vérification de stock suffisant est faite à deux moments (création du ticket ET encaissement), mais toujours par rapport à `quantite_en_stock` brut.

### Compromis assumé n°2 — pas de calcul de stock "réservé" par les tickets en attente
Les tickets `EN_ATTENTE` (créés mais non payés) ne sont jamais soustraits dynamiquement du stock affiché — deux tickets non payés simultanément sur le même produit pourraient théoriquement dépasser le stock réel disponible. Compromis accepté car un seul caissier traite les commandes séquentiellement (pas de concurrence entre plusieurs caissiers), et le frigo physique reste le garde-fou. Si le volume ou le contexte change, ce point sera revu (calcul dynamique du stock disponible = stock brut moins la somme des quantités déjà réservées dans les tickets en attente).

### Conséquence sur l'annulation d'un ticket
Comme le stock n'est décrémenté qu'au paiement, annuler un ticket `EN_ATTENTE` n'a aucun impact sur le stock (il n'a jamais été touché pour ce ticket).

---

## 7. Commandes / Tickets

- Une commande (`Commande`) contient une ou plusieurs lignes (`LigneCommande` : produit, quantité, prix unitaire)
- Le prix unitaire est figé au moment de la vente (copie de `Produit.prix_actuel`), indépendant d'un changement de prix ultérieur — garantit l'exactitude de l'historique
- `numero_ticket` identifie la commande entière (pas les lignes), **unique par semaine ISO** (année + numéro de semaine), repart à 1 chaque lundi
- Statuts : `EN_ATTENTE` → `PAYEE` (une fois le montant couvert) ou `ANNULEE` (seulement si encore en attente)
- Chaque commande est liée à une serveuse (`personnel_id`), choisie par le caissier au moment de la création (en journée, c'est systématiquement le caissier lui-même)

---

## 8. Paiements et monnaie

- Une commande peut être payée en CASH, en MOBILE_MONEY, ou une combinaison des deux
- Statut `PAYEE` appliqué seulement quand `cash + om >= montant dû`
- Si le montant reçu dépasse le montant dû : `monnaie = reçu - dû`, affichée au caissier
- Si le caissier ne dispose pas de la monnaie à rendre, un **avoir** est créé (`Avoir` : commande liée, montant, statut `EN_ATTENTE`/`RECUPERE`, dates) — plafonné à 500 F d'écart (au-delà, le caissier doit trouver de la monnaie ou ajuster autrement, pas de création d'avoir automatique)

---

## 9. Fermeture de session

Avant de fermer, le caissier doit obligatoirement compter :
- **Cash réel** — comparé au cash théorique (`montant_initial_cash` + somme des paiements CASH de la session)
- **Mobile Money réel** — comparé au OM théorique (`montant_initial_om` + somme des paiements MOBILE_MONEY de la session)

Les écarts sont calculés et affichés, mais n'empêchent pas la fermeture. Les tickets encore `EN_ATTENTE` à la fermeture nécessitent une confirmation explicite du caissier pour ignorer/reporter.

La fermeture enregistre `montant_final_cash`, `montant_final_om`, `statut = 'FERMEE'`, `fin = maintenant`.

---

## 10. Passation entre caissiers

Lors de l'ouverture d'une nouvelle session (Cas B ci-dessus, section 4), en même temps que la création de la `SessionCaisse` :

- Une `Passation` est créée, reliant session sortante/entrante et personnel sortant/entrant
- `CaissePassation` : une ligne pour CASH (`montant_declare` = `montant_final_cash` du sortant, `montant_verifie` = ce que l'entrant compte) et une pour MOBILE_MONEY, même logique
- `StockPassation` : une ligne par produit (`quantite_declaree` = `quantite_en_stock` actuel, `quantite_verifiee` = ce que l'entrant compte)
- Le comptage vérifié devient la nouvelle référence (`Produit.quantite_en_stock` mis à jour avec `quantite_verifiee`)
- Statut de la passation : `VALIDEE` si tout correspond, `AVEC_ECART` sinon — dans les deux cas, la nouvelle session s'ouvre normalement

---

## 11. Présence des serveuses

- `Presence` (personnel_id, session_id, heure_arrivee, heure_depart nullable) — utilisée uniquement pour les serveuses
- Le caissier n'a pas d'entrée `Presence` : son heure d'arrivée est représentée par `SessionCaisse.debut`
- En session JOUR, pas de présence à enregistrer (la caissière est la serveuse par défaut)
- En session NUIT, le caissier pointe l'arrivée/le départ de chaque serveuse au fil de la soirée

---

## 12. Réapprovisionnement

- Table `Reapprovisionnement` : produit, personnel (qui a réceptionné), quantité ajoutée, date/heure
- Augmente directement `Produit.quantite_en_stock`
- Trace historique conservée, indépendante d'une session précise

---

## 13. Modèle de données — 12 tables

```text
Personnel            — comptes (ADMIN/CAISSIER) et références (SERVEUR sans compte)
SessionCaisse        — sessions de travail JOUR/NUIT, montants initiaux/finaux séparés cash/OM
Produit              — catalogue + stock courant persistant
Reapprovisionnement  — historique des réceptions de marchandise
Presence             — arrivée/départ des serveuses par session
Commande             — tickets, numérotés par semaine ISO
LigneCommande        — détail produit/quantité/prix par commande
Paiement             — CASH/MOBILE_MONEY par commande, combinables
Avoir                — monnaie due au client, plafonnée à 500F
Passation            — transmission entre caissier sortant/entrant
CaissePassation       — comparaison déclaré/vérifié, CASH et OM séparés
StockPassation       — comparaison déclaré/vérifié, par produit
```

---

## 14. Méthode de travail (à respecter pour toute nouvelle fonctionnalité)

À chaque nouvelle étape, avant d'écrire du code :
1. Discuter la logique métier précise (règles, cas limites, ce qui a déjà été décidé ailleurs et ne doit pas être contredit sans raison)
2. Définir ce que l'utilisateur voit à l'écran et ce qu'il peut y faire
3. Définir les données nécessaires (nouvelles colonnes/tables, ou existantes suffisantes ?)
4. Construire la route (écrite par l'utilisateur, corrigée avec explication du "pourquoi" à chaque bug)
5. Construire le template HTML
6. Tester le flux complet
7. Valider ensemble que le comportement correspond à la réalité du terrain
8. Passer à l'étape suivante

Aucune fonctionnalité n'est codée sans être passée par les étapes 1 à 3 en premier.

---

## 15. Évolutions V4 (décembre 2026)

### Règles métier modifiées
- **Cash théorique** = fond de caisse + paiements CASH − avoirs remis − **dépenses de la session**.
- **Tickets en attente à la clôture** : ils ne restent plus bloqués. À l'ouverture de la session suivante (Cas B), ils sont **reportés automatiquement** sur la nouvelle session (`Commande.session_id` mis à jour) et peuvent être encaissés normalement.
- **Clôture d'office** : si un caissier part sans clôturer, l'ADMIN peut fermer la session en saisissant le cash et le Mobile Money constatés. Cela débloque l'ouverture suivante.

### Nouvelles données (migration `c7e3a91f2d40`)
```text
Produit.categorie            — regroupement (Bières, Sucreries, Grillades…) pour l'écran de vente
Produit.prix_achat           — facultatif, sert au calcul de la marge
LigneCommande.prix_achat_unitaire — figé à la vente, comme prix_unitaire
Commande.libelle             — nom de table ou de client (« Table 4 », « Moussa »)
Depense                      — sortie de cash d'une session (motif, montant, auteur, date)
Perte                        — sortie de stock hors vente (produit, quantité, motif, auteur, session)
```

### Nouvelles fonctionnalités
- Ajouter des articles à un ticket encore en attente (la table recommande).
- Impression thermique 80 mm : addition, reçu payé, rapport de clôture.
- Rapports ADMIN par période : chiffre d'affaires, marge estimée, dépenses, pertes, résultat net, ventes par produit / catégorie / caissier, export CSV.
- Liste des passations avec écarts (détail cash, OM et stock par produit).
