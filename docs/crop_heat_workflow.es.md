<!-- source-sha256: c637b858ad857211df5d7b6d0e669ef89cb0a885c4a5f2e8530e6c9475a48e69 -->
# Duración de rachas de calor para cultivos

Calcule la racha más larga de días consecutivos cuya temperatura máxima diaria (Tmax) sea **mayor o igual** que un umbral explícito, dentro de cada temporada de cultivo. Es un indicador de exposición, no una predicción de daños o pérdidas de rendimiento.

## Umbrales e interpretación

Proporcione `crop_heat_thresholds` con valores `moderate`, `severe` y `extreme` en °C. Deben ser finitos y estrictamente crecientes. Indique `crop_name` (el módulo de riesgos ya recibe el cultivo) y, opcionalmente, una cadena `reference` en el diccionario. Los alias usan el registro compartido de cultivos. Todavía no se incluyen perfiles predeterminados de severidad para Tmax diaria. Disponer de calendario o balance hídrico no implica disponer de umbrales térmicos.

Estos umbrales son distintos de `custom_thresholds`, que controla las categorías de los índices de riesgo. `NTx35` y `NTx40` siguen siendo los conteos totales de días que alcanzan 35°C y 40°C. Las categorías de temperatura media estacional no se pueden reutilizar como límites de Tmax diaria.

Las excedencias son acumulativas: los días extremos también contribuyen a las rachas severas y moderadas. Un solo día cuenta. El cálculo usa `>=`, sin imponer una regla de alerta de varios días. No aplique un umbral de floración a daños de toda la temporada sin evidencia adecuada. Por ejemplo, [un estudio regional de maíz](https://www.mdpi.com/2073-4395/12/6/1435) combina Tmax y duración para definir categorías; este indicador no reproduce ese sistema de clasificación.

## Demostración en Colab

El capítulo 7 del [cuaderno principal de Colab](https://colab.research.google.com/github/CGIAR-Climate-Data-Hub/climate-toolkit/blob/main/examples/climate_toolkit_colab.ipynb) presenta este flujo en inglés: umbrales editables, posiciones estacionales separadas, fechas de rachas y cobertura, medias frente a máximos mayores, gráfico de temperaturas diarias y exportaciones CSV/JSON. Usa NASA POWER sin credenciales de Earth Engine. Las fechas y umbrales de demostración no constituyen un calendario de cultivo validado ni un modelo de daños.

Mientras esta función no esté publicada, suba a Colab el cuaderno local y su archivo wheel correspondiente. La sección 1 permite instalar mediante **Uploaded wheel**; reinicie el entorno de ejecución después de sustituir un paquete ya importado. El capítulo 7 comprueba la presencia de `crop_heat_thresholds` antes de obtener datos. Las versiones anteriores de PyPI no pueden ejecutar este capítulo.

## Python

Los valores siguientes solo ilustran la configuración. Sustitúyalos por valores y una referencia adecuados para el cultivo, etapa y lugar. El ejemplo usa el par de fuentes de acceso directo en la nube y requiere el extra `cloud` con Python 3.12 o posterior.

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


El mismo diccionario se acepta en `evaluate_hazards`, `compare_climate_periods` y `run_pipeline`, además de los flujos de conjuntos de estadísticas, riesgos y comparaciones. Siguen vigentes los demás requisitos: el flujo completo de riesgos requiere soporte para el cultivo y su balance hídrico. Use estadísticas estacionales para cultivos del registro sin soporte completo de riesgos.

## Línea de comandos y HTTP

Guarde el JSON de demostración siguiente en `heat-thresholds.json`. El ejemplo usa NASA POWER mediante su vía de acceso directo existente.

```json
{"moderate": 30.0, "severe": 35.0, "extreme": 40.0, "reference": "Demonstration only"}
```

```bash
climate-toolkit stats --location=-1.286,36.817 \
  --start-year 2020 --end-year 2020 --source nasa_power \
  --fixed-season 03-01:06-30 --crop Maize \
  --crop-heat-thresholds-file heat-thresholds.json
```


`--crop-heat-thresholds-file` se acepta en `stats`, `hazards`, `periods` y sus comandos de conjuntos, incluidos los alias independientes. Riesgos recibe el cultivo como argumento posicional; los demás usan `--crop`. Las solicitudes JSON aceptan `crop_heat_thresholds` y `crop_name` (riesgos usa su campo existente `crop`). Los formularios ofrecen tres campos numéricos opcionales. Déjelos todos vacíos para desactivar la función.

## Contrato de salida

El bloque estacional `crop_heat_spells` contiene:

| Campo | Significado |
|---|---|
| `moderate_max_run_days`, `severe_max_run_days`, `extreme_max_run_days` | Racha más larga, en días; `0` indica una temporada completa sin excedencias; `null` indica resultado no disponible |
| `observed_runs` | Por umbral: racha observada más larga, primeras fechas en caso de empate y número de empates; límite inferior si falta información |
| `coverage` | Días esperados, válidos y faltantes, fracción válida y estado `complete`, `incomplete` o `unverified_tmax` |
| `profile` | Cultivo canónico, umbrales reales, operador, variable térmica, referencia y versión del método |
| `aggregation` | Distingue temporada individual, media de máximos estacionales, agregado de modelos o comparación |

Los límites incluyen inicio y fin de temporada. Las rachas cruzan el 31 de diciembre si la temporada lo hace, pero no unen temporadas separadas. Se excluye la inicialización del balance hídrico. Las fechas deben ser diarias; se rechazan duplicados. Los días ausentes, valores inválidos y Tmax faltantes interrumpen las rachas observadas. Cuando se produce un bloque estacional, las observaciones incompletas de Tmax dan máximos definitivos iguales a `null` y excluyen esa temporada de las medias de duración del calor. Las comprobaciones previas de cobertura de fuentes o temporadas pueden rechazar la solicitud u omitir una temporada vacía. Si se desconoce la validez original, el resultado permanece no disponible.

La ingesta conserva `_heat_tmax_c`, una columna interna de observaciones en Celsius sin relleno ni redondeo. Las temperaturas rellenadas siguen sirviendo a los indicadores existentes. Las uniones de fuentes y sustituciones por estación conservan esta información. Sin esta columna, los cálculos no pueden certificar las observaciones: repita la ingesta desde la fuente o los datos transformados. Las rutas de acceso a proveedores y sus claves de caché no cambian. Las cachés de estaciones propias requieren ahora un manifiesto de solicitud y un esquema de columnas compatibles; las entradas antiguas o incompatibles se regeneran desde el archivo local original, en la misma estructura de caché.

## Medias de largo plazo, comparaciones y conjuntos

En los resúmenes, las mismas claves `*_max_run_days` representan **medias de los máximos de cada temporada**, según `aggregation`. `largest_seasonal_run_days` indica por separado el mayor máximo estacional aportado. Las fechas y umbrales nunca se promedian. La cobertura muestra los conteos de contribuciones. Las posiciones estacionales y escenarios permanecen separados; las comprobaciones existentes señalan alineaciones inestables.

Cada modelo se resume por separado antes de dar igual peso a los modelos. Las duraciones nunca se calculan sobre temperaturas diarias promediadas entre modelos. Las comparaciones exigen perfiles y posiciones estacionales compatibles y presentan diferencias en días. El cambio porcentual no está definido (`null`) cuando la referencia vale cero. La dispersión del conjunto usa cambios pareados dentro de cada modelo; los modelos fallidos permanecen visibles en los metadatos existentes.

El JSON conserva los detalles. Los resúmenes del pipeline añaden las duraciones de la última temporada cuando se activa la función. El informe HTML de comparación de conjuntos incluye los gráficos disponibles, perfiles y valores descargables por modelo. La climatología anual sigue siendo anual; no se añade implícitamente un indicador anual de rachas de calor.

Un agregado con una sola posición estacional conserva su `season_number`; las comparaciones rechazan posiciones conocidas incompatibles. Los agregados con varias posiciones conservan `windows` separadas. El denominador `coverage.requested` cuenta los bloques estacionales suministrados (`unit="seasons"`) o los bloques de modelos suministrados (`unit="models"`), incluidos los bloques no disponibles enviados al reductor. No cuenta las ventanas de calendario omitidas previamente. Los conteos de contribuciones corresponden a cada indicador de duración. La cobertura de las comparaciones conserva cada lado por separado.

Las comparaciones de conjuntos con el año focal observado incluyen indicadores de calor en `focal_vs_baseline` y `focal_vs_future`, tanto para temporadas fijas como automáticas. `pct_ensemble_mean` es la media de los cambios porcentuales válidos calculados dentro de cada modelo, no el cambio entre las medias del conjunto. Por ejemplo, cambios de 1 a 2 días y de 9 a 9 días dan un cambio medio por modelo del 50 %, mientras que el cambio entre las medias es del 10 %. Los modelos con referencia cero no contribuyen al porcentaje, aunque sí pueden contribuir a las duraciones y diferencias. `model_spread` registra el número de contribuciones `n` para cada valor. Las medias de conjunto reconstruidas trasladan esos conteos a la cobertura de las comparaciones focales.

Los resultados web indican duraciones y diferencias en días, porcentajes con `%` y valores no disponibles de forma explícita; muestran la cobertura de cada lado de la comparación. Cada valor de conjunto muestra su propio número de modelos contribuyentes.
