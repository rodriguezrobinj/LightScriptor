# Traducción por lotes: cómo funciona y cómo se opera

Guía de la ventana «Traducir…» desde el motor nuevo (diciembre de 2026). Explica qué sale del equipo, qué se guarda y dónde,
cómo se recupera un trabajo cortado y cómo volver a la forma de guardar anterior.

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

## 2. Perfiles: qué ve la IA

| Perfil | Qué acompaña a cada lote | Para qué |
|---|---|---|
| Completo | El capítulo original entero, si cabe | Lo de siempre y lo que viene por defecto. El que más entiende y más gasta |
| Literario | Resumen, 12 párrafos antes y 8 después, todo el glosario; la IA revisa cada lote | El más cuidado: el doble de peticiones |
| Equilibrado | Resumen, los personajes y términos que salen, los párrafos vecinos | Mucho menos texto de entrada |
| Económico | Solo los párrafos vecinos y los términos que salen | El más barato; se equivoca más con quién habla |

El perfil solo afecta a las IA. Google y DeepL traducen frase a frase.

**Modelos que razonan antes de contestar.** Los de DeepSeek razonan si no se les dice lo contrario, y lo cobran como respuesta.
Equilibrado y Económico les piden que no lo hagan. Completo y Literario los dejan razonar: la estimación lo avisa con «y lo que
razone el modelo», porque esa parte no se puede calcular antes. Con un tope puesto se apartan 16.000 tokens más por petición
para que quepa; si el tope no da para eso, la petición no sale. Con un tope pequeño y DeepSeek, usa Equilibrado o Económico.

Con 240 párrafos de 200 letras y un proveedor simulado, la entrada fue: Completo 110.214 tokens, Literario 78.259, Equilibrado
36.559 y Económico 20.272. Son tokens contados sobre los mensajes, no una factura. Falta comparar a ciegas la calidad de los
cuatro con modelos reales y una persona; por eso el perfil por defecto no ha cambiado.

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
- El género, el trato y los cambios de sentido no se detectan sin una IA que revise.
- Cada petición cuesta de 30 a 90 ms de disco por las tres escrituras seguras: más cuanto más largo es el capítulo. No se nota
  frente a los segundos de un modelo.
- El modelo que trae Gemini de serie, `gemini-2.5-flash`, no tiene precio conocido aquí y razona antes de contestar: con un tope de
  dinero no sale, y con uno de tokens puede quedarse sin sitio.
- Un libro de 100.000 párrafos abre en unos 16 s. Uno real tiene entre 3.000 y 5.000.
- Google Traductor gratuito es una vía no oficial: puede cortar por exceso de peticiones.
