<#
Firma un archivo con Authenticode y sello de tiempo, y comprueba el resultado con Windows. Lo llaman release.yml, para el programa, e Inno
Setup, para el instalador y el desinstalador. Las compilaciones locales no lo usan.

La clave llega por el entorno, nunca por el repositorio:
  SIGN_PFX_BASE64 y SIGN_PFX_PASSWORD  un certificado en archivo, o
  SIGN_ARGUMENTOS                      lo que signtool necesite para encontrarla: «/sha1 <huella>» de un certificado del almacén o de un
                                       llavero, o «/dlib <dll> /dmdf <json>» de un servicio en la nube.
  SIGN_PUBLISHERS                      los nombres (CN) admitidos, separados por «;». Son los que aceptará el actualizador.
  SIGN_TIMESTAMP                       servidor del sello de tiempo (RFC 3161).

-Simulacion admite un certificado en el que Windows no confía, para probar los pasos. Lo que firma no vale para publicar.
#>
param([Parameter(Mandatory)][string]$Archivo, [switch]$Simulacion)
$ErrorActionPreference = 'Stop'

$names = @("$env:SIGN_PUBLISHERS" -split ';' | ForEach-Object { $_.Trim() } | Where-Object { $_ })
if (-not $names) { throw 'Falta SIGN_PUBLISHERS: sin el nombre del editor no se puede comprobar la firma.' }
$signtool = Get-ChildItem "${env:ProgramFiles(x86)}\Windows Kits\10\bin\*\x64\signtool.exe" -ErrorAction SilentlyContinue |
    Sort-Object { [version]$_.Directory.Parent.Name } | Select-Object -Last 1
if (-not $signtool) { throw 'No está signtool.exe: instala el SDK de Windows.' }
$server = if ($env:SIGN_TIMESTAMP) { $env:SIGN_TIMESTAMP } else { 'http://timestamp.digicert.com' }

$pfx = $null
try {
    if ($env:SIGN_PFX_BASE64) {
        $pfx = Join-Path ([IO.Path]::GetTempPath()) "lnepub-firma-$PID.pfx"
        [IO.File]::WriteAllBytes($pfx, [Convert]::FromBase64String($env:SIGN_PFX_BASE64))
        $key = @('/f', $pfx, '/p', $env:SIGN_PFX_PASSWORD)
    } elseif ($env:SIGN_ARGUMENTOS) {
        $key = @([regex]::Matches($env:SIGN_ARGUMENTOS, '"([^"]*)"|(\S+)') | ForEach-Object { $_.Groups[1].Value + $_.Groups[2].Value })
    } else {
        throw 'No hay con qué firmar: faltan SIGN_PFX_BASE64 o SIGN_ARGUMENTOS.'
    }
    & $signtool.FullName sign /q /fd SHA256 /tr $server /td SHA256 @key $Archivo
    if ($LASTEXITCODE -ne 0) { throw "signtool no pudo firmar $Archivo (código $LASTEXITCODE)." }
} finally {
    if ($pfx) { Remove-Item $pfx -Force -ErrorAction SilentlyContinue }
}

$found = Get-AuthenticodeSignature -LiteralPath $Archivo
$who = if ($found.SignerCertificate) { $found.SignerCertificate.GetNameInfo('SimpleName', $false) }
if ($names -cnotcontains $who) { throw "Firma «$who», que no está en SIGN_PUBLISHERS." }
if (-not $found.TimeStamperCertificate) { throw 'La firma no lleva sello de tiempo: dejaría de valer al caducar el certificado.' }
if ($Simulacion) {
    if ($found.Status -notin 'Valid', 'UnknownError', 'NotTrusted') { throw "La firma no se sostiene: $($found.Status)." }
    Write-Host "SIMULACIÓN, no sirve para publicar: $Archivo, «$who», Windows dice $($found.Status)."
} else {
    if ($found.Status -ne 'Valid') { throw "Windows no da la firma por válida: $($found.Status). $($found.StatusMessage)" }
    Write-Host "Firmado: $Archivo, «$who»."
}
