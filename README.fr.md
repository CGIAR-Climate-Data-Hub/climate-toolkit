<!-- source-sha256: 16a20ab7c7a92e8083707b77fa122061f25a86a0cc1a18039fe78d28f8101863 -->
# Climate Toolkit

[English](README.md) · [Español](README.es.md)

Climate Toolkit permet d’analyser le climat d’un site agricole à partir de ses coordonnées. Vous pouvez télécharger des séries quotidiennes, comparer des périodes et des stations météorologiques et évaluer les risques pour les cultures et le bétail.

[Écrivez à Pete pour vous abonner](mailto:p.steward@cgiar.org?subject=Subscribe%20to%20Climate%20Toolkit%20release%20updates) et recevoir à chaque version stable un courriel sur les changements susceptibles d’affecter votre code ou vos résultats. Pour vous désabonner, répondez «unsubscribe».

```bash
pip install climate-toolkit
```

Pour obtenir les précipitations CHIRPS v3 et les températures quotidiennes CHIRTS-ERA5 sans identifiants Google, utilisez Python 3.12 ou une version ultérieure et installez les dépendances facultatives avec `pip install "climate-toolkit[cloud]"`.

[Premiers pas](https://CGIAR-Climate-Data-Hub.github.io/climate-toolkit/fr/getting_started/) · [Documentation](https://CGIAR-Climate-Data-Hub.github.io/climate-toolkit/fr/) · [Essayer dans Colab](https://colab.research.google.com/github/CGIAR-Climate-Data-Hub/climate-toolkit/blob/main/examples/climate_toolkit_colab.ipynb)

Pour visualiser les observations et les données sur grille par mois et par saison, ajoutez `--diagnostics-html FICHIER` à la commande de comparaison des stations.

Ajoutez `--uncertainty-html ensemble.html` à `climate-toolkit periods-ensemble` pour visualiser la dispersion annuelle et saisonnière, les changements par modèle et le nombre de modèles contributeurs.


## Durée des séquences de chaleur des cultures

Activez la fonction avec `crop_heat_thresholds={"moderate": ..., "severe": ..., "extreme": ...}` et un nom de culture dans les statistiques saisonnières, les risques, les comparaisons de périodes, leurs ensembles ou le pipeline. Le bloc saisonnier `crop_heat_spells` indique les plus longues séquences atteignant les seuils explicites de Tmax quotidienne, leurs dates et leur couverture. Lorsqu’un bloc est produit, des observations de Tmax incomplètes donnent des maxima définitifs égaux à `null` ; les contrôles de couverture en amont peuvent rejeter la demande ou omettre une saison vide. Les résumés moyennent les maxima saisonniers en conservant les positions saisonnières. Les comparaisons d’ensemble avec l’année focale observée conservent les indicateurs de chaleur. Les différences sont en jours ; les variations en pourcentage sont non définies (`null`) si la référence vaut zéro. Les comptes `NTx35`/`NTx40` sont inchangés. Aucun seuil universel par culture n’est fourni.

[Durée des séquences de chaleur des cultures](docs/crop_heat_workflow.fr.md).
