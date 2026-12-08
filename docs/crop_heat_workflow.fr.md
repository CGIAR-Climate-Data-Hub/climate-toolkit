<!-- source-sha256: c637b858ad857211df5d7b6d0e669ef89cb0a885c4a5f2e8530e6c9475a48e69 -->
# Durée des séquences de chaleur pour les cultures

Calculez la plus longue séquence de jours consécutifs où la température maximale quotidienne (Tmax) est **supérieure ou égale** à un seuil explicite, dans chaque saison de culture. Il s’agit d’un indicateur d’exposition, pas d’une prévision de dommages ou de perte de rendement.

## Seuils et interprétation

Fournissez `crop_heat_thresholds` avec les valeurs `moderate`, `severe` et `extreme` en °C. Elles doivent être finies et strictement croissantes. Précisez `crop_name` (le module des aléas reçoit déjà la culture) et, facultativement, une chaîne `reference` dans le dictionnaire. Les alias utilisent le registre partagé des cultures. Aucun profil intégré de sévérité fondé sur la Tmax quotidienne n’est encore fourni. La prise en charge du calendrier ou du bilan hydrique ne garantit pas celle des seuils thermiques.

Ces seuils diffèrent de `custom_thresholds`, qui règle les classes des indices d’aléa. `NTx35` et `NTx40` restent les nombres totaux de jours atteignant 35°C et 40°C. Les classes de température moyenne saisonnière ne sont pas des limites de Tmax quotidienne.

Les dépassements sont cumulatifs : les jours extrêmes contribuent aussi aux séquences sévères et modérées. Une seule journée suffit. Le calcul utilise `>=`, sans règle d’alerte imposant plusieurs jours. N’appliquez pas un seuil de floraison à une évaluation des dommages sur toute la saison sans justification. Par exemple, [une étude régionale du maïs](https://www.mdpi.com/2073-4395/12/6/1435) définit des classes combinant Tmax et durée ; cet indicateur ne reproduit pas ce système de classification.

## Démonstration Colab

Le chapitre 7 du [notebook Colab principal](https://colab.research.google.com/github/CGIAR-Climate-Data-Hub/climate-toolkit/blob/main/examples/climate_toolkit_colab.ipynb) présente ce parcours en anglais : seuils modifiables, positions saisonnières distinctes, dates des séquences et couverture, moyennes et plus grands maxima, graphique des températures quotidiennes et exports CSV/JSON. Il utilise NASA POWER sans identifiants Earth Engine. Les dates et seuils de démonstration ne constituent ni un calendrier cultural validé ni un modèle de dommages.

Tant que cette fonctionnalité n’est pas publiée, importez le notebook local et le fichier wheel correspondant dans Colab. La section 1 propose l’installation **Uploaded wheel** ; redémarrez l’environnement d’exécution après le remplacement d’un paquet déjà importé. Le chapitre 7 vérifie la présence de `crop_heat_thresholds` avant la récupération des données. Les anciennes versions PyPI ne peuvent pas exécuter ce chapitre.

## Python

Les valeurs suivantes illustrent uniquement la configuration. Remplacez-les par des seuils et une référence adaptés à la culture, au stade et au lieu. L’exemple emploie la paire de données à accès cloud direct et nécessite l’option `cloud` avec Python 3.12 ou ultérieur.

```python
import climate_toolkit as ct

# Demonstration values only: choose thresholds supported for your crop/context.
thresholds = {"moderate": 30.0, "severe": 35.0, "extreme": 40.0,
              "reference": "Demonstration; replace with your threshold reference"}
result = ct.analyze_climate_statistics(
    location_coord=(-1.286, 36.817), start_year=2020, end_year=2020,
    source="paired", precip_source="chirps_v3_daily_rnl", temp_source="chirts_era5",
    fixed_season="03-01:06-30", crop_name="Maize",
    crop_heat_thresholds=thresholds,
)
if "error" in result:
    raise RuntimeError(result["error"])
heat = result["season_statistics"][0]["crop_heat_spells"]
print(heat["moderate_max_run_days"], heat["coverage"])
```


Le même dictionnaire est accepté par `evaluate_hazards`, `compare_climate_periods` et `run_pipeline`, ainsi que par les flux d’ensemble des statistiques, des aléas et des comparaisons. Les autres exigences restent applicables : le flux complet des aléas nécessite toujours la prise en charge de la culture et du bilan hydrique. Utilisez les statistiques saisonnières pour les cultures du registre sans prise en charge complète des aléas.

## Ligne de commande et HTTP

Enregistrez le JSON de démonstration ci-dessous dans `heat-thresholds.json`. Cet exemple utilise NASA POWER et son accès direct existant.

```json
{"moderate": 30.0, "severe": 35.0, "extreme": 40.0, "reference": "Demonstration only"}
```

```bash
climate-toolkit stats --location=-1.286,36.817 \
  --start-year 2020 --end-year 2020 --source nasa_power \
  --fixed-season 03-01:06-30 --crop Maize \
  --crop-heat-thresholds-file heat-thresholds.json
```


`--crop-heat-thresholds-file` est accepté par `stats`, `hazards`, `periods` et leurs commandes d’ensemble, y compris les alias autonomes. La commande des aléas reçoit la culture comme argument positionnel ; les autres utilisent `--crop`. Les requêtes JSON acceptent `crop_heat_thresholds` et `crop_name` (les aléas utilisent le champ existant `crop`). Les formulaires proposent trois champs numériques facultatifs. Laissez-les tous vides pour désactiver cette fonction.

## Contrat de sortie

Le bloc saisonnier `crop_heat_spells` contient :

| Champ | Signification |
|---|---|
| `moderate_max_run_days`, `severe_max_run_days`, `extreme_max_run_days` | Plus longue séquence, en jours ; `0` signifie une saison complète sans dépassement ; `null` signifie indisponible |
| `observed_runs` | Par seuil : plus longue séquence observée, premières dates en cas d’égalité et nombre d’ex æquo ; borne inférieure si la saison est incomplète |
| `coverage` | Jours attendus, valides et manquants, fraction valide et état `complete`, `incomplete` ou `unverified_tmax` |
| `profile` | Culture canonique, seuils réels, opérateur, variable thermique, référence et version de méthode |
| `aggregation` | Distingue saison unique, moyenne des maxima saisonniers, ensemble de modèles et comparaison |

Les bornes incluent le début et la fin de saison. Une séquence peut franchir le 31 décembre si la saison le fait, mais ne relie jamais deux saisons. L’initialisation du bilan hydrique est exclue. Les dates doivent être quotidiennes ; les doublons sont rejetés. Les jours absents, valeurs invalides et Tmax manquantes interrompent les séquences observées. Lorsqu’un bloc saisonnier est produit, des observations de Tmax incomplètes donnent des maxima définitifs égaux à `null` et excluent cette saison des moyennes de durée de chaleur. Les contrôles de couverture des sources ou des saisons en amont peuvent rejeter la demande ou omettre une saison vide. Si la validité d’origine est inconnue, le résultat reste indisponible.

L’ingestion conserve `_heat_tmax_c`, une colonne interne en Celsius sans comblement ni arrondi. Les températures comblées continuent de servir aux indicateurs existants. Les fusions de sources et les substitutions par station préservent cette information. Sans cette colonne, les calculs ne peuvent certifier les valeurs : relancez l’ingestion depuis la source ou les données transformées. Les voies d’accès aux fournisseurs et leurs clés de cache restent inchangées. Les caches de stations personnalisées exigent désormais un manifeste de demande et un schéma de colonnes compatibles ; les entrées anciennes ou incompatibles sont régénérées à partir du fichier local d’origine, dans la même arborescence de cache.

## Moyennes à long terme, comparaisons et ensembles

Dans les résumés, les mêmes clés `*_max_run_days` représentent les **moyennes des maxima de chaque saison**, comme l’indique `aggregation`. `largest_seasonal_run_days` donne séparément le plus grand maximum saisonnier retenu. Les dates et les seuils ne sont jamais moyennés. La couverture indique les nombres de contributions. Les positions saisonnières et scénarios restent séparés ; les contrôles existants signalent les alignements instables.

Chaque modèle est réduit séparément, puis les modèles reçoivent un poids égal. Les durées ne sont jamais calculées sur des températures quotidiennes moyennées entre modèles. Les comparaisons exigent les mêmes profils et positions saisonnières ; elles donnent les différences en jours. La variation en pourcentage est non définie (`null`) si la référence vaut zéro. La dispersion des changements repose sur des différences appariées au sein de chaque modèle ; les modèles en échec restent visibles dans les métadonnées existantes.

Le JSON conserve les détails. Les résumés du pipeline ajoutent les durées de la dernière saison si la fonction est activée. Le rapport HTML des comparaisons d’ensemble ajoute les graphiques disponibles, les profils et les valeurs téléchargeables par modèle. La climatologie annuelle reste annuelle ; aucun nouvel indicateur annuel n’est sous-entendu.

Un agrégat contenant une seule position saisonnière conserve son `season_number` ; les comparaisons rejettent les positions connues incompatibles. Les agrégats à plusieurs positions conservent des `windows` distinctes. Le dénominateur `coverage.requested` compte les blocs saisonniers fournis (`unit="seasons"`) ou les blocs de modèles fournis (`unit="models"`), y compris les blocs indisponibles transmis au réducteur. Il ne compte pas les fenêtres calendaires omises en amont. Les nombres de contributions sont propres à chaque indicateur de durée. La couverture des comparaisons conserve chaque côté séparément.

Les comparaisons d’ensemble avec l’année focale observée incluent les indicateurs de chaleur dans `focal_vs_baseline` et `focal_vs_future`, pour les saisons fixes et automatiques. `pct_ensemble_mean` est la moyenne des variations en pourcentage valides calculées dans chaque modèle, et non la variation entre les moyennes d’ensemble. Par exemple, des changements de 1 à 2 jours et de 9 à 9 jours donnent une variation moyenne de 50 % par modèle, tandis que la variation entre les moyennes vaut 10 %. Les modèles dont la référence vaut zéro ne contribuent pas au pourcentage, mais peuvent contribuer aux durées et aux différences. `model_spread` indique le nombre de contributions `n` pour chaque valeur. Les moyennes d’ensemble reconstituées transmettent ces nombres à la couverture des comparaisons focales.

Les résultats web indiquent les durées et différences en jours, les pourcentages avec `%` et les valeurs indisponibles explicitement ; ils affichent la couverture de chaque côté de la comparaison. Chaque valeur d’ensemble indique son propre nombre de modèles contributeurs.
