<!-- source-sha256: 82695ff1fc23fedaecd8df0d36bf10368d1db4459d4dc323c97eef23780f746d -->
# Análisis {#analysis}

## Estadísticas climáticas {#climate-statistics}

Función pública: `climate_toolkit.analyze_climate_statistics`.

Para un sitio, una fuente y un intervalo de años, calcule estadísticas estacionales, balance hídrico y medias a largo plazo. Use `fixed_season` para comparar las mismas ventanas del calendario entre años. Solicite SPI o SPEI explícitamente si los necesita. Los registros por temporada se encuentran en `season_statistics`.

Referencia detallada generada a partir de la documentación de Python (en inglés).

::: climate_toolkit.climate_statistics.statistics.analyze_climate_statistics

## Riesgos {#hazards}

Función pública: `climate_toolkit.evaluate_hazards`.

Indique el cultivo, las coordenadas y el período. La evaluación compara las condiciones estacionales con los umbrales térmicos e hídricos del cultivo. Con `fixed_season` se seleccionan las temporadas por su fecha de inicio, incluso si terminan al año siguiente.

Referencia detallada generada a partir de la documentación de Python (en inglés).

::: climate_toolkit.calculate_hazards.hazards.calculate_hazards

## Comparación de períodos {#period-comparison}

Función pública: `climate_toolkit.compare_climate_periods`.

Elija un año de estudio y un período de referencia en el mismo sitio. El resultado compara cada temporada con su referencia e indica diferencias absolutas y porcentuales cuando están disponibles.

Referencia detallada generada a partir de la documentación de Python (en inglés).

::: climate_toolkit.compare_periods.periods.compare


## Duración de rachas de calor de cultivos

Active la función con `crop_heat_thresholds={"moderate": ..., "severe": ..., "extreme": ...}` y un nombre de cultivo en estadísticas estacionales, riesgos, comparaciones de períodos, sus conjuntos o el pipeline. El bloque estacional `crop_heat_spells` indica las rachas más largas que alcanzan los umbrales explícitos de Tmax diaria, sus fechas y cobertura. Cuando se produce un bloque, las observaciones incompletas de Tmax dan máximos definitivos iguales a `null`; las comprobaciones previas de cobertura pueden rechazar la solicitud u omitir una temporada vacía. Los resúmenes promedian máximos estacionales y conservan las posiciones estacionales. Las comparaciones de conjuntos con el año focal observado conservan los indicadores de calor. Las diferencias se expresan en días; los cambios porcentuales no están definidos (`null`) cuando la referencia vale cero. Los conteos `NTx35`/`NTx40` no cambian. No se proporcionan umbrales universales por cultivo.

[Duración de rachas de calor de cultivos](../crop_heat_workflow.es.md).
