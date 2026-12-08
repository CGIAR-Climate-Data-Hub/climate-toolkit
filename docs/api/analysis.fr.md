<!-- source-sha256: 82695ff1fc23fedaecd8df0d36bf10368d1db4459d4dc323c97eef23780f746d -->
# Analyse {#analysis}

## Statistiques climatiques {#climate-statistics}

Fonction publique : `climate_toolkit.analyze_climate_statistics`.

Pour un site, une source et une période en années, calculez les statistiques saisonnières, le bilan hydrique et les moyennes à long terme. Utilisez `fixed_season` pour comparer les mêmes fenêtres calendaires au fil des ans. Demandez explicitement le SPI ou le SPEI si nécessaire. Les résultats par saison figurent sous `season_statistics`.

Référence détaillée générée depuis la documentation Python (en anglais).

::: climate_toolkit.climate_statistics.statistics.analyze_climate_statistics

## Aléas {#hazards}

Fonction publique : `climate_toolkit.evaluate_hazards`.

Indiquez la culture, les coordonnées et la période. L’évaluation compare les conditions de la saison aux seuils thermiques et hydriques de la culture. Avec `fixed_season`, les saisons sont sélectionnées selon leur date de début, même si elles se terminent l’année suivante.

Référence détaillée générée depuis la documentation Python (en anglais).

::: climate_toolkit.calculate_hazards.hazards.calculate_hazards

## Comparaison de périodes {#period-comparison}

Fonction publique : `climate_toolkit.compare_climate_periods`.

Choisissez une année à étudier et une période de référence au même site. Le résultat compare chaque saison à sa référence et indique les écarts absolus et en pourcentage lorsque les données le permettent.

Référence détaillée générée depuis la documentation Python (en anglais).

::: climate_toolkit.compare_periods.periods.compare


## Durée des séquences de chaleur des cultures

Activez la fonction avec `crop_heat_thresholds={"moderate": ..., "severe": ..., "extreme": ...}` et un nom de culture dans les statistiques saisonnières, les risques, les comparaisons de périodes, leurs ensembles ou le pipeline. Le bloc saisonnier `crop_heat_spells` indique les plus longues séquences atteignant les seuils explicites de Tmax quotidienne, leurs dates et leur couverture. Lorsqu’un bloc est produit, des observations de Tmax incomplètes donnent des maxima définitifs égaux à `null` ; les contrôles de couverture en amont peuvent rejeter la demande ou omettre une saison vide. Les résumés moyennent les maxima saisonniers en conservant les positions saisonnières. Les comparaisons d’ensemble avec l’année focale observée conservent les indicateurs de chaleur. Les différences sont en jours ; les variations en pourcentage sont non définies (`null`) si la référence vaut zéro. Les comptes `NTx35`/`NTx40` sont inchangés. Aucun seuil universel par culture n’est fourni.

[Durée des séquences de chaleur des cultures](../crop_heat_workflow.fr.md).
