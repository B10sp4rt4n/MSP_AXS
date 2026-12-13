# AXS Android · piloto San Luis

Paquete `com.synappssys.axs`, Android 8 o posterior (API 26), destino API 36.
La app utiliza Android Browser Helper 2.8.0 / Trusted Web Activity. Tiene un
icono propio y abre AXS sin controles de navegador cuando Android y el navegador
verifican Digital Asset Links. No incluye WebView ni cambia la autenticación.

El primer inicio ofrece Residente o Caseta y recuerda esa preferencia local.
Volver desde el portal permite elegir otra entrada. Elegir una entrada no
concede ningún rol: cada portal consulta el usuario y exige su sesión/scope.
El residente usa el origen instalado del piloto, con QR/histórico/push ya
conectados a operación. Caseta utiliza `https://app.axs-mx.com` y la identidad
operativa del vigilante, sin conectarla a una base de demostración.

## Compilación y firma

Java 17, Gradle 8.13, plataforma Android 36 / build-tools 36.0.0.
Ejecutar `gradle -p android testReleaseUnitTest lintRelease assembleRelease bundleRelease`.
El workflow android-pilot genera APK/AAB sin firmar y herramientas para firmar.
La llave privada se conserva fuera de Git y de los runners. Firmar localmente
el APK alineado con apksigner; firmar el AAB con jarsigner. No distribuir los
paquetes unsigned. El APK final debe pasar `apksigner verify --verbose`.

La huella SHA-256 de la firma de este piloto:
`D7:05:0A:E0:3E:DD:28:63:A2:FD:48:91:1A:FE:6E:46:82:45:AC:6E:4E:8A:7C:66:21:CB:9D:25:7F:48:E1:D1`.

Ambos orígenes deben servir `/.well-known/assetlinks.json` públicamente, con el
paquete y huella anteriores. No se desactiva la verificación de origen. Si no
se verifica, puede aparecer una barra de navegador: esa instalación no acredita
la experiencia de pantalla completa. Google Play puede utilizar otra firma de
distribución; agregar la huella de App Signing de Play antes de distribuir allí.

## Cámara, evidencias y avisos

La cámara se solicita desde los controles operativos de QR y fotografías, a
través del navegador verificado. No se solicitan permisos generales de archivos
o cámara al iniciar. La delegación de notificaciones incluye el permiso de
Android 13+ y su Activity de consentimiento; el residente activa además Avisos
en Mi vivienda. Conservar la selección expresa de nombre de la visita.

No hay registro sin Internet ni almacenamiento local de identificaciones. Si
se pierde la red, confirmar la recuperación del registro en el servidor antes
de repetir una entrada/salida. Las fotos sin guardar deben capturarse de nuevo
si se abandona la página, tal como indica el flujo de caseta.

## Aceptación física pendiente

1. Instalar el APK firmado en Android de prueba y abrir AXS desde su icono.
2. Residente: iniciar sesión con la cuenta vinculada de Pensamientos 36, crear
   invitación, compartir/recuperar QR y activar avisos con consentimiento.
3. Caseta: iniciar sesión con su cuenta operativa registrada y verificar San Luis.
   Escanear ese QR, confirmar una entrada y comprobar rechazo del duplicado.
4. Sin prerregistro: crear pendiente, capturar frente/reverso, guardar evidencia,
   obtener la autorización que exijan las reglas y confirmar la entrada.
5. Registrar salida y comprobar histórico y avisos con el teléfono bloqueado.
6. Cortar/restablecer Internet durante un registro y verificar que no se duplique.

Compilación, firma, asociación de dominios y ensayos automáticos se comprueban
por separado. No equivalen a una cámara física ni a recepción push en Android.

## Google Play

El AAB es un entregable para la prueba interna en la cuenta de organización de
SynAppsSys. Aún no se publica en Play: el usuario confirmó que no tiene esa
cuenta. Preparar ficha, icono, capturas reales, privacidad y declaración de datos
de acuerdo con lo que realmente recolectan los portales (cuenta, vivienda,
visitas y evidencias). La clasificación/revisión corresponde a Play Console;
no se presenta el AAB como una aplicación aprobada por la tienda.
