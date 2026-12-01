// Corre apps_script/notas_nps_correo.js COMPLETO contra un Google de mentira (Gmail por API REST, hojas de calculo y
// servicios de Apps Script simulados en memoria). Lo usa tests/test_notas_correo.py: recibe el escenario por stdin (JSON)
// y escribe el resultado por stdout (JSON).
//
// Escenario: { locales:[...], notas: [[...]]|null (null = la hoja Notas no existe), sinLocal: [[...]]|null,
//              mensajes:[{id, from, internalDate, cuerpo, html?}], corridas: n, accesoDenegado?: bool }
const fs = require('fs');
const vm = require('vm');
const path = require('path');

const escenario = JSON.parse(fs.readFileSync(0, 'utf8'));
const fuente = fs.readFileSync(path.join(__dirname, '..', 'apps_script', 'notas_nps_correo.js'), 'utf8');

class Rango {
  constructor(hoja, fila, col, nf, nc) { Object.assign(this, { hoja, fila, col, nf, nc }); }
  getValues() {
    const out = [];
    for (let i = 0; i < this.nf; i++) {
      const f = [];
      for (let j = 0; j < this.nc; j++) f.push(this.hoja.celda(this.fila + i, this.col + j));
      out.push(f);
    }
    return out;
  }
  setNumberFormats(f) {
    for (let i = 0; i < this.nf; i++) for (let j = 0; j < this.nc; j++) this.hoja.formatos[(this.fila + i) + ',' + (this.col + j)] = f[i][j];
  }
  setValues(v) {
    for (let i = 0; i < this.nf; i++) for (let j = 0; j < this.nc; j++) {
      const r = this.fila + i, c = this.col + j;
      let valor = v[i][j];
      // Sheets "inteligente": sin formato de texto, convierte "2026-11" y "26/11" en fechas (el problema real que evitamos)
      if ((this.hoja.formatos[r + ',' + c] || 'General') !== '@' && typeof valor === 'string' && /^(\d{4}-\d{2}|\d{2}\/\d{2})$/.test(valor)) {
        valor = new Date(2000, 0, 1);
      }
      this.hoja.filas[r - 1] = this.hoja.filas[r - 1] || [];
      this.hoja.filas[r - 1][c - 1] = valor;
    }
  }
}

class Hoja {
  constructor(nombre, filas) { this.nombre = nombre; this.filas = filas.map(f => f.slice()); this.formatos = {}; }
  celda(r, c) { const f = this.filas[r - 1]; return f && f[c - 1] !== undefined ? f[c - 1] : ''; }
  getLastRow() { return this.filas.length; }
  getRange(fila, col, nf, nc) { return new Rango(this, fila, col || 1, nf || 1, nc || 1); }
}

const hojas = {};
const pedidos = [];
if (escenario.notas !== null) hojas.Notas = new Hoja('Notas', [['mes', 'local', 'nota', 'cargado_por', 'timestamp', 'tipo', 'fecha_corte']].concat(escenario.notas));
if (escenario.sinLocal) hojas.NotasSinLocal = new Hoja('NotasSinLocal', [['timestamp', 'terminal', 'mes', 'tipo', 'nota', 'fecha_corte']].concat(escenario.sinLocal));
hojas.Config = new Hoja('Config', [['local', 'fondo_minimo']].concat(escenario.locales.map(l => [l, 5000])));

const ss = {
  getSheetByName: n => hojas[n] || null,
  insertSheet: n => (hojas[n] = new Hoja(n, [])),
};
const mensajes = escenario.mensajes;
const b64 = t => Buffer.from(t, 'utf8').toString('base64url');
const logs = [];
const sandbox = {
  console,
  SpreadsheetApp: { getActiveSpreadsheet: () => ss },
  LockService: { getScriptLock: () => ({ tryLock: () => true, releaseLock: () => {} }) },
  Logger: { log: t => logs.push(t) },
  ScriptApp: {
    getOAuthToken: () => 'TOKEN-FALSO',
    getProjectTriggers: () => [],
    newTrigger: nombre => ({ timeBased: () => ({ everyHours: h => ({ create: () => logs.push('trigger ' + nombre + ' cada ' + h + ' h') }) }) }),
  },
  Utilities: {
    base64DecodeWebSafe: s => Buffer.from(s, 'base64url'),
    newBlob: bytes => ({ getDataAsString: () => Buffer.from(bytes).toString('utf8') }),
  },
  UrlFetchApp: {
    fetch: (url, opts) => {
      pedidos.push({ url, auth: opts && opts.headers && opts.headers.Authorization });
      const resp = (codigo, cuerpo) => ({ getResponseCode: () => codigo, getContentText: () => JSON.stringify(cuerpo) });
      if (escenario.accesoDenegado) return resp(403, { error: { message: 'Gmail API has not been used in project 123 before or it is disabled.' } });
      if (url.includes('/messages?')) return resp(200, { messages: mensajes.map(m => ({ id: m.id })) });
      const id = url.split('/messages/')[1].split('?')[0];
      const m = mensajes.find(x => x.id === id);
      const partes = m.html ? [{ mimeType: 'text/html', body: { data: b64(m.html) } }] : [{ mimeType: 'text/plain', body: { data: b64(m.cuerpo) } }, { mimeType: 'image/png', body: { attachmentId: 'x' } }];
      return resp(200, {
        id, internalDate: String(m.internalDate),
        payload: { mimeType: 'multipart/mixed', headers: [{ name: 'From', value: m.from }, { name: 'Subject', value: 'Satisfacción cliente NPS' }], parts: [{ mimeType: 'multipart/alternative', parts: partes }] },
      });
    },
  },
};
vm.createContext(sandbox);
vm.runInContext(fuente, sandbox);
if (escenario.remitentes) sandbox.REMITENTES = escenario.remitentes; // como cuando el dueno agrega una direccion al script

let error = null;
try {
  for (let i = 0; i < (escenario.corridas || 1); i++) sandbox.cargarNotasDelCorreo();
  if (escenario.instalar) sandbox.instalarDisparador();
} catch (e) { error = String(e.message || e); }

const ver = h => (h ? h.filas.map(f => f.map(v => (v instanceof Date ? 'FECHA' : v))) : null);
console.log(JSON.stringify({
  error,
  notas: ver(hojas.Notas), sinLocal: ver(hojas.NotasSinLocal), formatosNotas: hojas.Notas ? hojas.Notas.formatos : null,
  logs, pedidos: pedidos.length, autorizacionEnTodos: pedidos.every(p => p.auth === 'Bearer TOKEN-FALSO'),
  consulta: pedidos.length ? decodeURIComponent(pedidos[0].url) : null,
}));
