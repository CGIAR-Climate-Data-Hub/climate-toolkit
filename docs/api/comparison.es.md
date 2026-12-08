<!-- source-sha256: ae8c53fa1bb30b6e506943d91ade46e237b73a4318c5ecf0ae01d22e63d890a3 -->
# Comparación y validación {#comparison-validation}

## Comparar fuentes en malla {#compare-gridded-sources}

Función pública: `climate_toolkit.compare_climate_sources`.

Indique una lista de fuentes, un sitio y un período común. El resultado asocia cada fuente con su DataFrame diario. Pase este diccionario a `print_report` para comparar las series.

Referencia detallada generada a partir de la documentación de Python (en inglés).

::: climate_toolkit.compare_datasets.compare_datasets.compare_sources

## Descargar observaciones de estaciones {#download-station-data}

Función pública: `climate_toolkit.download_station_data`.

Indique las coordenadas, las fechas y una fuente de observaciones. Use `selection_mode="list"` para revisar la clasificación de estaciones candidatas. La selección automática o por identificador devuelve observaciones diarias. Los archivos públicos de la NOAA se consultan sin credenciales de Earth Engine.

Referencia detallada generada a partir de la documentación de Python (en inglés).

::: climate_toolkit.weather_station.download.download_station_data

## Validar productos en malla con estaciones {#validate-grids-against-stations}

Función pública: `climate_toolkit.compare_station_to_grids`.

Indique la fuente de observaciones y los productos históricos en `grid_sources`. La comparación empareja por fecha las observaciones y los valores de la malla. Consulte `metrics` para conocer los días coincidentes, el sesgo, el error absoluto medio (MAE), la raíz del error cuadrático medio (RMSE) y la correlación. En `grid_failures` figuran las fuentes que no pudieron descargarse. Un producto que incorpore observaciones puede haber utilizado los datos de la estación de validación.

Referencia detallada generada a partir de la documentación de Python (en inglés).

::: climate_toolkit.weather_station.compare.compare_station_to_grids


## Duración de rachas de calor de cultivos

Active la función con `crop_heat_thresholds={"moderate": ..., "severe": ..., "extreme": ...}` y un nombre de cultivo en estadísticas estacionales, riesgos, comparaciones de períodos, sus conjuntos o el pipeline. El bloque estacional `crop_heat_spells` indica las rachas más largas que alcanzan los umbrales explícitos de Tmax diaria, sus fechas y cobertura. Cuando se produce un bloque, las observaciones incompletas de Tmax dan máximos definitivos iguales a `null`; las comprobaciones previas de cobertura pueden rechazar la solicitud u omitir una temporada vacía. Los resúmenes promedian máximos estacionales y conservan las posiciones estacionales. Las comparaciones de conjuntos con el año focal observado conservan los indicadores de calor. Las diferencias se expresan en días; los cambios porcentuales no están definidos (`null`) cuando la referencia vale cero. Los conteos `NTx35`/`NTx40` no cambian. No se proporcionan umbrales universales por cultivo.

Las funciones de comparación de fuentes y estaciones descritas arriba no aceptan esta opción. Consulte la [API de análisis estacional](analysis.md) y la guía de rachas de calor para conocer las llamadas compatibles.

[Duración de rachas de calor de cultivos](../crop_heat_workflow.es.md).
