# Notas NPS del correo, cargadas solas

Un script que corre **dentro de tu Google** (no en Railway): lee los correos del ejecutivo de BCP con permiso de **solo
lectura**, saca la nota de cada terminal y la escribe en la hoja **Notas** de tu Google Sheet (la que usa la app).
No se guarda ninguna clave en ningún lado.

Lee dos tipos de correo:

- **Rudy Chávez** (`rudychaveza@bcp.com.pe`), casi semanal, para 5 locales: por terminal, la nota **Final** del mes cerrado y la
  **Parcial** del mes en curso.
- **Marion Estremadoyro** (`mestremadoyro@bcp.com.pe`), ejecutiva de **Faucett** (terminal H994900): su correo mensual de
  **comisiones** trae la nota **Final** del mes ("RESULTADO NPS OCTUBRE 2026"). Solo se lee esa frase; los montos de
  comisión del correo se ignoran. No manda notas parciales.

El local se reconoce por el terminal: `H000715` → el local cuyo nombre termina en `-H0715`; `H994900` → el que termina en
`-H4900` (el de Faucett debe llamarse así en la hoja **Config**, por ejemplo `Faucett A50-H4900`).

## Instalación (una sola vez, ~10 minutos)

1. Abre tu **Google Sheet** de la app → menú **Extensiones → Apps Script**.
2. En el editor, a la izquierda toca el engranaje **⚙️ Configuración del proyecto** y marca
   **«Mostrar el archivo de manifiesto "appsscript.json" en el editor»**. Vuelve a **Editor** (`< >`).
3. Abre `appsscript.json` y **reemplaza todo su contenido** por el de `apps_script/appsscript.json` (en el repositorio).
   Eso hace que el script pida **solo** lectura de Gmail y acceso **solo a esta hoja**.
4. Abre `Código.gs`, **borra todo** y pega el contenido completo de `apps_script/notas_nps_correo.js`. Guarda (💾).
5. Arriba elige la función **`cargarNotasDelCorreo`** y toca **Ejecutar**. Google pide permisos:
   - **Revisar permisos** → elige tu cuenta.
   - Sale «Google no ha verificado esta aplicación»: es tu propio script. Toca **Configuración avanzada → Ir a
     (nombre del proyecto) (no seguro)** → **Permitir**.
6. Abajo se abre el **Registro de ejecución**. Debe decir algo como
   `Correos de notas leidos: 5. Notas nuevas: 10. Actualizadas: 0. Sin cambios: 0. Terminales sin local: 0.`
   Abre la hoja **Notas** y revisa que estén las notas (columna `cargado_por` = «Correo BCP»).
7. Elige la función **`instalarDisparador`** y toca **Ejecutar** (una vez). Desde ahí se ejecuta solo **cada 6 horas**.

El bot avisa por Telegram cuando llegan notas nuevas o cambiadas (y marca en riesgo las parciales menores a 55).

## Cargar lo que llegó ANTES de instalar el reenvío (una sola vez)

El filtro de Gmail solo reenvía correos nuevos. Para cargar el último que ya tenías (por ejemplo el de Rudy del 26/11):

1. En el Gmail personal abre el correo de Rudy, toca los tres puntos **⋮** de arriba → **Reenviar todo**, y envíalo a tu correo
   institucional. Haz lo mismo con el correo de comisiones de Marion (**Reenviar**).
   Hazlo dentro de la semana del correo: así la fecha de corte de la nota parcial sale bien (por ejemplo 26/11).
2. En Apps Script, en `REMITENTES` agrega **temporalmente** tu Gmail: `'josuehuertasg@gmail.com'`. Guarda y ejecuta
   `cargarNotasDelCorreo`. Un reenvío sale con tu dirección como remitente, y por seguridad se rechaza si no está en la lista.
3. Revisa la hoja **Notas** y **quita esa dirección** de `REMITENTES`. Guarda.

## Cosas que conviene saber

- **Solo lee correos de las direcciones de `REMITENTES`** (al inicio del script; ahora Rudy y Marion). Si otro
  ejecutivo te manda la nota, agrega su dirección ahí. No se acepta «cualquier @bcp.com.pe» porque el remitente se puede
  falsificar y estas notas deciden pagos.
- **Mira los últimos 45 días** en cada corrida y deja una sola nota por local, mes y tipo (la del correo más reciente).
- Los decimales se **cortan a 1** (66.666 → 66.6), como hace BCP, para que un 54.96 no se redondee a 55 y apruebe de más.
- Si una nota que cargaste a mano **no coincide** con la del correo, manda la del correo y en `cargado_por` queda
  «Correo BCP (antes 90, cargó Josué)».
- Si un terminal **no coincide con ningún local**, no se carga: queda en la hoja **NotasSinLocal**, el Dashboard lo avisa
  en la sección de notas y el bot también. Se arregla corrigiendo el nombre del local en la hoja **Config** (debe terminar
  en `-H` + los 4 últimos dígitos del terminal) o cargando la nota a mano.
- Para **quitar el permiso** cuando quieras: <https://myaccount.google.com/permissions> → el proyecto → «Quitar acceso».
- **Error «Gmail respondió 403»** al ejecutar: la API de Gmail no está activada en el proyecto del script. En el editor,
  a la izquierda, **Servicios → + → Gmail API → Añadir**, y vuelve a ejecutar.
- Si Google cambia algo y falla, Apps Script te manda un correo de error; también se ve en **Ejecuciones** (menú izquierdo).
