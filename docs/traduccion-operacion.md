# Traducción por lotes: cómo funciona y cómo se opera

Guía de la ventana «Traducir…» desde el motor nuevo (diciembre de 2026). Explica qué sale del equipo, qué se guarda y dónde,
cómo se recupera un trabajo cortado y cómo volver a la forma de guardar anterior.

## Condiciones y créditos

En **Ayuda → Motores de traducción y condiciones de uso** hay una ficha por motor. Puedes leerla sin conexión. Los enlaces abren las fuentes oficiales. La fecha corresponde a la revisión del resumen. Las condiciones pueden cambiar según el país, el plan o el modelo. Comprueba también que puedes compartir el original, traducirlo y distribuir el resultado.

- **Antes del envío**, revisa el destino y la cuota. Según el perfil, una IA puede recibir el capítulo completo, incluso en varios envíos para resumirlo, el resumen anterior, nombres, fichas, notas y ejemplos de otros tomos. El permiso para la sinopsis es independiente. Si la revisión automática implica otro destino, se indica en el aviso. Esta actualización vuelve a pedir los permisos de traducción. Puedes revocarlos desde **Ayuda → Qué sale del equipo**.
- **En una receta**, la simulación permite revisar el envío sin autorizarlo. La consola vuelve a comprobar el permiso guardado al empezar la traducción de cada tomo, incluso al vigilar carpetas. La opción de aprobar una revisión no concede ese permiso. La cola deja los avisos de créditos en el registro de cada tomo.
- **Google sin clave** usa una vía no oficial. Verifica si se permite automatizarla. Puede bloquearse.
- **Google Cloud** utiliza Google Translate mediante [Cloud Translation](https://cloud.google.com/translate). Una [cuota agotada](https://docs.cloud.google.com/translate/quotas) puede interrumpir el trabajo. Consulta las [reglas de atribución](https://docs.cloud.google.com/translate/attribution) y el [marcado de HTML indexable](https://docs.cloud.google.com/translate/markup) para resultados automáticos sin modificar.
- **DeepL** usa [destinos distintos según la clave](https://developers.deepl.com/docs/getting-started/auth). El [contrato de EE. UU.](https://www.deepl.com/en/pro-license_embedded?region=us) limita la conexión de herramientas de traducción asistida a la API de pago (§3.2.5) y establece condiciones de identificación para aplicaciones que muestran resultados sin modificar a usuarios finales (§8.3.3). Comprueba el [contrato de tu región](https://www.deepl.com/en/pro-license).

**Al exportar desde la ventana**, LightScriptor recuerda los motores de las traducciones aplicadas y permite cancelar para revisar los créditos. La revisión guarda huellas del texto, sin claves de acceso. Si cambias el párrafo después de aplicarlo, falta la revisión o trabajas con traducciones antiguas o externas, puede faltar el aviso. Una frase idéntica en otro lugar también puede activar el recordatorio. Comprueba el archivo final. El programa no inserta créditos, logotipos ni marcado de traducción automática en el libro.

## 1. Qué hace un trabajo

1. Cada párrafo del libro recibe un identificador propio. Dos personajes que dicen «—¿Listo?» son dos párrafos: pueden tener
   traducciones distintas.
2. Se calcula el **plan**: qué lotes salen, en qué orden y cuánto ocupan. Lo que enseña «Plan y presupuesto…» es lo mismo que
   después se ejecuta.
3. Antes de cada envío se **aparta lo máximo que podría costar** y se apunta en la base de datos. Si no cabe en el tope, no sale.
4. La respuesta se guarda en cuanto llega, se comprueba (etiquetas, notas, números, frases que faltan o sobran) y, si algo es
   dudoso, se repasa una vez.
5. Cada párrafo guardado es definitivo aunque se corte la luz. Lo que escribes a mano siempre manda: una respuesta que llega
   tarde queda en «Por decidir», nunca encima.

Nada de esto cambia el libro. «Aplicar al libro» sí: crea antes la versión «Antes de traducir», y un solo Ctrl+Z lo deshace.

### Bloqueo por políticas de contenido

Ante la primera negativa de contenido reconocida, LightScriptor detiene los nuevos envíos de ese trabajo y la cola de la serie que lo inició. También se aplica al resumen, al repaso y a la revisión. El trabajo queda «bloqueado» en el historial y no se ofrece con «Continuar». Se conservan las traducciones válidas. Consulta el aviso y las condiciones del proveedor. No vuelvas a enviar el material rechazado.

El programa no puede retirar peticiones que ya salieron, incluidos los lotes aplazados. Al recoger estos últimos conserva las respuestas válidas y avisa de las negativas. El bloqueo no se extiende a otros trabajos ni a nuevas órdenes manuales. Un fallo de red puede tener reintentos limitados. La medida depende de las señales que devuelva el proveedor y no garantiza que una cuenta quede libre de sanciones.

## 2. Perfiles: qué ve la IA

| Perfil | Qué acompaña a cada lote | Para qué |
|---|---|---|
| Completo | El capítulo entero si cabe, o su resumen | Perfil predeterminado |
| Literario | Resumen, 12 párrafos antes y 8 después, todo el glosario; la IA revisa cada lote | El más cuidado: el doble de peticiones |
| Equilibrado | Resumen, los personajes y términos que salen, los párrafos vecinos | Mucho menos texto de entrada |
| Económico | Solo los párrafos vecinos y los términos que salen | Reduce el contexto enviado |

Si el capítulo supera 60.000 caracteres, la ventana es menor de 16.000 tokens o el original ocupa más del 65 % de la ventana estimada, Completo usa un resumen. Los resúmenes largos se actualizan por bloques consecutivos de hasta 60.000 caracteres, incluidos los pasajes centrales. Cada bloque cuenta como una petición. Cuando hay un resumen anterior disponible se incluye al preparar el siguiente. Cambiar ese contexto invalida el resumen dependiente.

Los envíos aplazados, las revisiones independientes y los motores personalizados reutilizan resúmenes disponibles o un extracto local. También puede usarse el extracto si la respuesta es inválida o el tope impide pedir el resumen. Este extracto recoge nombres y pasajes del inicio y del final. Un error de autenticación o de cuota sigue deteniendo el trabajo.

El perfil solo afecta a las IA. Google y DeepL traducen frase a frase.

**Modelos que razonan antes de contestar.** Los de DeepSeek razonan si no se les dice lo contrario, y lo cobran como respuesta.
Equilibrado y Económico les piden que no lo hagan. Completo y Literario los dejan razonar: la estimación lo avisa con «y lo que
razone el modelo», porque esa parte no se puede calcular antes. Con un tope puesto se apartan 16.000 tokens más por petición
para que quepa; si el tope no da para eso, la petición no sale. Con un tope pequeño y DeepSeek, usa Equilibrado o Económico.

Con 240 párrafos de 200 letras y un proveedor simulado, la entrada fue: Completo 110.214 tokens, Literario 78.259, Equilibrado
36.559 y Económico 20.272. Son tokens contados sobre los mensajes, no una factura. Estas cifras preceden al cambio de contexto.

### Comparar perfiles a ciegas

En «Traducir → Más → Comparar perfiles a ciegas…» abre [la muestra de Antigravity](muestra-ciega-antigravity.json) sin leer antes el archivo. Se muestran cuatro versiones en orden aleatorio. Puntúa cada una de 1 a 5, marca errores graves por separado y copia el informe final antes de cerrar. La comparación es local y no modifica el libro.

La muestra contiene doce párrafos ficticios de dos capítulos, traducidos del inglés al español con Antigravity CLI y Gemini Neon Medium. Se seleccionaron los mismos seis párrafos finales de cada capítulo, con el registro del puerto como texto de fondo y una pista intermedia por capítulo. Se desactivó la reparación opcional para los cuatro perfiles y se mantuvo la revisión propia de Literario. Es una prueba piloto. Falta la puntuación humana y ampliar la muestra antes de recomendar un perfil por calidad.

Para otra muestra, prepara un JSON UTF-8 con `original` (lista de párrafos), `context` (texto opcional) y `profiles` (objeto con `completo`, `literario`, `equilibrado` y `economico`, cada uno con una lista de traducciones del mismo tamaño y en el mismo orden).

## 3. Presupuesto

«Plan y presupuesto…» admite tres topes por trabajo: peticiones, tokens y dinero. Cuentan también los reintentos, los resúmenes,
el repaso y la revisión.

- Con un tope, la respuesta también se limita, y se aparta el doble de la cuenta aproximada de tokens.
- Un envío que salió y no contestó cuenta por lo máximo que pudo costar. Con un motor de pago se repite una sola vez; si la
  conexión falla antes de salir, hasta tres, porque seguro que no se cobró.
- Con tope de dinero y un modelo cuyo precio no se conoce, el trabajo no empieza: pon un tope de tokens o de peticiones.
- Los precios están en `lnc/motor/translate/capabilities.py`, con su fecha. Un modelo que no está ahí tiene precio desconocido: la
  ventana lo dice y no inventa un coste.
- Un «modelo propio» solo cuenta como gratis si su dirección es de este equipo o de la red de casa. Una pasarela local
  (puertos 3001 y 20128) o una dirección de fuera tienen precio desconocido.
- «Continuar» suma lo que ya gastó ese trabajo antes de pararse. Si era de la cola de una serie, cuenta también en el tope de la
  serie, pero ese tope solo lo hace cumplir la cola.
- Lo que Claude lee de su memoria de contexto se cuenta al precio normal, aunque cueste menos.

## 4. Qué sale del equipo

| Sale | No sale nunca |
|---|---|
| Los párrafos que se traducen y el contexto del perfil | La clave a otra dirección que la de su servicio, ni siguiendo una redirección |
| El glosario, las notas de personajes y los nombres de la serie que use el perfil | El archivo del libro, sus imágenes (los iconos van como marcas) y su ruta |
| Hasta cinco correcciones tuyas, como ejemplo de estilo | Las notas y términos de tomos posteriores |

El destino exacto se lee en «Plan y presupuesto…». Con una pasarela (FreeLLMAPI, OmniRoute) el texto va a tu equipo y de ahí a
los proveedores que tenga puestos: LightScriptor no sabe cuáles son ni si guardan lo que reciben.

La clave se guarda cifrada por Windows en las preferencias. No aparece en la base de datos, en los archivos junto al libro, en
el historial ni en los registros de errores.

## 5. Dónde se guarda

| Archivo | Qué es |
|---|---|
| `%APPDATA%\LightScriptor\traduccion\<id>.sqlite` (o `datos\traduccion` en la versión portable) | La base de cada libro: párrafos, traducciones, anteriores, trabajos y gasto. **Es la que manda** |
| `<libro>.lnepub.traduccion.json` | Copia junto al libro. Se escribe cada 20 s si hubo cambios, y al cerrar y al aplicar |
| `%APPDATA%\LightScriptor\traduccion\serie-<nombre>.json` | La cola de una serie |
| `*.bak` | Un archivo dañado se aparta con este nombre, no se borra |

La base está fuera de carpetas sincronizadas a propósito. Si mueves el libro con su `.json`, la traducción lo sigue: el `.json`
lleva el identificador de su base, y contiene todo lo necesario para rehacerla en otro equipo.

## 6. Recuperar

| Qué pasó | Qué hacer |
|---|---|
| Se pausó, se cerró o se fue la luz | Abre «Traducir…» y pulsa «Continuar». Solo pide lo que falta |
| «N párrafos se enviaron… y no se sabe si se cobraron» | Decide: repetirlos puede cobrarse dos veces. Si dices que no, siguen pendientes |
| Aviso «No se pudo guardar la traducción» | No cierres. Libera sitio y pulsa «Guardar otra vez», o «Guardar copia en…» |
| Falta el `.json` junto al libro | Al abrir se ofrece «Recuperarla» desde la base |
| Tienes otra copia | «Más › Recuperar de una copia…»: rellena lo que falta; lo distinto va a «Por decidir» |
| «La guardó una versión más nueva» | Actualiza la aplicación. No se abre para no perder parte |

«Historial de trabajos…» dice, por trabajo y por capítulo, qué se guardó, qué falló, por qué y cuánto gastó.

## 7. Personajes y términos

En «Glosario y estilo…» cada término y personaje puede llevar otros nombres, género, trato y relaciones. Lo que propone la IA
entra como **propuesta** y no pasa por encima de nada decidido hasta que pulsas «Confirmar». «Bloquear» impide que otra
propuesta lo cambie. Si la IA amplía la nota de un personaje, «Volver a la nota de antes» la deshace. Orden de prioridad: tu corrección en el párrafo, lo decidido en el tomo, lo decidido en la serie y, al
final, las propuestas. De los tomos posteriores no se usa nada.

«Exportar canon…» e «Importar canon…» llevan todo a un `.json` (`lightscriptor-canon-1`). El CSV y el TMX siguen igual.

## 8. Traducir una serie

«Serie › Tomos › Traducir la serie…» pone varios tomos en cola.

- Tú eliges cuáles y en qué orden. No hay ninguno puesto al principio.
- «Cada tomo espera a que termine el anterior» viene marcado: así cuenta con los nombres decididos antes. Si uno falla, los que
  lo esperan dicen «Espera a «…»».
- Hay un tope por tomo y otro para toda la serie. Un tomo que ya gastó y se movió de carpeta sigue en la lista, sin elegir: lo que
  gastó cuenta.
- Un tomo con un envío aplazado sin recoger queda en pausa y dice cómo recogerlo.
- «Pausar este tomo» deja seguir a los demás solo si no lo esperan. «Pausar la cola» para todo.
- La cola sigue aunque cierres su ventana, y se retoma tras cerrar la aplicación.
- Cada tomo se lee como quedó en su última revisión. **No cambia ningún libro**: se revisa y se aplica en su «Traducir…».

## 9. Envíos aplazados (solo Claude)

En «Plan y presupuesto…», apagado por defecto. Entrega todos los lotes de una vez a la API Message Batches de Anthropic.

- Mitad de precio. Suele tardar menos de una hora y como mucho 24. El servicio guarda los resultados 29 días.
- Antes de cada entrega se enseña destino, plazo y coste máximo, y hay que aceptarlo.
- Se puede cerrar la aplicación. «Consultar ahora» lo recoge; también está en el historial, con «Cancelar en el servicio…».
- Se apunta en la base de este equipo: con «Guardar como antes» no se puede usar.
- No hay segunda pasada ni revisión con IA. Los párrafos que no caben en una petición se quedan pendientes.
- Si se corta justo al entregarlo no se repite solo: el servicio no ofrece una forma documentada de hacerlo sin riesgo de pagar
  dos veces. Los párrafos quedan «en duda». Si el servicio lo aceptó pero no se pudo apuntar, el aviso da su identificador para
  buscarlo en la consola del servicio.

**Sin verificar con el servicio real**: se ha probado contra un simulador hecho a partir de la documentación oficial leída el
27-12-2026.

## 10. Volver a la forma anterior

«Plan y presupuesto… › Guardar como antes, solo en el archivo de junto al libro». Vale al volver a abrir «Traducir…».

- Lo último de la base se lleva antes al `.json`. La base no se borra: al desmarcar la casilla se sigue con ella.
- Sin base no se puede continuar un trabajo cortado de golpe, y guardar un libro grande tarda más.
- Una versión anterior de la aplicación abre el `.json` nuevo y ve las traducciones que valen para todas las apariciones de un
  texto. Las que son distintas según dónde salen van aparte, en `apariciones`: esa versión no las enseña **y las borra del
  archivo si guarda**. La base de este equipo las conserva, y vuelven al usar otra vez la versión nueva. Para llevarlas a otro
  equipo, antes haz «Más › Guardar una copia de la traducción…».
- Ensayado el 27-12-2026 sobre copias, con la versión 83981c9: abre el archivo nuevo sin error, no enseña ninguna variante como
  si valiera para todos los sitios, y después de guardar con ella la versión nueva recupera las dos.

## 11. Límites conocidos

- La cuenta de tokens es aproximada. Con un modelo que cuente más del doble, una petición podría pasarse del tope.
- Un cobro solo se sabe si el proveedor contesta. Lo cortado se cuenta por lo máximo.
- **Posibles cambios de sentido** reúne indicios locales de negación y certeza. Del inglés al español también compara algunos adjetivos con el sujeto o quien habla, el pasado con el futuro y la primera persona con la segunda. Abre la fila para ver el motivo. No cambia el texto ni gasta otra petición. Una traducción libre puede activar el aviso. Los nombres por sí solos no determinan el género, y hacen falta ojos humanos para el trato, las frases ambiguas y los cambios de hablante que dependen del contexto.
- Cada petición cuesta de 30 a 90 ms de disco por las tres escrituras seguras: más cuanto más largo es el capítulo. No se nota
  frente a los segundos de un modelo.
- El modelo que trae Gemini de serie, `gemini-2.5-flash`, no tiene precio conocido aquí y razona antes de contestar: con un tope de
  dinero no sale, y con uno de tokens puede quedarse sin sitio.
- Un libro de 100.000 párrafos abre en unos 16 s. Uno real tiene entre 3.000 y 5.000.
- Google Traductor gratuito es una vía no oficial: puede cortar por exceso de peticiones.

## OpenCode 2

Instala la CLI de OpenCode y comprueba en una terminal que funcionan `opencode --version` y `opencode models --standalone`. En Windows se admite el ejecutable en el PATH y la instalación de npm de `@opencode/cli`. Reinicia LightScriptor si lo instalaste con la aplicación abierta.

En **Opciones → Traducción** hay dos motores independientes.

- **OpenCode (gratuitos)** consulta la CLI con carpetas temporales de configuración y datos. Solo acepta rutas presentes en el catálogo con el formato `opencode/…-free`. No admite OpenCode Go, rutas de pago ni cambios automáticos de proveedor. Un modelo gratuito sin ese sufijo queda fuera por precaución.
- **OpenCode (mis proveedores)** usa la configuración global de tu CLI. Selecciona una ruta completa, por ejemplo `omniroute/auto/best-free`. No copies claves en LightScriptor. Arranca la pasarela si la ruta lo requiere. El catálogo excluye `opencode/` y `opencode-go/`. La disponibilidad, el precio y la selección interna de una ruta automática dependen de la cuenta y de la pasarela. OpenCode puede guardar la sesión archivada en tu equipo.

Pulsa **Buscar modelos**, selecciona uno y utiliza **Probar conexión** antes de aceptar. La prueba envía una frase ficticia en inglés para traducirla al español y consume cuota o saldo. Una respuesta válida comprueba la comunicación, sin evaluar la calidad literaria. Si falta un proveedor, comprueba su configuración global en OpenCode. El conector se ejecuta fuera de tu proyecto y no lee la configuración local de su carpeta.

Cada lote viaja por la entrada estándar de una sesión nueva con herramientas denegadas. El texto y el contexto editorial pueden salir del equipo y quedar en manos del proveedor. Comprueba sus condiciones antes de enviar material privado. Para controlar el volumen usa el límite de peticiones de LightScriptor. La CLI no permite imponer un tope estricto de tokens de salida y puede realizar operaciones internas adicionales. Al recibir un error de cuota, espera el plazo indicado antes de reanudar. Si la CLI no indica un plazo, se sugiere esperar un minuto.

## Catálogo de modelos

En **Opciones → Traducción**, pulsa **Buscar modelos** una vez por motor y **Aceptar** para guardar las listas junto a tus preferencias. Puedes cambiar de motor y volver sin consultar la red. Una búsqueda fallida conserva la lista anterior. La fecha indica cuándo se actualizó. Si cambias la clave o la URL, vuelve a buscar los modelos para esa conexión.

En cada fila se distinguen el coste y el resultado de la última prueba. El coste se refiere al texto. Se usa la tarifa publicada por el proveedor cuando la comunica. Las rutas que una pasarela anuncia como gratuitas se identifican por separado. Si faltan datos, se indica que el precio depende del plan o de la pasarela, o que es desconocido.

**Sin probar** significa que todavía no se comprobó el modelo. Selecciónalo y pulsa **Probar conexión** para traducir una frase ficticia, lo que puede consumir cuota o saldo. **Activo** indica que el modelo respondió correctamente en la fecha indicada. Las cuotas, la disponibilidad y los precios pueden cambiar. No se hacen pruebas automáticas en masa al abrir LightScriptor.

Activa **Solo gratuitos y activos** para ver los modelos del catálogo marcados como **Gratis** cuya última prueba fue correcta. No incluye rutas que la pasarela solo anuncia como gratuitas. El filtro se guarda por motor al aceptar. Filtrar no cambia la selección anterior ni envía consultas. Puedes dejar el filtro activado mientras compruebas los modelos.

**Probar todos los gratuitos** actualiza el catálogo del motor seleccionado y traduce una frase ficticia del inglés al español con cada modelo marcado como **Gratis**, incluso si todavía no aparece en el filtro. Consume cuota gratuita. LightScriptor prueba uno a la vez, sin enviar contenido del libro. Si falla la consulta de precios o del catálogo, no se usa la lista anterior para enviar pruebas. OpenRouter se comprueba con un intervalo mínimo de 3,2 segundos. Un límite específico del modelo permite seguir con los demás. Ante un 429 sin alcance claro, se espera antes de probar el siguiente y se pausa si se repite o si la espera indicada supera los 30 segundos. Los límites compartidos, la falta de saldo o de acceso detienen la ronda. Cuando hay un plazo de espera se muestra la hora local para volver a probar. La siguiente ronda empieza por los pendientes. Puedes pulsar **Cancelar pruebas** en cualquier momento. Los modelos pendientes conservan su última comprobación y fecha como referencia y quedan fuera del filtro de activos hasta que vuelvan a responder correctamente. Pulsa **Aceptar** para guardar los resultados.

## Motores CLI

Abre la herramienta en una terminal e inicia sesión antes de elegirla en **Opciones → Traducción**. Si acabas de instalarla, reinicia LightScriptor. Los motores **(CLI)** usan la autenticación que resuelve cada programa en el equipo, incluidas las claves que reciba del entorno. No pegues contraseñas ni claves en el selector de modelo.

| Motor | Ejecutable comprobado | Qué muestra «Buscar modelos» |
|---|---|---|
| Antigravity (CLI) | `agy` 1.6.4 | El catálogo de `agy models` |
| Claude Code (CLI) | `claude` 2.1.358 | Los alias sonnet, opus y haiku |
| Codex (CLI) | `codex` 0.180.0 | Modelos visibles en la caché local de Codex, si existe |

**Predeterminado** deja que la herramienta elija el modelo sin enviar un identificador. Puedes escribir un identificador compatible en **Otro…**. La lista no comprueba el acceso. **Probar conexión** envía una frase de ejemplo. Acepta los ajustes para conservar el motor, el modelo y la última prueba. No se incluyen estas cuentas en las pruebas masivas gratuitas.

Cada lote usa un proceso independiente en una carpeta temporal, con el texto enviado por entrada estándar y restricciones sobre las herramientas. Para evitar que se carguen automatizaciones del proyecto, Codex omite la configuración personal y sus reglas, Claude Code restringe los ajustes y Antigravity recibe permisos de sesión. Por ello el modelo elegido por defecto puede diferir del de una sesión interactiva. La traducción puede salir del equipo y generar registros o historial en la CLI o en el proveedor. Usa documentos que puedas compartir.

Estos motores trabajan en serie por herramienta. Admiten límites de peticiones de LightScriptor, pero el consumo interno de la CLI y el coste dependen del proveedor. Con topes estrictos de tokens o dinero, el trabajo se detiene antes de enviar texto. La aplicación no cambia de proveedor si falla el elegido.

Referencias de los modos de ejecución de [Antigravity](https://antigravity.google/docs/cli/headless/), [Claude Code](https://code.claude.com/docs/en/headless) y [Codex](https://developers.openai.com/codex/noninteractive/).
