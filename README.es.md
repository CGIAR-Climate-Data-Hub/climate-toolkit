<!-- source-sha256: 16a20ab7c7a92e8083707b77fa122061f25a86a0cc1a18039fe78d28f8101863 -->
# Climate Toolkit

[English](README.md) · [Français](README.fr.md)

Climate Toolkit permite analizar el clima de un sitio agrícola a partir de sus coordenadas. Puede descargar series diarias, comparar períodos y estaciones meteorológicas y evaluar riesgos para los cultivos y el ganado.

[Escriba a Pete para suscribirse](mailto:p.steward@cgiar.org?subject=Subscribe%20to%20Climate%20Toolkit%20release%20updates) y recibir un correo con cada versión estable sobre los cambios que puedan afectar a su código o sus resultados. Para darse de baja, responda «unsubscribe».

```bash
pip install climate-toolkit
```

Para obtener precipitaciones de CHIRPS v3 y temperaturas diarias de CHIRTS-ERA5 sin credenciales de Google, use Python 3.12 o posterior e instale las dependencias opcionales con `pip install "climate-toolkit[cloud]"`.

[Primeros pasos](https://CGIAR-Climate-Data-Hub.github.io/climate-toolkit/es/getting_started/) · [Documentación](https://CGIAR-Climate-Data-Hub.github.io/climate-toolkit/es/) · [Probar en Colab](https://colab.research.google.com/github/CGIAR-Climate-Data-Hub/climate-toolkit/blob/main/examples/climate_toolkit_colab.ipynb)

Para visualizar los valores de estación y de malla por mes y por estación del año, añada `--diagnostics-html ARCHIVO` al comando de comparación de estaciones.

Añada `--uncertainty-html ensemble.html` a `climate-toolkit periods-ensemble` para visualizar la dispersión anual y estacional, los cambios por modelo y el número de modelos contribuyentes.


## Duración de rachas de calor de cultivos

Active la función con `crop_heat_thresholds={"moderate": ..., "severe": ..., "extreme": ...}` y un nombre de cultivo en estadísticas estacionales, riesgos, comparaciones de períodos, sus conjuntos o el pipeline. El bloque estacional `crop_heat_spells` indica las rachas más largas que alcanzan los umbrales explícitos de Tmax diaria, sus fechas y cobertura. Cuando se produce un bloque, las observaciones incompletas de Tmax dan máximos definitivos iguales a `null`; las comprobaciones previas de cobertura pueden rechazar la solicitud u omitir una temporada vacía. Los resúmenes promedian máximos estacionales y conservan las posiciones estacionales. Las comparaciones de conjuntos con el año focal observado conservan los indicadores de calor. Las diferencias se expresan en días; los cambios porcentuales no están definidos (`null`) cuando la referencia vale cero. Los conteos `NTx35`/`NTx40` no cambian. No se proporcionan umbrales universales por cultivo.

[Duración de rachas de calor de cultivos](docs/crop_heat_workflow.es.md).
