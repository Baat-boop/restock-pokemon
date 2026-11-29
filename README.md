# Restock Pokémon

Appli perso qui surveille le stock des produits Pokémon (30ᵉ Anniversaire en priorité) et envoie une alerte Discord quand un produit suivi revient en stock ou en précommande.

- **Scanner** (`scanner/scan.py`) : tourne sur GitHub Actions toutes les 5 à 15 minutes, gratuitement, même PC éteint.
- **Appli web** (`docs/`) : tableau de bord sur PC et téléphone (installable comme une appli), hébergé sur GitHub Pages.
- **Alertes** : Discord, avec le lien direct vers la fiche produit, le prix et le site.

## Sites couverts

| Site | Lu automatiquement ? | Comment |
|---|---|---|
| JouéClub | Oui | Liste Pokémon (stock web + magasin) et fiches 30 ans : alerte quand une fiche retirée revient en ligne |
| La Grande Récré | Oui | Liste Pokémon (stock web) |
| Philibert | Oui | Liste Pokémon, puis stock lu sur les fiches qui t'intéressent |
| Auchan et autres | Fiches ajoutées à la main | Colle le lien de la fiche dans Réglages |
| Smyths, Fnac, Amazon, Cultura, Micromania, King Jouet, Carrefour, Leclerc | Non | Bloquent les robots, ou stock affiché seulement dans le navigateur. Liens de recherche dans l'onglet Sites, plus PapyMonitor |

L'appli respecte les `robots.txt` (pas de pages de recherche), attend entre deux requêtes et ne contourne aucune protection. Elle **prévient seulement** et n'achète rien.

## Mise en place (une seule fois)

1. **Webhook Discord** : sur ton serveur Discord, va dans Paramètres du salon > Intégrations > Webhooks > Nouveau webhook > Copier l'URL.
2. **Secret GitHub** : dans PowerShell, à la racine du projet :
   ```powershell
   gh secret set DISCORD_WEBHOOK_URL
   ```
   Colle l'URL quand c'est demandé. Elle n'est jamais visible dans le code.
3. **Jeton pour modifier les réglages depuis l'appli** (facultatif) : GitHub > Settings > Developer settings > Fine-grained tokens > Generate.
   Dépôt : `restock-pokemon` uniquement. Permission : *Contents* en lecture et écriture (+ *Actions* en lecture et écriture pour lancer un scan tout de suite).
   Colle-le dans l'onglet Réglages de l'appli, une fois par appareil.

## Modifier ce qui est surveillé

Dans l'onglet **Réglages** de l'appli, ou directement dans `docs/data/watch.json`. Un produit est suivi si son titre contient un mot de **chaque** ligne de mots-clés (variantes séparées par `|`), et aucun mot de la liste « Exclure ».

## En local

```powershell
python -m pip install -r scanner/requirements.txt
python scanner/scan.py
python -m unittest discover tests
python -m http.server 8765 --directory docs
```

## Limites

- GitHub lance les scans au mieux toutes les 5 minutes, souvent 10 à 15 minutes en pratique. Pour une sortie très attendue, combine avec PapyMonitor.
- Si un site change sa page, son scanner peut tomber en panne. L'onglet Sites l'indique en rouge.
- Dans un dépôt public, GitHub met en pause les scans programmés après 60 jours sans activité. Il suffit de les relancer dans l'onglet Actions.
