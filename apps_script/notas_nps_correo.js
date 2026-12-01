/**
 * Carga automatica de las notas NPS que manda el ejecutivo de BCP por correo.
 *
 * Corre DENTRO de tu cuenta de Google (Apps Script, pegado en tu hoja de calculo): lee tus correos con permiso de
 * SOLO LECTURA, saca la nota de cada terminal y la escribe en la hoja "Notas" (la misma que usa la app). No se guarda
 * ninguna clave en Railway. Pasos para instalarlo: ver apps_script/LEEME.md.
 *
 * Cada correo trae, por terminal (local):
 *   - la nota FINAL del mes cerrado:   "Su nota de NPS al mes de OCTUBRE fue 100"
 *   - la nota PARCIAL del mes en curso: "Nota NPS - Satisfaccion a NOVIEMBRE es 87.5"  (al corte "11/26/2026")
 * El local se reconoce por el codigo de terminal (H000715 -> el local que termina en -H0715).
 *
 * Todo lo que decide algo (leer el correo, asignar el local, que escribir) son funciones puras: se prueban con Node
 * (tests/test_notas_correo.py). Lo unico que toca Google esta abajo, en "Parte de Google".
 */

// ====================================================================================================
// CONFIGURACION (lo unico que quiza quieras cambiar)
// ====================================================================================================
// Solo se leen correos de estas direcciones (si otro ejecutivo te manda la nota, agrega su correo aqui). No se acepta
// "cualquier @bcp.com.pe": alguien podria falsificar el remitente y cambiar notas que deciden pagos.
var REMITENTES = ['rudychaveza@bcp.com.pe', 'mestremadoyro@bcp.com.pe'];
var DIAS_ATRAS = 45;            // cuantos dias hacia atras mira en cada corrida
var CARGADO_POR = 'Correo BCP'; // asi aparece en la columna "cargado_por" de la hoja Notas
var HOJA_NOTAS = 'Notas';
var HOJA_CONFIG = 'Config';
var HOJA_SIN_LOCAL = 'NotasSinLocal';
var COLUMNAS_NOTAS = ['mes', 'local', 'nota', 'cargado_por', 'timestamp', 'tipo', 'fecha_corte'];
var COLUMNAS_SIN_LOCAL = ['timestamp', 'terminal', 'mes', 'tipo', 'nota', 'fecha_corte'];

// ====================================================================================================
// Parte pura (sin Google)
// ====================================================================================================
var MESES = {
  enero: 1, febrero: 2, marzo: 3, abril: 4, mayo: 5, junio: 6, julio: 7, agosto: 8,
  septiembre: 9, setiembre: 9, octubre: 10, noviembre: 11, diciembre: 12
};
var NOMBRE_MES = '[A-Za-zÁÉÍÓÚáéíóúÑñ]+';
var NUMERO = '(\\d+(?:[.,]\\d+)?)';
var RE_FINAL = new RegExp('nota\\s+de\\s+NPS\\s+al\\s+mes\\s+de\\s+(' + NOMBRE_MES + ')\\s+fue\\s+' + NUMERO, 'i');
// El correo mensual de comisiones (Marion Estremadoyro): "RESULTADO NPS OCTUBRE 2026  94.117647058823536" = nota FINAL del mes.
// Solo se lee esa frase: los montos de comisiones del mismo correo se ignoran.
var RE_RESULTADO = new RegExp('RESULTADO\\s+NPS\\s+(' + NOMBRE_MES + ')\\s+(20\\d{2})\\s+' + NUMERO, 'i');
var RE_TERMINAL = /terminal\s+(?:N[°º.]?\s*)?H(\d{3,})/i;
var RE_PARCIAL = new RegExp('Nota\\s+NPS\\s*[-–—]\\s*Satisfacci[oó]n\\s+a\\s+(' + NOMBRE_MES + ')\\s+es\\s+' + NUMERO, 'i');

function pad2(n) { return (n < 10 ? '0' : '') + n; }

/**
 * El texto del correo en una sola linea y sin los asteriscos de las negritas: al REENVIAR, Gmail convierte lo que estaba en
 * negrita en "*OCTUBRE *fue 100", y con esos asteriscos las frases no coincidirian.
 */
function limpiarTexto(cuerpo) {
  return String(cuerpo).replace(/\*/g, ' ').replace(/\s+/g, ' ');
}

function sinAcentos(t) {
  return String(t).normalize('NFD').replace(/[̀-ͯ]/g, '');
}

function numero(txt) {
  return parseFloat(String(txt).replace(',', '.'));
}

/** Corta a 1 decimal, como hace BCP: un 54.96 NO se redondea a 55 (aprobaria de mas). El 1e-9 evita que 57.3 salga 57.2. */
function truncar1(x) {
  return Math.floor(x * 10 + 1e-9) / 10;
}

/** 'OCTUBRE' en un correo de noviembre -> '2026-10'. Un mes posterior al del correo es del anio anterior. */
function mesDeNombre(nombre, anioCorte, mesCorte) {
  var m = MESES[sinAcentos(nombre).toLowerCase()];
  if (!m) return null;
  var anio = m <= mesCorte ? anioCorte : anioCorte - 1;
  return anio + '-' + pad2(m);
}

function fechaValida(c) {
  var d = new Date(Date.UTC(c.y, c.m - 1, c.d));
  return d.getUTCFullYear() === c.y && d.getUTCMonth() === c.m - 1 && d.getUTCDate() === c.d;
}

function diaNumero(c) {
  return Date.UTC(c.y, c.m - 1, c.d) / 86400000;
}

/**
 * La fecha de corte que dice el correo ("... Satisfaccion al 11/26/2026"). BCP la escribe mes/dia/anio, pero por si
 * algun dia cambia, entre mes/dia y dia/mes se elige la mas cercana a la fecha en que llego el correo.
 * `correo` es {y, m, d} (la fecha del correo, hora de Lima).
 */
function fechaDeCorte(texto, correo) {
  var f = texto.match(/Satisfacci[oó]n\s+al\s+(\d{1,2})\/(\d{1,2})\/(\d{4})/i);
  if (!f) return correo;
  var a = +f[1], b = +f[2], y = +f[3];
  var candidatas = [{ y: y, m: a, d: b }, { y: y, m: b, d: a }].filter(fechaValida);
  var mejor = null, distancia = Infinity;
  candidatas.forEach(function (c) {
    var dist = Math.abs(diaNumero(c) - diaNumero(correo));
    if (dist < distancia) { distancia = dist; mejor = c; }
  });
  return mejor && distancia <= 7 ? mejor : correo;
}

/**
 * Lee UN correo. Devuelve {terminal:'0715', terminalCompleto:'H000715', corte:{y,m,d}, notas:[{tipo, mes, nota,
 * fecha_corte}]} o null si no es un correo de notas NPS (por ejemplo, uno de comisiones).
 */
function leerCorreo(cuerpo, correo) {
  var t = limpiarTexto(cuerpo);
  var term = t.match(RE_TERMINAL);
  if (!term) return null;
  var corte = fechaDeCorte(t, correo);
  var notas = [];

  function agregar(coincidencia, tipo) {
    if (!coincidencia) return;
    var mes = mesDeNombre(coincidencia[1], corte.y, corte.m);
    var valor = numero(coincidencia[2]);
    if (!mes || !isFinite(valor) || valor < 0 || valor > 100) return;
    notas.push({
      tipo: tipo, mes: mes, nota: truncar1(valor),
      fecha_corte: tipo === 'Parcial' ? pad2(corte.d) + '/' + pad2(corte.m) : ''
    });
  }
  agregar(t.match(RE_FINAL), 'Final');
  agregar(t.match(RE_PARCIAL), 'Parcial');
  var resultado = t.match(RE_RESULTADO);
  if (resultado && !notas.some(function (n) { return n.tipo === 'Final'; })) {
    var mesR = MESES[sinAcentos(resultado[1]).toLowerCase()];
    var valorR = numero(resultado[3]);
    if (mesR && isFinite(valorR) && valorR >= 0 && valorR <= 100) {
      notas.push({ tipo: 'Final', mes: resultado[2] + '-' + pad2(mesR), nota: truncar1(valorR), fecha_corte: '' });
    }
  }
  if (!notas.length) return null;
  return { terminal: term[1].slice(-4), terminalCompleto: 'H' + term[1], corte: corte, notas: notas };
}

/**
 * Un correo puede traer VARIOS terminales (por ejemplo un hilo reenviado con "Reenviar todo"): se parte en bloques que
 * empiezan en "Estimado socio agente..." y cada bloque se lee por separado. Un correo normal es un solo bloque.
 */
function leerCorreos(cuerpo, correo) {
  var t = limpiarTexto(cuerpo);
  var salida = [];
  t.split(/(?=Estimado\s+Socio\s+Agente)/i).forEach(function (bloque) {
    var lectura = leerCorreo(bloque, correo);
    if (lectura) salida.push(lectura);
  });
  return salida;
}

/** El local cuyo nombre termina en -H + los 4 ultimos digitos del terminal. Solo si hay UNO (si no, null). */
function localDeTerminal(terminal4, locales) {
  var re = new RegExp('-H' + terminal4 + '$', 'i');
  var coinciden = locales.filter(function (l) { return re.test(String(l).trim()); });
  return coinciden.length === 1 ? String(coinciden[0]).trim() : null;
}

/** De todos los correos leidos, deja UNA nota por terminal + tipo + mes: la del correo mas reciente. */
function reunir(leidos) {
  var mapa = {};
  leidos.forEach(function (l) {
    l.lectura.notas.forEach(function (n) {
      var clave = l.lectura.terminal + '|' + n.tipo + '|' + n.mes;
      if (!mapa[clave] || l.correoMs >= mapa[clave].correoMs) {
        mapa[clave] = {
          terminal: l.lectura.terminal, terminalCompleto: l.lectura.terminalCompleto, tipo: n.tipo, mes: n.mes,
          nota: n.nota, fecha_corte: n.fecha_corte, correoMs: l.correoMs
        };
      }
    });
  });
  return Object.keys(mapa).sort().map(function (k) { return mapa[k]; });
}

/** Separa lo que tiene local de lo que no. Si dos terminales dieran el mismo local, queda el del correo mas reciente. */
function asignar(lista, locales) {
  var porLocal = {}, sinLocal = [];
  lista.forEach(function (n) {
    var local = localDeTerminal(n.terminal, locales);
    if (!local) { sinLocal.push(n); return; }
    var clave = local + '|' + n.tipo + '|' + n.mes;
    if (!porLocal[clave] || n.correoMs >= porLocal[clave].correoMs) {
      porLocal[clave] = Object.assign({ local: local }, n);
    }
  });
  return { conLocal: Object.keys(porLocal).sort().map(function (k) { return porLocal[k]; }), sinLocal: sinLocal };
}

function textoMes(v) {
  if (v && typeof v.getFullYear === 'function') return v.getFullYear() + '-' + pad2(v.getMonth() + 1);
  return String(v === null || v === undefined ? '' : v).trim();
}

function tipoDe(v) {
  return (String(v === null || v === undefined ? '' : v).trim().toLowerCase()) || 'final';
}

function filaNota(n, quien, ahora) {
  return [n.mes, n.local, n.nota, quien, ahora, n.tipo, n.fecha_corte];
}

/**
 * Decide que escribir en la hoja Notas. `existentes` son las filas que ya tiene (sin el encabezado, en orden: la
 * primera es la fila 2 de la hoja). Misma regla que "Guardar nota" de la app: la misma nota del mismo mes, local y tipo
 * se REEMPLAZA. Devuelve {updates:[{fila, valores}], appends:[valores], sinCambio, cambios:[...]}.
 *  - Sin cambios (misma nota y misma fecha de corte): no se toca nada.
 *  - Solo cambia la fecha de corte: se anota SIN tocar la hora, para que el bot no avise otra vez lo mismo.
 *  - Si habia una nota cargada a mano y BCP dice otra cosa, manda BCP, pero queda anotado quien la habia cargado.
 */
function plan(existentes, nuevos, ahora) {
  var updates = [], appends = [], cambios = [], sinCambio = 0;
  nuevos.forEach(function (n) {
    var idx = -1;
    for (var i = 0; i < existentes.length; i++) {
      var f = existentes[i];
      if (textoMes(f[0]) === n.mes && String(f[1]).trim() === n.local && tipoDe(f[5]) === n.tipo.toLowerCase()) { idx = i; break; }
    }
    if (idx < 0) {
      appends.push(filaNota(n, CARGADO_POR, ahora));
      cambios.push({ local: n.local, mes: n.mes, tipo: n.tipo, nota: n.nota, fecha_corte: n.fecha_corte, antes: null });
      return;
    }
    var fila = existentes[idx];
    var antes = numero(fila[2]);
    var mismaNota = isFinite(antes) && Math.abs(antes - n.nota) < 0.05;
    var mismaFecha = n.tipo === 'Final' || String(fila[6] === undefined ? '' : fila[6]).trim() === n.fecha_corte;
    if (mismaNota && mismaFecha) { sinCambio++; return; }
    if (mismaNota) {
      var valores = [textoMes(fila[0]), String(fila[1]).trim(), antes, String(fila[3]), String(fila[4]), String(fila[5]), n.fecha_corte];
      updates.push({ fila: idx + 2, valores: valores });
      return;
    }
    var quien = String(fila[3] === undefined ? '' : fila[3]).trim();
    var cargado = quien.indexOf(CARGADO_POR) === 0
      ? CARGADO_POR
      : CARGADO_POR + ' (antes ' + String(fila[2]).trim() + ', cargó ' + (quien || '—') + ')';
    updates.push({ fila: idx + 2, valores: [n.mes, n.local, n.nota, cargado, ahora, n.tipo, n.fecha_corte] });
    cambios.push({ local: n.local, mes: n.mes, tipo: n.tipo, nota: n.nota, fecha_corte: n.fecha_corte, antes: isFinite(antes) ? antes : null });
  });
  return { updates: updates, appends: appends, sinCambio: sinCambio, cambios: cambios };
}

/** Hora de Lima (UTC-5, sin horario de verano) a partir de milisegundos. */
function aLima(ms) {
  var d = new Date(ms - 5 * 3600 * 1000);
  return {
    y: d.getUTCFullYear(), m: d.getUTCMonth() + 1, d: d.getUTCDate(),
    iso: d.toISOString().slice(0, 19)
  };
}

// ---- cuerpo del correo (Gmail lo entrega en partes, en base64)
function decodificar(b64) {
  if (typeof Utilities !== 'undefined') {
    return Utilities.newBlob(Utilities.base64DecodeWebSafe(b64)).getDataAsString('UTF-8');
  }
  return Buffer.from(b64, 'base64url').toString('utf8');
}

var ENTIDADES = { nbsp: ' ', amp: '&', lt: '<', gt: '>', quot: '"', apos: "'", aacute: 'á', eacute: 'é', iacute: 'í', oacute: 'ó', uacute: 'ú', ntilde: 'ñ', Aacute: 'Á', Eacute: 'É', Iacute: 'Í', Oacute: 'Ó', Uacute: 'Ú', Ntilde: 'Ñ' };

function htmlATexto(html) {
  return String(html)
    .replace(/<(br|\/p|\/div|\/li|\/tr)[^>]*>/gi, '\n')
    .replace(/<[^>]+>/g, ' ')
    .replace(/&#(\d+);/g, function (_, n) { return String.fromCharCode(+n); })
    .replace(/&([A-Za-z]+);/g, function (m, e) { return Object.prototype.hasOwnProperty.call(ENTIDADES, e) ? ENTIDADES[e] : m; });
}

/** El texto del correo: la parte text/plain si existe; si no, el HTML pasado a texto. */
function textoDelPayload(payload) {
  var plano = [], html = [];
  (function visitar(p) {
    if (p.body && p.body.data) {
      if (p.mimeType === 'text/plain') plano.push(decodificar(p.body.data));
      else if (p.mimeType === 'text/html') html.push(decodificar(p.body.data));
    }
    (p.parts || []).forEach(visitar);
  })(payload);
  return plano.length ? plano.join('\n') : htmlATexto(html.join('\n'));
}

function encabezado(payload, nombre) {
  var h = (payload.headers || []).filter(function (x) { return String(x.name).toLowerCase() === nombre.toLowerCase(); })[0];
  return h ? String(h.value) : '';
}

/** El correo viene de uno de los REMITENTES (el campo From puede ser 'Rudy Chavez <rudy...@bcp.com.pe>'). */
function remitenteValido(from, remitentes) {
  var m = String(from).match(/<([^>]+)>/);
  var dir = (m ? m[1] : String(from)).trim().toLowerCase();
  return remitentes.some(function (r) { return dir === r.toLowerCase(); });
}

// ====================================================================================================
// Parte de Google (solo corre dentro de Apps Script)
// ====================================================================================================
function cargarNotasDelCorreo() {
  var candado = LockService.getScriptLock();
  if (!candado.tryLock(30000)) { Logger.log('Ya hay otra corrida en marcha.'); return; }
  try {
    var ss = SpreadsheetApp.getActiveSpreadsheet();
    var locales = leerLocales(ss);
    if (!locales.length) throw new Error('No encontré la hoja "' + HOJA_CONFIG + '" con los locales.');

    var leidos = [];
    buscarMensajes().forEach(function (m) {
      leerCorreos(m.cuerpo, aLima(m.fechaMs)).forEach(function (lectura) {
        leidos.push({ correoMs: m.fechaMs, lectura: lectura });
      });
    });
    var asignadas = asignar(reunir(leidos), locales);
    var ahora = aLima(Date.now()).iso;

    var hojaNotas = hojaConEncabezado(ss, HOJA_NOTAS, COLUMNAS_NOTAS);
    var p = plan(leerFilas(hojaNotas, COLUMNAS_NOTAS.length), asignadas.conLocal, ahora);
    escribirNotas(hojaNotas, p);

    var nuevasSinLocal = registrarSinLocal(ss, asignadas.sinLocal, ahora);
    Logger.log('Correos de notas leidos: ' + leidos.length + '. Notas nuevas: ' + p.appends.length +
      '. Actualizadas: ' + p.updates.length + '. Sin cambios: ' + p.sinCambio +
      '. Terminales sin local: ' + nuevasSinLocal + '.');
  } finally {
    candado.releaseLock();
  }
}

/** Se corre UNA vez a mano: deja la carga programada cada 6 horas. */
function instalarDisparador() {
  ScriptApp.getProjectTriggers().forEach(function (t) {
    if (t.getHandlerFunction() === 'cargarNotasDelCorreo') ScriptApp.deleteTrigger(t);
  });
  ScriptApp.newTrigger('cargarNotasDelCorreo').timeBased().everyHours(6).create();
  Logger.log('Listo: las notas se cargarán solas cada 6 horas.');
}

function leerLocales(ss) {
  var hoja = ss.getSheetByName(HOJA_CONFIG);
  if (!hoja || hoja.getLastRow() < 2) return [];
  return hoja.getRange(2, 1, hoja.getLastRow() - 1, 1).getValues()
    .map(function (f) { return String(f[0]).trim(); })
    .filter(function (l) { return l; });
}

function hojaConEncabezado(ss, nombre, columnas) {
  var hoja = ss.getSheetByName(nombre);
  if (!hoja) {
    hoja = ss.insertSheet(nombre);
    hoja.getRange(1, 1, 1, columnas.length).setValues([columnas]);
  }
  return hoja;
}

function leerFilas(hoja, ancho) {
  var ultima = hoja.getLastRow();
  return ultima < 2 ? [] : hoja.getRange(2, 1, ultima - 1, ancho).getValues();
}

var FORMATO_FILA_NOTAS = ['@', '@', '0.0##', '@', '@', '@', '@']; // texto para que Sheets no convierta "2026-11" ni "26/11" en fechas

function escribirNotas(hoja, p) {
  p.updates.forEach(function (u) {
    var rango = hoja.getRange(u.fila, 1, 1, COLUMNAS_NOTAS.length);
    rango.setNumberFormats([FORMATO_FILA_NOTAS]);
    rango.setValues([u.valores]);
  });
  if (p.appends.length) {
    var rango = hoja.getRange(hoja.getLastRow() + 1, 1, p.appends.length, COLUMNAS_NOTAS.length);
    rango.setNumberFormats(p.appends.map(function () { return FORMATO_FILA_NOTAS; }));
    rango.setValues(p.appends);
  }
}

/** Los terminales que no coinciden con ningun local quedan en la hoja NotasSinLocal (una sola vez cada uno). */
function registrarSinLocal(ss, sinLocal, ahora) {
  if (!sinLocal.length) return 0;
  var hoja = hojaConEncabezado(ss, HOJA_SIN_LOCAL, COLUMNAS_SIN_LOCAL);
  var ya = {};
  leerFilas(hoja, COLUMNAS_SIN_LOCAL.length).forEach(function (f) { ya[[f[1], f[2], f[3], f[4]].join('|')] = true; });
  var nuevas = sinLocal
    .filter(function (n) { return !ya[[n.terminalCompleto, n.mes, n.tipo, n.nota].join('|')]; })
    .map(function (n) { return [ahora, n.terminalCompleto, n.mes, n.tipo, n.nota, n.fecha_corte]; });
  if (nuevas.length) {
    var rango = hoja.getRange(hoja.getLastRow() + 1, 1, nuevas.length, COLUMNAS_SIN_LOCAL.length);
    rango.setNumberFormats(nuevas.map(function () { return ['@', '@', '@', '@', '0.0##', '@']; }));
    rango.setValues(nuevas);
  }
  return nuevas.length;
}

/** Los correos de los REMITENTES de los ultimos DIAS_ATRAS dias, con su texto. Usa la API de Gmail con permiso de solo lectura. */
function buscarMensajes() {
  var q = 'from:(' + REMITENTES.join(' OR ') + ') newer_than:' + DIAS_ATRAS + 'd (NPS OR Satisfacción OR Satisfaccion)';
  var base = 'https://gmail.googleapis.com/gmail/v1/users/me/messages';
  var ids = [], pagina = '';
  do {
    var lista = gmail(base + '?maxResults=100&q=' + encodeURIComponent(q) + (pagina ? '&pageToken=' + pagina : ''));
    (lista.messages || []).forEach(function (m) { ids.push(m.id); });
    pagina = lista.nextPageToken || '';
  } while (pagina && ids.length < 500);

  var salida = [];
  ids.forEach(function (id) {
    var m = gmail(base + '/' + id + '?format=full');
    if (!remitenteValido(encabezado(m.payload, 'From'), REMITENTES)) return;
    salida.push({ fechaMs: Number(m.internalDate), cuerpo: textoDelPayload(m.payload) });
  });
  return salida;
}

function gmail(url) {
  var r = UrlFetchApp.fetch(url, { headers: { Authorization: 'Bearer ' + ScriptApp.getOAuthToken() }, muteHttpExceptions: true });
  if (r.getResponseCode() !== 200) {
    var detalle = '';
    try { detalle = String(JSON.parse(r.getContentText()).error.message || ''); } catch (e) { /* sin detalle */ }
    throw new Error('Gmail respondió ' + r.getResponseCode() + (detalle ? ': ' + detalle.slice(0, 300) : '') +
      ' (si dice que la API está desactivada: en Servicios, + , Gmail API, Añadir).');
  }
  return JSON.parse(r.getContentText());
}

// Para las pruebas con Node (en Apps Script no existe `module` y esta linea no hace nada).
if (typeof module !== 'undefined' && module.exports) {
  module.exports = {
    truncar1: truncar1, mesDeNombre: mesDeNombre, fechaDeCorte: fechaDeCorte, leerCorreo: leerCorreo, leerCorreos: leerCorreos,
    localDeTerminal: localDeTerminal, reunir: reunir, asignar: asignar, plan: plan, aLima: aLima,
    htmlATexto: htmlATexto, textoDelPayload: textoDelPayload, remitenteValido: remitenteValido, encabezado: encabezado,
    CARGADO_POR: CARGADO_POR
  };
}
