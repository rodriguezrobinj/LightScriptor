# Compartir la biblioteca y sincronizar

Las dos cosas están en Herramientas → Publicación y proyectos, y en la paleta de comandos. Ninguna está encendida de fábrica.

## Compartir biblioteca (OPDS)

OPDS es el formato de catálogo que entienden los lectores: KOReader, Thorium, Moon+ Reader, Librera, Kybook… El catálogo tiene portadas, series con su número, autores, lo último y búsqueda.

1. Abre «Compartir biblioteca (OPDS)…».
2. Añade los libros: «Añadir archivos…», o «Añadir los generados…» para los EPUB de los libros recientes. Solo se ve lo que está en esa lista.
3. Elige quién entra y pulsa «Encender».
4. En el lector, añade un catálogo con la dirección que sale, por ejemplo `http://127.0.0.1:8765/opds`.

| Quién entra | Qué pasa |
|---|---|
| Solo este equipo | Lo de fábrica. Nadie más puede conectarse |
| Red local, con contraseña | Otros aparatos de la misma red entran con el usuario y la contraseña. La dirección sale también en un código QR |

- Solo se comparten libros terminados: EPUB, PDF, MOBI, AZW3, FB2, DOCX y M4B. Una revisión (`.lnepub.json`) o un proyecto (`.lncproj`) no se pueden añadir.
- En la red local, la contraseña y los libros viajan sin cifrar. Úsalo en una red de confianza, no en una cafetería.
- Tras 10 contraseñas malas seguidas, esa dirección espera un minuto.
- Sigue encendido con la ventana cerrada. Se apaga con «Apagar» o al salir de la aplicación, y no se enciende solo.

## Sincronización (WebDAV)

Para seguir con un libro en otro equipo a través de una carpeta tuya: Nextcloud, ownCloud, un NAS o cualquier servidor WebDAV. Sube la revisión, las versiones, la traducción y las ilustraciones añadidas de los libros que elijas; de los demás, nada.

1. Abre «Sincronización (WebDAV)…», escribe la dirección, el usuario y la contraseña, y pulsa «Conectar».
   - Nextcloud: `https://tu-nube/remote.php/dav/files/tu-usuario`. Mejor con una contraseña de aplicación.
   - «Subir también el libro original» deja una copia completa en tu servidor. Sin marcarla, en un equipo nuevo hay que tener el archivo original.
2. Con el libro abierto, pulsa «Añadir el libro abierto».

Desde ahí se sube solo cada tantos minutos (los mismos que las copias automáticas) y al cerrar el libro. Bajar algo encima de tu trabajo lo decides siempre tú.

| Estado | Qué significa | Qué hacer |
|---|---|---|
| Al día | Lo de aquí es lo de la nube | Nada |
| Pendiente de subir | No hubo conexión | Se reintenta solo: al minuto, a los 2, a los 5, a los 15 y luego cada hora. La cola sigue ahí al reabrir la aplicación |
| Hay una versión más nueva | Seguiste en otro equipo | Al abrir el libro se pregunta. También con «Traer lo de la nube» |
| Cambió aquí y en otro equipo | Los dos tienen algo que el otro no | «Vale lo de aquí» o «Traer lo de la nube» |

Nada se pierde al elegir. Lo de la nube que dejas de usar sigue en «Versiones anteriores…» (se guardan 10 por libro) y lo de aquí queda en «Copias automáticas…».

- **Equipo nuevo**: conecta la cuenta, abre la pestaña «En la nube» y pulsa «Traer a este equipo…».
- **Desconectar**: olvida la cuenta y la contraseña en ese equipo. No borra ningún libro, ni aquí ni en el servidor.
- La contraseña se guarda en el Administrador de credenciales de Windows, nunca en los ajustes ni en los proyectos.
- Fuera de la red local solo se admite `https://`.
- Al conectar se prueba que el servidor comprueba versiones (`If-Match`). Si no lo hace, dos equipos podrían pisarse y la cuenta se rechaza.

### Cómo se guarda en el servidor

```
LightScriptor/
  <huella del original>/
    actual.json                 qué versión vale
    versiones/
      20261230-101500-….lncproj  proyectos portátiles, que se pueden abrir a mano
```

Cada versión se sube con un nombre propio y no se vuelve a escribir. Solo después cambia `actual.json`, y solo si sigue siendo el que se leyó. Una subida cortada a mitad no cambia lo que vale, y si dos equipos suben a la vez, el segundo recibe un conflicto.

## Qué está comprobado

`tests/test_opds.py` y `tests/test_sync.py` usan servidores de verdad en este equipo: dos copias que divergen, un equipo que escribe justo entre medias, el servidor caído, una subida cortada, volver a una versión y desconectar.

Sin probar: un Nextcloud, un ownCloud o un NAS reales, y los lectores OPDS uno a uno. No se admite la autenticación Digest, solo Basic.
