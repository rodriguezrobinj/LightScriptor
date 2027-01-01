# Firma y publicación

Cómo se firma LightScriptor, qué comprueba el actualizador y qué falta para activarlo. Estado a 31 de diciembre de 2026: **los pasos
están hechos y probados con un certificado de mentira; no hay certificado real, así que ninguna versión publicada va firmada**.

## Qué protege cada comprobación

| Comprobación | Qué demuestra | Qué no demuestra | Estado |
|---|---|---|---|
| `SHA256SUMS.txt` | El archivo es el de la release | Quién hizo la release: quien pudiera cambiarla cambiaría también la suma | Activa |
| Atestación de GitHub | Lo construyó `release.yml` de este repositorio, desde ese tag | Que el código del repositorio sea bueno | Activa |
| Firma Authenticode | Quién publica, y que nadie tocó el archivo después | Que Windows no avise: SmartScreen también mira la reputación | Falta el certificado |

## Cómo funciona

1. `release.yml` decide al empezar si se firma. Un tag `v*` sin certificado **se detiene**, salvo que la variable del repositorio
   `PUBLICAR_SIN_FIRMA` valga `si`; entonces publica sin firma y lo deja escrito como aviso.
2. Escribe los nombres de `SIGN_PUBLISHERS` en `PUBLISHERS` (`lnc/util/updater.py`), dentro del programa que se va a publicar.
3. Firma `LightScriptor.exe` antes de comprobar Chromium y de hacer el `.zip`: los dos paquetes llevan el mismo ejecutable.
4. Inno Setup firma el instalador y el desinstalador con el mismo script, `installer/firmar.ps1`. Si la firma falla, no hay instalador.
5. Comprueba que el actualizador que se publica acepta ese instalador. Las sumas y la atestación se hacen después, sobre lo ya firmado.

`installer/firmar.ps1` firma con SHA-256 y sello de tiempo, y falla si Windows no da la firma por válida, si el editor no está en
`SIGN_PUBLISHERS` o si falta el sello. Las compilaciones locales no firman.

El actualizador instala una versión nueva si cuadra su SHA-256 y, cuando `PUBLISHERS` no está vacío, si la firma es válida y es de uno
de esos editores. Con `PUBLISHERS` vacío, como ahora, un instalador sin firma o de un editor desconocido solo se ejecuta si la persona lo
acepta en una pregunta cuya respuesta de fábrica es «No». Una firma rota no se instala nunca.

## Qué hay que configurar

En *Settings → Secrets and variables → Actions* del repositorio. Las claves van siempre como secretos, nunca en el código ni en un chat.

| Nombre | Tipo | Qué es |
|---|---|---|
| `SIGN_PFX_BASE64` | Secreto | El certificado `.pfx` en Base64 |
| `SIGN_PFX_PASSWORD` | Secreto | Su contraseña |
| `SIGN_ARGUMENTOS` | Secreto | En lugar de los dos anteriores: lo que `signtool` necesita para encontrar la clave (`/sha1 <huella>`, o `/dlib <dll> /dmdf <json>` de un servicio en la nube) |
| `SIGN_PUBLISHERS` | Variable | Los nombres (CN) admitidos, separados por `;`, escritos igual que en el certificado |
| `SIGN_TIMESTAMP` | Variable | Servidor del sello de tiempo. Sin ella, `http://timestamp.digicert.com` |
| `PUBLICAR_SIN_FIRMA` | Variable | `si` para publicar sin certificado a propósito |

## Qué falta para activarla

1. **Conseguir el certificado.** Lo compra o solicita la persona responsable del proyecto, con su identidad: es una decisión suya y no se
   puede automatizar. Desde junio de 2023 las claves de los certificados públicos de firma de código deben estar en un dispositivo o en un
   servicio en la nube, así que lo normal será la vía de `SIGN_ARGUMENTOS` y no un `.pfx`.
2. **Conectar el servicio elegido.** Si es en la nube, añadir a `release.yml` el paso que instala su biblioteca y da acceso a GitHub.
   Esta vía **no está probada**: depende del proveedor.
3. **Rellenar los secretos y variables** de la tabla. Para ensayar, ejecutar manualmente el flujo sobre una etiqueta existente que ya incluya estos cambios. Crear y subir una etiqueta nueva inicia una publicación.
4. **Comprobar los artefactos de prueba** en un Windows limpio. Revisar *Propiedades → Firmas digitales* del programa, del instalador y del desinstalador. Probar la instalación, la actualización desde la versión anterior y la desinstalación.
5. Quitar de `README.md` y `portable/LEEME.txt` la frase de que las versiones no van firmadas y poner el nombre del editor.

## Ensayar sin publicar

En la [ejecución manual de GitHub Actions](https://docs.github.com/en/actions/how-tos/manage-workflow-runs/manually-run-a-workflow), una rama genera artefactos sin firmar. Una etiqueta `v*` que contiene esta versión del flujo exige certificado y editor, incluso si `PUBLICAR_SIN_FIRMA` vale `si`. La ejecución manual no publica la versión, no la atestigua ni actualiza WinGet. Una etiqueta antigua ejecutaría el flujo antiguo.

Una opción que el responsable puede evaluar es la [solicitud para proyectos de código abierto de SignPath Foundation](https://signpath.org/apply.html). Hay que comprobar sus [condiciones](https://signpath.org/terms), identificar a los responsables y obtener la aprobación del proyecto. Esta vía requiere integrar el servicio de firma en el flujo. No se ha solicitado el alta ni configurado un proveedor.

## Probar los pasos sin certificado

En PowerShell, con el SDK de Windows instalado. El certificado se crea en el momento, no se instala como de confianza y hay que borrarlo:

```powershell
$c = New-SelfSignedCertificate -Type CodeSigningCert -Subject 'CN=Prueba LightScriptor' -CertStoreLocation Cert:\CurrentUser\My
$env:SIGN_ARGUMENTOS = "/sha1 $($c.Thumbprint)"
$env:SIGN_PUBLISHERS = 'Prueba LightScriptor'
Copy-Item dist\LightScriptor\LightScriptor.exe $env:TEMP\prueba.exe
.\installer\firmar.ps1 $env:TEMP\prueba.exe -Simulacion
# Windows deja otra copia del certificado en CA
Remove-Item $env:TEMP\prueba.exe, "Cert:\CurrentUser\My\$($c.Thumbprint)", "Cert:\CurrentUser\CA\$($c.Thumbprint)"
```

Debe acabar con «SIMULACIÓN, no sirve para publicar». Sin `-Simulacion` tiene que fallar: Windows no confía en ese certificado. Una firma
simulada comprueba los pasos, no la identidad de nadie.

## Cambiar de certificado

- **Renovación con el mismo nombre (CN)**: no hay que hacer nada más. Lo ya firmado sigue valiendo por el sello de tiempo.
- **Nombre nuevo**: publica primero una versión firmada con el certificado viejo y con los dos nombres en `SIGN_PUBLISHERS`. La siguiente ya
  puede ir firmada con el nuevo. Quien se salte esa versión intermedia tendrá que descargarla a mano.
- **Certificado perdido o robado**: pide su revocación al emisor, quita su nombre de `SIGN_PUBLISHERS` y avisa en la release. Las versiones ya
  instaladas no aceptarán la del editor nuevo: hay que descargarla a mano de Releases.

## Paso de las versiones sin firma a las firmadas

Las versiones publicadas hasta ahora solo comprueban la suma SHA-256, así que instalan la primera firmada sin problema. A partir de ella el
actualizador exige un editor conocido y rechaza lo que no vaya firmado. Volver a publicar sin firma dejaría a esas personas sin
actualizaciones automáticas: no lo hagas.
