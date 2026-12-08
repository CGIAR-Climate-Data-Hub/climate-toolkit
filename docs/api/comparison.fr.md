<!-- source-sha256: ae8c53fa1bb30b6e506943d91ade46e237b73a4318c5ecf0ae01d22e63d890a3 -->
# Comparaison et validation {#comparison-validation}

## Comparer des sources maillées {#compare-gridded-sources}

Fonction publique : `climate_toolkit.compare_climate_sources`.

Indiquez une liste de sources, un site et une période commune. Le résultat associe chaque source à un DataFrame quotidien. Transmettez ce dictionnaire à `print_report` pour comparer les séries.

Référence détaillée générée depuis la documentation Python (en anglais).

::: climate_toolkit.compare_datasets.compare_datasets.compare_sources

## Télécharger des observations en station {#download-station-data}

Fonction publique : `climate_toolkit.download_station_data`.

Indiquez les coordonnées, les dates et une source d’observations. Utilisez `selection_mode="list"` pour examiner le classement des stations candidates. La sélection automatique ou par identifiant renvoie les observations quotidiennes. Les archives publiques de la NOAA sont accessibles sans identifiants Earth Engine.

Référence détaillée générée depuis la documentation Python (en anglais).

::: climate_toolkit.weather_station.download.download_station_data

## Valider des produits maillés à partir de stations {#validate-grids-against-stations}

Fonction publique : `climate_toolkit.compare_station_to_grids`.

Indiquez la source des observations et les produits historiques dans `grid_sources`. La comparaison associe observations et valeurs maillées par date. Consultez `metrics` pour les dates communes, le biais, l’erreur absolue moyenne (MAE), la racine de l’erreur quadratique moyenne (RMSE) et la corrélation. Les échecs de téléchargement figurent dans `grid_failures`. Un produit fondé sur des observations peut avoir intégré les données de la station de validation.

Référence détaillée générée depuis la documentation Python (en anglais).

::: climate_toolkit.weather_station.compare.compare_station_to_grids


## Durée des séquences de chaleur des cultures

Activez la fonction avec `crop_heat_thresholds={"moderate": ..., "severe": ..., "extreme": ...}` et un nom de culture dans les statistiques saisonnières, les risques, les comparaisons de périodes, leurs ensembles ou le pipeline. Le bloc saisonnier `crop_heat_spells` indique les plus longues séquences atteignant les seuils explicites de Tmax quotidienne, leurs dates et leur couverture. Lorsqu’un bloc est produit, des observations de Tmax incomplètes donnent des maxima définitifs égaux à `null` ; les contrôles de couverture en amont peuvent rejeter la demande ou omettre une saison vide. Les résumés moyennent les maxima saisonniers en conservant les positions saisonnières. Les comparaisons d’ensemble avec l’année focale observée conservent les indicateurs de chaleur. Les différences sont en jours ; les variations en pourcentage sont non définies (`null`) si la référence vaut zéro. Les comptes `NTx35`/`NTx40` sont inchangés. Aucun seuil universel par culture n’est fourni.

Les fonctions de comparaison de sources et de stations présentées ci-dessus n’acceptent pas cette option. Consultez l’[API d’analyse saisonnière](analysis.md) et le guide des séquences de chaleur pour les appels pris en charge.

[Durée des séquences de chaleur des cultures](../crop_heat_workflow.fr.md).
