'use strict';
/* Frag den Boss – Oberfläche. Kein Framework, keine externen Dateien. */

// ---------- Helfer ----------

const $ = (sel, root = document) => root.querySelector(sel);
const SVGNS = 'http://www.w3.org/2000/svg';

function build(el, attrs, children) {
  for (const [k, v] of Object.entries(attrs || {})) {
    if (v == null || v === false) continue;
    if (k === 'class') el.setAttribute('class', v);
    else if (k.startsWith('on')) el.addEventListener(k.slice(2), v);
    else if (k === 'value' && 'value' in el) el.value = v;
    else if (k === 'checked') el.checked = true;
    else el.setAttribute(k, v === true ? '' : v);
  }
  for (const c of children.flat(Infinity)) {
    if (c == null || c === false || c === '') continue;
    el.append(c instanceof Node ? c : String(c));
  }
  return el;
}
const h = (tag, attrs, ...children) => build(document.createElement(tag), attrs, children);
const s = (tag, attrs, ...children) => build(document.createElementNS(SVGNS, tag), attrs, children);
/** Wie replaceChildren, aber leere Werte (null, false) werden übersprungen statt als Text eingefügt. */
const fill = (el, ...children) => el.replaceChildren(...children.flat(Infinity).filter((c) => c != null && c !== false && c !== ''));

const fmt = (n, digits = 2) =>
  Number(n).toLocaleString('de-DE', { minimumFractionDigits: digits, maximumFractionDigits: digits });
const secs = (t) => fmt(t, t < 10 ? 1 : 0) + ' s';
const quote = (t) => `„${t}“`;
const clone = (o) => JSON.parse(JSON.stringify(o));
const thr = () => state.status?.schwellen ?? { antwort: 0.58, rueckfrage: 0.45 };
const zoneOf = (r) => (r >= thr().antwort ? 'antwort' : r >= thr().rueckfrage ? 'rueckfrage' : 'nichts');
const zdot = (zone) => h('span', { class: `zdot z-${zone}` });
const ZONE = { antwort: 'antworten', rueckfrage: 'nachfragen', nichts: 'notieren' };
const MODE = { aehnlichkeit: 'Kosinus-Ähnlichkeit', lokal: 'Cross-Encoder', llm: 'LLM-Bewertung' };
const OUTCOME = {
  antwort: { zone: 'antwort', label: 'aus deinem Wissen', short: 'Antwort' },
  rueckfrage: { zone: 'rueckfrage', label: 'Rückfrage', short: 'Rückfrage' },
  notiert: { zone: 'notiert', label: 'notiert für den Chef', short: 'notiert' },
};
const spinner = () => h('span', { class: 'spinner' });
const wait = (text) => h('div', { class: 'inline-wait' }, spinner(), text);
const kindTag = (art) => h('span', { class: 'kind' }, art === 'faq' ? 'FAQ' : 'Dok');
const today = () => new Date().toLocaleDateString('de-DE');

async function errorText(res) {
  try {
    const j = await res.json();
    return typeof j.detail === 'string' ? j.detail : JSON.stringify(j.detail);
  } catch {
    return `${res.status} ${res.statusText}`;
  }
}

async function api(path, { method = 'GET', body } = {}) {
  const res = await fetch(path, {
    method,
    headers: body ? { 'Content-Type': 'application/json' } : {},
    body: body && JSON.stringify(body),
  });
  if (!res.ok) throw new Error(await errorText(res));
  return res.json();
}

/** Antwort als JSON-Zeilen lesen: Zwischenschritte gehen an onEvent, die "fertig"-Zeile ist das Ergebnis. */
async function streamApi(path, { method = 'POST', body, onEvent } = {}) {
  const res = await fetch(path, {
    method,
    headers: body ? { 'Content-Type': 'application/json' } : {},
    body: body && JSON.stringify(body),
  });
  if (!res.ok) throw new Error(await errorText(res));
  const reader = res.body.getReader();
  const decoder = new TextDecoder();
  let buffer = '';
  let result = null;
  for (;;) {
    const { value, done } = await reader.read();
    if (done) break;
    buffer += decoder.decode(value, { stream: true });
    let i;
    while ((i = buffer.indexOf('\n')) >= 0) {
      const line = buffer.slice(0, i);
      buffer = buffer.slice(i + 1);
      if (!line.trim()) continue;
      const event = JSON.parse(line);
      if (event.typ === 'fehler') throw new Error(event.meldung);
      if (event.typ === 'fertig') result = event;
      else onEvent?.(event);
    }
  }
  if (!result) throw new Error('Verbindung zum Server abgebrochen.');
  return result;
}

// ---------- Tooltip ----------

const tip = $('#tooltip');
function showTip(content, e) {
  fill(tip, content);
  tip.hidden = false;
  moveTip(e);
}
function moveTip(e) {
  const pad = 14;
  const r = tip.getBoundingClientRect();
  let x = e.clientX + pad;
  let y = e.clientY + pad;
  if (x + r.width > innerWidth - 8) x = e.clientX - r.width - pad;
  if (y + r.height > innerHeight - 8) y = e.clientY - r.height - pad;
  tip.style.left = `${x}px`;
  tip.style.top = `${y}px`;
}
const hideTip = () => (tip.hidden = true);
function withTip(el, content) {
  el.addEventListener('mouseenter', (e) => showTip(content(), e));
  el.addEventListener('mousemove', moveTip);
  el.addEventListener('mouseleave', hideTip);
  return el;
}
const ttRow = (label, value) => h('div', { class: 'tt-row' }, label, h('b', {}, value));

// ---------- Zustand ----------

const state = {
  status: null,
  sessionId: crypto.randomUUID(),
  messages: [], // {rolle: 'du'|'boss', text, trace, pending, phase, statusText, stream, quellen, ergebnis, wartet, fehler}
  selected: null, // Boss-Nachricht, deren Ablauf rechts gezeigt wird
  busy: false,
  tab: 'faq',
  kb: null,
  kbEditing: null,
  kbOpenVariants: new Set(),
  sources: null,
  openFiles: new Set(),
  fileLists: {},
  settings: null, // {werte, anbieter, reranker, reranker_modelle, standard}
  form: null, // bearbeitete Kopie der Einstellungen
  formKeys: {}, // neu eingegebene API-Keys ("" = löschen)
  map: null,
  mapQuery: '',
  mapHover: null,
  mapPinned: null,
  mapGeom: null,
  browserPath: '',
};
const infoOn = () => Boolean(state.status?.info_ansicht);

// ---------- Status (Seitenleiste) ----------

async function refreshStatus() {
  const box = $('#status');
  try {
    state.status = await api('/api/status');
  } catch {
    fill(box, h('div', { class: 'row' }, h('span', { class: 'zdot dot-bad' }), 'Server nicht erreichbar'));
    return;
  }
  const st = state.status;
  const where = (x) => h('span', { class: `status-badge ${x.lokal ? 'local' : 'extern'}` }, x.lokal ? 'lokal' : 'extern');
  const row = (ok, title, ...text) => h('div', { class: 'row', title }, h('span', { class: `zdot ${ok ? 'dot-ok' : 'dot-bad'}` }), ...text);
  const rer = { aus: 'ohne Reranker', lokal: 'Cross-Encoder', llm: 'LLM-Reranking' }[st.reranker.art];
  fill(box,
    row(st.llm.erreichbar, `Sprachmodell über ${st.llm.anbieter}`, h('span', { class: 'grow' }, st.llm.label), where(st.llm)),
    row(st.embedding.erreichbar, `Embeddings über ${st.embedding.anbieter}`, h('span', { class: 'grow' }, st.embedding.label), where(st.embedding)),
    row(st.reranker.bereit, st.reranker.bereit ? 'Suche' : 'Reranker-Modell noch nicht heruntergeladen', `${st.hybrid ? 'Hybrid' : 'Vektor'} · ${rer}`),
    row(st.index.eingelesen && st.index.aktuell, st.index.grund || 'Index',
      st.index.eingelesen ? `${st.index.vektoren ?? 0} Vektoren${st.index.aktuell ? '' : ' · nicht aktuell'}` : 'nicht eingelesen'),
  );
  $('#nav-wissen').hidden = st.index.aktuell;
  const badge = $('#nav-offen');
  badge.textContent = st.offene_fragen;
  badge.hidden = !st.offene_fragen;
  $('#view-chat').classList.toggle('info-off', !infoOn());
  const extern = [...new Set([st.llm, st.embedding].filter((x) => !x.lokal).map((x) => x.anbieter))];
  $('#chat-sub').textContent = extern.length
    ? `Antworten kommen nur aus deinem Wissen. Fragen und gefundene Textstellen gehen an ${extern.join(' und ')}.`
    : 'Antworten kommen nur aus deinem Wissen. Alles läuft auf diesem Rechner.';
}

// ---------- Hintergrund-Aufgaben mit Fortschritt (Einlesen, Upload, Modell laden) ----------

let toastTimer = null;
function toastStart(title) {
  const toast = $('#toast');
  clearTimeout(toastTimer);
  toast.classList.remove('error');
  toast.onclick = null;
  const head = h('div', { class: 'toast-head' }, spinner(), title);
  const log = h('div', { class: 'log' });
  fill(toast, head, log);
  toast.hidden = false;
  return {
    log: (text) => { log.append(text + '\n'); log.scrollTop = log.scrollHeight; },
    done: (text, extra) => {
      fill(head, zdot('antwort'), text);
      if (extra) toast.append(extra);
      else toastTimer = setTimeout(() => (toast.hidden = true), 4000);
    },
    fail: (message) => {
      toast.classList.add('error');
      fill(head, zdot('fehler'), 'Das hat nicht geklappt (klicken zum Schließen)');
      log.append(message);
      toast.onclick = () => (toast.hidden = true);
    },
  };
}

const ingestSummary = (r) =>
  `Eingelesen: ${r.eintraege} Einträge, ${r.abschnitte} Abschnitte, ${r.vektoren} Vektoren` +
  (r.neu || r.entfernt ? ` (${r.neu} neu, ${r.entfernt} entfernt)` : ' (keine Änderungen)');

async function runTask(path, { method = 'POST', body, title = 'Wissen wird eingelesen …', summary = ingestSummary } = {}) {
  const t = toastStart(title);
  try {
    const res = await streamApi(path, { method, body, onEvent: (ev) => ev.text && t.log(ev.text) });
    t.done(summary(res));
    state.map = null; // Karte beim nächsten Öffnen neu berechnen
    return res;
  } catch (e) {
    t.fail(e.message);
    throw e;
  } finally {
    await refreshStatus();
  }
}

// ---------- Relevanz-Diagramm ----------

/**
 * Eine Zeile pro Treffer, der Punkt sitzt bei der Relevanz (0–1, höher = passender).
 * Mit zones: dahinter die drei Bereiche notieren, nachfragen, antworten.
 */
function plotRows(rows, { axis = true, legend = true, zones = true, className = '' } = {}) {
  const t = thr();
  const pos = (v) => `${Math.min(Math.max(v, 0), 1) * 100}%`;
  const bands = () => zones
    ? [
        h('div', { class: 'dband b-nichts', style: `left:0;width:${pos(t.rueckfrage)}` }),
        h('div', { class: 'dband b-rueckfrage', style: `left:${pos(t.rueckfrage)};width:${(t.antwort - t.rueckfrage) * 100}%` }),
        h('div', { class: 'dband b-antwort', style: `left:${pos(t.antwort)};right:0` }),
        h('div', { class: 'dthresh', style: `left:${pos(t.rueckfrage)}` }),
        h('div', { class: 'dthresh', style: `left:${pos(t.antwort)}` }),
      ]
    : [h('div', { class: 'dband b-nichts', style: 'left:0;right:0' })];
  const wrap = h('div', { class: `dplot ${className}` });
  for (const r of rows) {
    const zone = zones ? zoneOf(r.value) : 'neutral';
    const row = h(
      'div',
      { class: `dplot-row hit${r.top ? ' top' : ''}` },
      h('div', { class: 'dplot-label' }, r.prefix, r.art ? [kindTag(r.art), ' '] : null, r.label),
      h('div', { class: 'dtrack' }, bands(), h('span', { class: `ddot z-${zone}`, style: `left:${pos(r.value)}` })),
      h('div', { class: 'dplot-val num' }, fmt(r.value)),
    );
    withTip(row, () => [
      h('strong', {}, r.label),
      ...(r.tips ?? []),
      zones ? ttRow('Bereich', ZONE[zone]) : null,
    ]);
    wrap.append(row);
  }
  if (axis) {
    const special = zones ? [t.rueckfrage, t.antwort] : [];
    const ticks = [0, 0.2, 0.4, 0.6, 0.8, 1].filter((v) => special.every((x) => Math.abs(x - v) > 0.07));
    wrap.append(h('div', { class: 'dplot-row dplot-axis' },
      h('div', { class: 'dplot-label small' }, zones ? 'Relevanz' : 'Ähnlichkeit'),
      h('div', { class: 'dtrack' },
        [...ticks, ...special].map((v) => h('span', { class: `dtick num${special.includes(v) ? ' thr' : ''}`, style: `left:${pos(v)}` }, fmt(v, special.includes(v) ? 2 : 1)))),
      h('div')));
  }
  if (legend && zones) {
    wrap.append(h('div', { class: 'dplot-foot' }, h('div', { class: 'legend-inline' },
      h('span', {}, zdot('nichts'), `unter ${fmt(t.rueckfrage)} notieren`),
      h('span', {}, zdot('rueckfrage'), `ab ${fmt(t.rueckfrage)} nachfragen`),
      h('span', {}, zdot('antwort'), `ab ${fmt(t.antwort)} antworten`))));
  }
  return wrap;
}

function viaText(hit) {
  if (hit.art === 'dok') return 'Dokument-Abschnitt';
  return hit.vektor === 'variante' ? `über die Variante ${quote(hit.via)}` : 'über den Originaleintrag';
}

function hitTips(hit, multi) {
  const excerpt = hit.text.replace(/^[^\n]*\n/, '');
  return [
    ttRow('Kosinus-Ähnlichkeit', fmt(hit.aehnlichkeit, 3)),
    hit.vektor_rang ? ttRow('Rang Vektorsuche', `#${hit.vektor_rang}`) : null,
    hit.bm25_rang ? ttRow('Rang Stichwortsuche', `#${hit.bm25_rang}`) : ttRow('Stichwortsuche', 'kein Treffer'),
    hit.rrf ? ttRow('RRF-Wert', fmt(hit.rrf, 4)) : null,
    hit.rerank != null ? ttRow('Reranker', fmt(hit.rerank, 3)) : null,
    hit.logit != null ? ttRow('Logit', fmt(hit.logit, 2)) : null,
    hit.rerank_frage ? h('div', {}, `Bester Reranker-Wert mit ${quote(hit.rerank_frage)}`) : null,
    h('div', { class: 'tt-quote' },
      hit.art === 'faq' ? `Gefunden ${viaText(hit)}` : excerpt.slice(0, 220) + (excerpt.length > 220 ? ' …' : ''),
      multi && hit.suchtext ? h('div', {}, `mit dem Suchtext ${quote(hit.suchtext)}`) : null),
  ];
}

function hitPlot(step, { key, zones, ranking = false }) {
  const limit = 6;
  const list = step.kandidaten;
  const shown = step._alle ? list : list.slice(0, limit);
  const multi = (step.suchtexte?.length ?? 1) > 1;
  const topK = state.status?.top_k ?? 4;
  const rows = shown.map((hit, i) => {
    const moved = ranking && hit.vorher ? hit.vorher - (i + 1) : 0;
    return {
      label: hit.titel,
      art: hit.art,
      value: hit[key],
      top: i < topK,
      prefix: moved ? h('span', { class: 'kind', title: `vorher Platz ${hit.vorher}` }, moved > 0 ? `↑${moved}` : `↓${-moved}`, ' ') : null,
      tips: hitTips(hit, multi),
    };
  });
  const box = h('div', {}, plotRows(rows, { zones }));
  box.append(h('div', { class: 'dplot-foot' },
    h('span', {}, `Fett: die ${topK} Treffer, die als Kontext ans Sprachmodell gehen`),
    list.length > limit
      ? h('button', { class: 'linkbtn', type: 'button', onclick: () => { step._alle = !step._alle; box.replaceWith(hitPlot(step, { key, zones, ranking })); } },
          step._alle ? 'weniger anzeigen' : `alle ${list.length} Kandidaten`)
      : null));
  return box;
}

// ---------- Chat ----------

function outcome(m) {
  if (m.ergebnis) return m.ergebnis;
  let out = null;
  for (const st of m.trace) {
    if (st.schritt === 'llm_antwort' && st.verwertbar) out = 'antwort';
    if (st.schritt === 'rueckfrage') out = 'rueckfrage';
    if (st.schritt === 'notiert') out = 'notiert';
  }
  return out;
}

const EXAMPLES = [
  'darf ich die kunden eigentlich duzen?',
  'Muss ich dich anrufen, wenn ein Kunde abspringen will?',
  'Wie läuft das mit Urlaub?',
  'Gibt es bei uns Firmenwagen?',
];

function renderMessages({ scroll = true } = {}) {
  const box = $('#messages');
  const keep = box.scrollTop;
  if (!state.messages.length) {
    fill(box, h('div', { class: 'examples' },
      h('p', {}, 'Probier zum Beispiel:'),
      h('div', { class: 'chips' }, EXAMPLES.map((q) => h('button', { class: 'chip', type: 'button', onclick: () => send(q) }, q)))));
  } else {
    fill(box, state.messages.map(renderMessage));
  }
  box.scrollTop = scroll ? box.scrollHeight : keep;
  const last = state.messages[state.messages.length - 1];
  $('#quick').hidden = !(last && last.rolle === 'boss' && last.wartet && !state.busy);
}

/** Antworttext mit [1], [2] als klickbaren Verweisen auf die Quellen. */
function answerText(m) {
  const numbers = new Set((m.quellen ?? []).map((q) => q.nr));
  const parts = m.text.split(/(\[\d+\])/);
  const out = [];
  parts.forEach((part, i) => {
    const n = Number(part.match(/^\[(\d+)\]$/)?.[1]);
    if (!n || !numbers.has(n)) return out.push(part);
    const cite = h('span', { class: 'cite', title: 'Quelle anzeigen', onclick: (e) => { e.stopPropagation(); toggleSource(m, n); } }, n);
    // Satzzeichen direkt dahinter bleibt in derselben Zeile wie die Quellennummer
    const punct = parts[i + 1]?.match(/^[.,;:!?)]+/)?.[0] ?? '';
    if (punct) parts[i + 1] = parts[i + 1].slice(punct.length);
    out.push(h('span', { class: 'nowrap' }, cite, punct));
  });
  return h('div', { class: 'msg-text' }, out);
}

function toggleSource(m, n) {
  m.openSource = m.openSource === n ? null : n;
  if (m.rerender) m.rerender(); // Nachrichten aus dem Tab „Sprache“ zeichnen sich selbst neu
  else renderMessages({ scroll: false });
}

function sourceWhere(q) {
  if (q.art === 'faq') return 'Wissensbasis';
  return q.seite ? `${q.pfad} · S. ${q.seite}` : q.pfad;
}

function renderMessage(m) {
  if (m.rolle === 'du') return h('div', { class: 'msg du' }, m.text);
  const selected = infoOn() && state.selected === m ? ' selected' : '';
  const select = () => {
    if (m.rerender || !infoOn() || state.selected === m) return;
    state.selected = m;
    renderMessages({ scroll: false });
    renderInspector();
  };
  if (m.pending) {
    m.el = h('div', { class: `msg boss${m.stream ? '' : ' pending'}${selected}`, onclick: select },
      m.stream ? h('div', { class: 'msg-text' }, m.stream, h('span', { class: 'caret' })) : [spinner(), m.statusText || 'denkt nach …']);
    return m.el;
  }
  if (m.fehler) return h('div', { class: `msg boss error${selected}`, onclick: select }, `Fehler: ${m.fehler}`);
  const out = OUTCOME[outcome(m)];
  const understood = m.trace.find((st) => st.schritt === 'folgefrage' && st.frage !== st.nachricht);
  const open = (m.quellen ?? []).find((q) => q.nr === m.openSource);
  return h('div', { class: `msg boss${selected}`, onclick: select },
    answerText(m),
    m.quellen?.length
      ? h('div', { class: 'sources' }, m.quellen.map((q) =>
          h('button', { type: 'button', class: `source-chip${m.openSource === q.nr ? ' open' : ''}`, title: sourceWhere(q),
            onclick: (e) => { e.stopPropagation(); toggleSource(m, q.nr); } },
            h('span', { class: 'n' }, q.nr), kindTag(q.art), h('span', { class: 't' }, q.titel))))
      : null,
    open ? h('div', { class: 'excerpt' }, h('b', {}, open.titel), open.text.replace(/^[^\n]*\n/, '')) : null,
    h('div', { class: 'msg-meta' },
      out && h('span', { class: 'pill' }, zdot(out.zone), out.label),
      understood && h('span', { class: 'understood' }, `verstanden als ${quote(understood.frage)}`),
      m.zeit ? h('span', { class: 'num' }, secs(m.zeit)) : null),
  );
}

/** Während des Streamens nur die wartende Sprechblase neu zeichnen, nicht den ganzen Verlauf. */
function renderPending(m) {
  const box = $('#messages');
  const nearBottom = box.scrollHeight - box.scrollTop - box.clientHeight < 80;
  const old = m.el;
  if (!old || !old.isConnected) return renderMessages();
  old.replaceWith(renderMessage(m));
  if (nearBottom) box.scrollTop = box.scrollHeight;
}

async function send(text) {
  text = text.trim();
  if (state.busy || !text) return;
  state.busy = true;
  $('#chat-input').value = '';
  state.messages.push({ rolle: 'du', text });
  const msg = { rolle: 'boss', pending: true, trace: [], statusText: 'denkt nach …', phase: null, stream: '' };
  state.messages.push(msg);
  state.selected = msg;
  renderMessages();
  renderInspector();
  try {
    const res = await streamApi('/api/chat', {
      body: { sitzung: state.sessionId, text },
      onEvent: (ev) => {
        if (ev.schritt === 'status') {
          msg.statusText = ev.text;
          msg.phase = ev.phase;
        } else if (ev.schritt === 'token') {
          msg.stream += ev.text;
          renderPending(msg);
          return; // Tokens ändern nur die Sprechblase
        } else if (ev.schritt === 'token_reset') {
          msg.stream = '';
        } else {
          msg.trace.push(ev);
        }
        renderPending(msg);
        if (state.selected === msg) renderInspector();
      },
    });
    Object.assign(msg, {
      pending: false, text: res.antwort, frage: res.frage, ergebnis: res.ergebnis, quellen: res.quellen,
      wartet: res.wartet_auf_ja_nein, zeit: res.t,
    });
  } catch (e) {
    Object.assign(msg, { pending: false, fehler: e.message });
  }
  state.busy = false;
  renderMessages();
  if (state.selected === msg) renderInspector();
  refreshStatus();
  $('#chat-input').focus();
}

// ---------- Info-Ansicht: was im Hintergrund passiert ----------

const RA = { ja: 'bestätigt', nein: 'verneint', korrektur: 'korrigiert', neue_frage: 'neue Frage' };

function flowStrip(m) {
  const t = m.trace;
  const find = (k) => t.find((st) => st.schritt === k);
  const ra = find('rueckfrage_antwort');
  const fq = find('folgefrage');
  const searches = t.filter((st) => st.schritt === 'suche');
  const rk = find('ranking');
  const rw = find('umformulierung');
  const dec = t.filter((st) => st.schritt === 'entscheidung').pop();
  const llm = t.filter((st) => st.schritt === 'llm_antwort').pop();
  const outKey = outcome(m);
  const outStep = [...t].reverse().find((st) => ['notiert', 'rueckfrage', 'llm_antwort'].includes(st.schritt));
  const rerankMode = state.status?.reranker.art ?? 'aus';
  const nodes = [
    ra && { key: 'eingang', label: 'Rückfrage', sub: RA[ra.antwort], step: ra },
    { key: 'kontext', label: 'Folgefrage', sub: fq ? (fq.frage !== fq.nachricht ? 'umgeschrieben' : 'unverändert') : 'übersprungen', step: fq },
    { key: 'suchen', label: 'Suche', sub: searches.length ? `${searches.length}× ${searches[0].hybrid ? 'hybrid' : 'Vektor'}` : 'übersprungen', step: searches[0] },
    { key: 'ranken', label: 'Ranking', sub: rk ? (rk.art === 'lokal' ? 'Cross-Encoder' : 'LLM') : rerankMode === 'aus' ? 'aus' : 'übersprungen', step: rk },
    { key: 'umformulieren', label: 'Umformulieren', sub: rw ? `${rw.varianten.length} Varianten` : 'nicht nötig', step: rw },
    { key: 'bewerten', label: 'Entscheidung', sub: dec ? [zdot(dec.zone), h('span', { class: 'num' }, fmt(dec.relevanz))] : 'übersprungen', step: dec },
    { key: 'antworten', label: 'LLM', sub: llm ? (llm.verwertbar ? 'antwortet' : 'nichts gefunden') : 'nicht gefragt', step: llm },
    { key: 'ergebnis', label: 'Ergebnis', sub: outKey ? [zdot(OUTCOME[outKey].zone), OUTCOME[outKey].short] : '…', step: outKey && outStep },
  ].filter(Boolean);

  const strip = h('div', { class: 'flow' });
  nodes.forEach((n, i) => {
    const live = m.pending && m.phase === n.key && !n.step;
    let cls = 'flow-node';
    if (n.step) cls += ' done';
    else if (live) cls += ' live';
    else if (!m.pending || nodes.slice(i + 1).some((x) => x.step)) cls += ' skip';
    const sub = live ? 'läuft …' : !n.step && m.pending ? '' : n.sub;
    if (i) strip.append(h('div', { class: 'flow-link' }));
    strip.append(h('div', {
      class: cls,
      onclick: () => {
        const el = n.step && document.getElementById(`step-${t.indexOf(n.step)}`);
        if (!el) return;
        el.scrollIntoView({ behavior: 'smooth', block: 'start' });
        el.classList.remove('highlight');
        void el.offsetWidth;
        el.classList.add('highlight');
      },
    }, h('span', { class: 'fl' }, n.label), h('span', { class: 'fs' }, sub)));
  });
  return strip;
}

function contextText(c) {
  return c.art === 'faq' ? c.text.split('\n').slice(1).join(' ') : c.text.replace(/^[^\n]*\n/, '');
}

function stepView(st, steps) {
  const mode = state.status?.modus ?? 'aehnlichkeit';
  switch (st.schritt) {
    case 'rueckfrage_antwort': {
      const texts = {
        ja: ['Rückfrage bestätigt', `Du hast „ja“ gesagt: ${quote(st.eintrag)} wird beantwortet, ohne neu zu suchen.`],
        nein: ['Rückfrage verneint', `${quote(st.eintrag)} war es nicht.`],
        korrektur: ['Frage korrigiert', `„Nein, …“: Die alte Frage wird nicht notiert, gesucht wird mit ${quote(st.text)}.`],
        neue_frage: ['Weder ja noch nein', 'Die Rückfrage passte offenbar nicht: Die vorige Frage wird notiert, die neue Nachricht normal gesucht.'],
      }[st.antwort];
      return { title: texts[0], body: h('div', { class: 'expl' }, texts[1]) };
    }
    case 'folgefrage':
      if (st.frage === st.nachricht) {
        return {
          title: 'Folgefrage geprüft',
          body: h('div', { class: 'expl' }, st.verlauf
            ? `Mit den letzten ${st.verlauf} Gesprächsrunden geprüft: Die Frage ist eigenständig und bleibt unverändert.`
            : 'Erste Frage im Gespräch, es gibt keinen Verlauf.'),
        };
      }
      return {
        title: 'Folgefrage umgeschrieben',
        body: [
          h('div', { class: 'expl' }, `Mit den letzten ${st.verlauf} Gesprächsrunden wird daraus eine eigenständige Frage, sonst fände die Suche zu „das“ nichts.`),
          h('div', { class: 'rewrite' }, h('span', { class: 'from' }, quote(st.nachricht)), h('span', { class: 'arrow' }, '→'), h('span', { class: 'quote' }, quote(st.frage))),
        ],
      };
    case 'suche': {
      const first = steps.find((x) => x.schritt === 'suche') === st;
      const expl = st.hybrid
        ? `Zwei Suchen laufen parallel: ${st.embedding} vergleicht die Bedeutung mit allen Vektoren, BM25 sucht nach Stichwörtern. Beide Ranglisten werden per Reciprocal Rank Fusion zusammengeführt.`
        : `${st.embedding} vergleicht die Bedeutung der Frage mit allen gespeicherten Vektoren.`;
      return {
        title: first ? (st.hybrid ? 'Hybride Suche' : 'Vektorsuche') : `Zweite Suche mit ${st.suchtexte.length} Suchtexten`,
        body: [
          h('div', { class: 'expl' }, first ? expl : 'Gesucht wird mit allen Fassungen gleichzeitig; pro Eintrag zählt der beste Treffer.'),
          first ? null : h('div', { class: 'chips-inline' }, st.suchtexte.map((q) => h('span', { class: 'quote' }, quote(q)))),
          mode === 'aehnlichkeit' ? null : h('div', { class: 'expl muted small' }, 'Hier die Kosinus-Ähnlichkeit. Entschieden wird nach dem Ranking.'),
          hitPlot(st, { key: 'aehnlichkeit', zones: mode === 'aehnlichkeit' }),
        ],
      };
    }
    case 'ranking':
      return {
        title: st.art === 'lokal' ? 'Reranking mit Cross-Encoder' : 'Reranking durch das Sprachmodell',
        body: [
          h('div', { class: 'expl' }, st.art === 'lokal'
            ? `${st.modell} liest Frage und Text zusammen und bewertet, ob der Text die Frage beantwortet. Genauer als der Vektorvergleich, läuft lokal.`
            : `${st.modell} bewertet jeden Kandidaten von 0 bis 10 danach, ob er die Frage beantwortet.`),
          hitPlot(st, { key: 'relevanz', zones: true, ranking: true }),
        ],
      };
    case 'umformulierung':
      return {
        title: 'Unsicher, also umformulieren',
        zone: 'rueckfrage',
        body: [
          h('div', { class: 'expl' }, `Bisher bester Treffer: Relevanz ${fmt(st.relevanz)}. Das Sprachmodell formuliert die Frage ${st.varianten.length}× um, dann wird mit allen Fassungen neu gesucht.`),
          h('ul', { class: 'qlist' }, st.varianten.map((v) => h('li', {}, v))),
        ],
      };
    case 'entscheidung': {
      const titles = {
        antworten: st.zone === 'antwort' ? 'Sicherer Treffer, also antworten' : 'Graubereich: das Sprachmodell prüft die Dokumente',
        umformulieren: 'Noch nicht sicher genug',
        rueckfrage: 'Nicht ganz sicher, also nachfragen',
        notieren: 'Nichts Passendes, also notieren',
      };
      return {
        title: titles[st.weiter],
        zone: st.zone,
        body: [
          plotRows([{ label: st.eintrag || '–', art: st.art, value: st.relevanz, top: true }], { legend: false, className: 'meter' }),
          h('div', { class: 'decision-text' },
            `Bester Treffer: Relevanz ${fmt(st.relevanz)} (${MODE[st.modus]}). Ab ${fmt(st.schwellen.antwort)} wird geantwortet, ab ${fmt(st.schwellen.rueckfrage)} nachgefragt.`),
        ],
      };
    }
    case 'llm_antwort': {
      const next = { umformulieren: 'Also: umformulieren und nochmal suchen.', rueckfrage: 'Also: zu einem nahen FAQ-Eintrag nachfragen.', notieren: 'Also: notieren statt raten.' };
      return {
        title: st.verwertbar ? `Antwort von ${st.modell}` : 'Nicht in den Quellen',
        zone: st.verwertbar ? 'antwort' : 'notiert',
        body: [
          h('div', { class: 'expl' }, `Das Sprachmodell bekommt nur ${st.kontext.length === 1 ? 'diese Quelle' : `diese ${st.kontext.length} Quellen`} und darf nichts dazuerfinden:`),
          h('div', { class: 'ctx' }, st.kontext.map((c, i) => h('div', { class: 'ctx-item' },
            h('b', {}, `[${i + 1}] `, kindTag(c.art), ' ', c.titel), h('span', {}, contextText(c))))),
          st.verwertbar
            ? h('div', { class: 'final-answer' }, st.antwort)
            : h('div', { class: 'decision-text muted' }, `Keine der Quellen beantwortet die Frage. ${next[st.weiter] ?? ''}`),
        ],
      };
    }
    case 'rueckfrage':
      return {
        title: 'Rückfrage an den Mitarbeiter',
        zone: 'rueckfrage',
        body: [
          h('div', { class: 'quote' }, `Meinst du: ${st.vorschlag} (ja/nein)`),
          h('div', { class: 'expl', style: 'margin-top:8px' }, 'Bei „ja“ wird dieser Eintrag beantwortet, bei „nein“ kommt der nächste Kandidat, danach wird notiert.'),
        ],
      };
    case 'notiert':
      return {
        title: 'Als offene Frage notiert',
        zone: 'notiert',
        body: h('div', { class: 'expl' }, `${quote(st.frage)} wird ohne Namen gespeichert und taucht unter `, h('a', { href: '#offen' }, 'Offene Fragen'), ' auf.'),
      };
    default:
      return { title: st.schritt, body: h('pre', {}, JSON.stringify(st, null, 2)) };
  }
}

function renderInspector() {
  if (!infoOn()) return;
  hideTip();
  const box = $('#inspector');
  const m = state.selected;
  if (!m) {
    fill(box, inspectorIntro());
    return;
  }
  const asked = state.messages[state.messages.indexOf(m) - 1]?.text ?? '';
  const out = OUTCOME[outcome(m)];
  fill(box,
    h('div', { class: 'insp-head' },
      h('div', { class: 'muted small' }, 'Was im Hintergrund passiert'),
      h('div', { class: 'q' }, quote(asked)),
      h('div', { class: 'meta' },
        m.pending ? h('span', { class: 'pill' }, spinner(), 'läuft') : out && h('span', { class: 'pill' }, zdot(out.zone), out.label),
        m.zeit ? h('span', { class: 'num' }, `${secs(m.zeit)} gesamt`) : null)),
    flowStrip(m),
    h('div', { class: 'timeline' }, m.trace.map((st, i) => {
      const v = stepView(st, m.trace);
      const prev = i ? m.trace[i - 1].t : 0;
      return h('div', { class: 'step', id: `step-${i}` },
        h('span', { class: `step-marker${v.zone ? ` z-${v.zone}` : ''}` }),
        h('div', { class: 'step-head' },
          h('span', { class: 'step-title' }, v.title),
          h('span', { class: 'step-time num', title: 'Dauer dieses Schritts' }, `+${secs(Math.max(0, st.t - prev))}`)),
        h('div', { class: 'step-body' }, v.body));
    })),
    m.pending ? h('div', { class: 'step-live' }, spinner(), m.statusText) : null,
    m.fehler ? h('div', { class: 'card', style: 'padding:12px 14px;border-color:var(--critical)' }, h('b', {}, 'Fehler: '), m.fehler) : null,
  );
}

function inspectorIntro() {
  const t = thr();
  return h('div', { class: 'insp-empty' },
    h('h2', {}, 'Was im Hintergrund passiert'),
    h('p', {}, 'Stell links eine Frage. Hier siehst du dann live jeden Schritt der LangGraph-Pipeline:'),
    h('ol', {},
      h('li', {}, h('b', {}, 'Folgefrage: '), '„Und wie läuft das ab?“ wird mit dem Verlauf zu einer eigenständigen Frage.'),
      h('li', {}, h('b', {}, 'Suche: '), 'Vektorsuche und Stichwortsuche (BM25), per Reciprocal Rank Fusion zusammengeführt.'),
      h('li', {}, h('b', {}, 'Ranking: '), 'optional bewertet ein Cross-Encoder oder das Sprachmodell die Kandidaten neu.'),
      h('li', {}, h('b', {}, 'Entscheidung: '), 'antworten, umformulieren, nachfragen oder notieren, je nach Relevanz:')),
    h('div', { style: 'margin-top:14px' },
      plotRows([
        { label: 'passt genau', value: Math.min(0.95, t.antwort + 0.25) },
        { label: 'verwandtes Thema', value: (t.antwort + t.rueckfrage) / 2 },
        { label: 'anderes Thema', value: Math.max(0.05, t.rueckfrage - 0.2) },
      ])),
    h('p', { class: 'muted small', style: 'margin-top:14px' }, 'Ausschalten kannst du diese Spalte unter ', h('a', { href: '#einstellungen' }, 'Einstellungen → Ansicht'), '.'),
  );
}

// ---------- Wissen: Fragen & Antworten ----------

function setTab(tab) {
  state.tab = tab;
  document.querySelectorAll('.tab').forEach((b) => b.classList.toggle('active', b.dataset.tab === tab));
  $('#tab-faq').hidden = tab !== 'faq';
  $('#tab-quellen').hidden = tab !== 'quellen';
  if (tab === 'faq') loadKnowledge();
  else loadSources();
}

function renderSync() {
  const st = state.status;
  if (!st) return;
  const idx = st.index;
  fill($('#kb-sync'), idx.aktuell ? [zdot('antwort'), 'eingelesen'] : [zdot('rueckfrage'), idx.grund || 'nicht eingelesen']);
  $('#kb-sub').textContent = idx.eingelesen
    ? `${idx.eintraege ?? 0} Einträge, ${idx.abschnitte ?? 0} Dokument-Abschnitte, ${idx.vektoren ?? 0} Vektoren · zuletzt eingelesen ${idx.stand ? new Date(idx.stand).toLocaleString('de-DE') : '–'}`
    : 'Noch nichts eingelesen.';
}

async function loadKnowledge() {
  renderSync();
  const list = $('#kb-list');
  if (!state.kb) fill(list, wait('Lade Einträge …'));
  try {
    state.kb = await api('/api/wissen');
    renderKnowledge();
  } catch (e) {
    fill(list, h('div', { class: 'empty-state' }, e.message));
  }
}

function renderKnowledge() {
  const kb = state.kb;
  if (!kb) return;
  renderSync();
  fill($('#kb-form-slot'), state.kbEditing === 'neu' ? entryForm(null) : null);
  const needle = $('#kb-filter').value.trim().toLowerCase();
  const entries = kb.eintraege.filter((e) =>
    !needle || [e.frage, e.antwort, ...(e.varianten ?? [])].some((x) => x.toLowerCase().includes(needle)));
  fill($('#kb-list'),
    h('p', { class: 'muted small', style: 'margin-bottom:10px' },
      `${kb.datei}: jede Frage mit Antwort ist ein Eintrag. Beim Einlesen schreibt das Sprachmodell pro Eintrag Varianten, wie Mitarbeiter fragen würden – jede wird ein eigener Vektor. Weitere Fragenkataloge (.md oder .csv) und ganze Ordner mit Dokumenten fügst du unter „Ordner & Dokumente“ hinzu.`),
    entries.length ? entries.map(entryCard) : h('div', { class: 'empty-state' }, 'Keine passenden Einträge.'));
}

function entryCard(e) {
  if (state.kbEditing === e.key) return entryForm(e);
  const open = state.kbOpenVariants.has(e.key);
  const toggle = () => {
    open ? state.kbOpenVariants.delete(e.key) : state.kbOpenVariants.add(e.key);
    renderKnowledge();
  };
  return h('div', { class: 'card kb-item' },
    h('div', { class: 'kb-q' }, e.frage),
    h('div', { class: 'kb-a' }, e.antwort),
    open && e.varianten ? h('div', { class: 'kb-variants' }, e.varianten.map((v) => h('span', { class: 'quote' }, v))) : null,
    h('div', { class: 'kb-foot' },
      e.varianten
        ? h('button', { class: 'linkbtn', type: 'button', onclick: toggle }, open ? 'Varianten ausblenden' : `${e.varianten.length} Varianten anzeigen`)
        : h('span', { class: 'warn-text' }, 'Noch nicht eingelesen, keine Varianten'),
      h('div', { class: 'kb-actions' },
        h('button', { class: 'btn small', type: 'button', onclick: () => { state.kbEditing = e.key; renderKnowledge(); } }, 'Bearbeiten'),
        h('button', {
          class: 'btn small danger',
          type: 'button',
          onclick: async () => {
            if (!confirm(`Eintrag ${quote(e.frage)} löschen?`)) return;
            await runTask(`/api/wissen/${e.key}`, { method: 'DELETE', title: 'Eintrag gelöscht, wird eingelesen …' }).catch(() => {});
            await loadKnowledge();
          },
        }, 'Löschen'))),
  );
}

function entryForm(e) {
  const q = h('input', { value: e?.frage ?? '', placeholder: 'z. B. Darf ich im Homeoffice arbeiten?' });
  const a = h('textarea', { placeholder: 'Deine Antwort, kurz und konkret' });
  a.value = e?.antwort ?? '';
  const form = h('form', { class: 'card kb-form' },
    h('label', { class: 'field' }, 'Frage (so, wie ein Mitarbeiter sie stellen würde)', q),
    h('label', { class: 'field' }, 'Antwort', a),
    h('div', { class: 'row' },
      h('button', { class: 'btn ghost', type: 'button', onclick: () => { state.kbEditing = null; renderKnowledge(); } }, 'Abbrechen'),
      h('button', { class: 'btn primary', type: 'submit' }, 'Speichern & einlesen')));
  form.addEventListener('submit', async (ev) => {
    ev.preventDefault();
    if (!q.value.trim() || !a.value.trim()) return;
    form.querySelectorAll('button').forEach((b) => (b.disabled = true));
    try {
      await runTask(e ? `/api/wissen/${e.key}` : '/api/wissen', {
        method: e ? 'PUT' : 'POST',
        body: { frage: q.value, antwort: a.value },
        title: e ? 'Eintrag geändert, Varianten werden neu erzeugt …' : 'Neuer Eintrag, Varianten werden erzeugt …',
      });
      state.kbEditing = null;
      await loadKnowledge();
    } catch {
      form.querySelectorAll('button').forEach((b) => (b.disabled = false));
    }
  });
  setTimeout(() => q.focus(), 0);
  return form;
}

// ---------- Wissen: Ordner & Dokumente ----------

async function loadSources() {
  renderSync();
  const list = $('#src-list');
  if (!state.sources) fill(list, wait('Lade Quellen …'));
  try {
    state.sources = await api('/api/quellen');
    $('#src-types').textContent = `Unterstützt: ${state.sources.endungen.join(', ')}. Fragenkataloge: Markdown mit „## Frage“ und Antwort darunter oder CSV mit den Spalten Frage;Antwort. Eingescannte PDFs ohne Texterkennung enthalten keinen Text.`;
    renderSources();
  } catch (e) {
    fill(list, h('div', { class: 'empty-state' }, e.message));
  }
}

function renderSources() {
  fill($('#src-list'), state.sources.quellen.map(sourceCard));
}

function sourceCard(src) {
  const st = src.stand;
  const open = state.openFiles.has(src.id);
  const files = state.fileLists[src.id];
  const kind = src.typ === 'faq' ? 'Fragen & Antworten' : src.upload ? 'Upload' : src.ordner ? 'Ordner' : 'Datei';
  const toggleFiles = async () => {
    if (open) state.openFiles.delete(src.id);
    else {
      state.openFiles.add(src.id);
      state.fileLists[src.id] = (await api(`/api/quellen/${src.id}/dateien`)).dateien;
    }
    renderSources();
  };
  return h('div', { class: 'card src-item' },
    h('div', { class: 'src-top' },
      h('div', {},
        h('div', { class: 'src-name' }, src.name, h('span', { class: 'badge' }, kind),
          src.fest ? h('span', { class: 'badge' }, 'im Reiter „Fragen & Antworten“ bearbeitbar') : null),
        h('div', { class: 'src-path' }, src.pfad)),
      h('div', { class: 'kb-actions' },
        src.ordner ? h('button', { class: 'btn small', type: 'button', onclick: toggleFiles }, open ? 'Dateien ausblenden' : 'Dateien anzeigen') : null,
        src.fest ? null : h('button', {
          class: 'btn small danger', type: 'button',
          onclick: async () => {
            const what = src.upload ? 'Die hochgeladenen Kopien werden gelöscht.' : 'Die Dateien selbst bleiben, wo sie sind.';
            if (!confirm(`Quelle ${quote(src.name)} entfernen? ${what}`)) return;
            await runTask(`/api/quellen/${src.id}`, { method: 'DELETE', title: 'Quelle entfernt, Vektoren werden gelöscht …' }).catch(() => {});
            state.openFiles.delete(src.id);
            await loadSources();
          },
        }, 'Entfernen'))),
    !src.vorhanden ? h('div', { class: 'warn-text', style: 'margin-top:8px' }, 'Pfad nicht gefunden – wurde der Ordner verschoben?') : null,
    st
      ? h('div', { class: 'src-stats' },
          h('span', {}, h('b', {}, st.dateien), st.dateien === 1 ? ' Datei' : ' Dateien'),
          h('span', {}, h('b', {}, st.einheiten), src.typ === 'faq' ? (st.einheiten === 1 ? ' Eintrag' : ' Einträge') : (st.einheiten === 1 ? ' Abschnitt' : ' Abschnitte')),
          st.fehler.length ? h('span', { class: 'warn-text' }, `${st.fehler.length} Fehler`) : null)
      : h('div', { class: 'src-stats' }, 'Noch nicht eingelesen'),
    st?.fehler.length ? h('ul', { class: 'errors' }, st.fehler.slice(0, 5).map((f) => h('li', {}, `${f.datei}: ${f.meldung}`))) : null,
    open && files
      ? h('table', { class: 'file-table' }, files.map((f) => h('tr', {},
          h('td', {}, f.datei),
          h('td', { class: 'num' }, f.fehler ? h('span', { class: 'warn-text' }, f.fehler) : f.abschnitte == null ? '' : `${f.abschnitte} ${f.abschnitte === 1 ? 'Abschnitt' : 'Abschnitte'}`),
          h('td', { class: 'num' }, f.eingelesen ? '' : h('span', { class: 'warn-text' }, 'nicht eingelesen')))))
      : null,
  );
}

async function addPathSource(kind, path, name = '') {
  await runTask('/api/quellen', { body: { typ: kind, pfad: path, name }, title: 'Quelle wird eingelesen …' });
  state.sources = null;
  await loadSources();
}

/** Upload: Dateien einzeln an den Server schicken, dann einlesen. */
async function uploadFiles(entries, name) {
  if (!state.sources) state.sources = await api('/api/quellen');
  const allowed = new Set(state.sources.endungen);
  const usable = entries.filter((e) => allowed.has(e.path.slice(e.path.lastIndexOf('.')).toLowerCase()));
  if (!usable.length) {
    toastStart('').fail(`Keine unterstützten Dateien dabei (${[...allowed].join(', ')}).`);
    return;
  }
  const skipped = entries.length - usable.length;
  const t = toastStart(`Lade ${usable.length} Datei(en) hoch …`);
  try {
    const src = await api('/api/quellen/upload', { method: 'POST', body: { name } });
    for (const [i, e] of usable.entries()) {
      const res = await fetch(`/api/quellen/${src.id}/datei?pfad=${encodeURIComponent(e.path)}`, { method: 'PUT', body: e.file });
      if (!res.ok) throw new Error(`${e.path}: ${await errorText(res)}`);
      t.log(`${i + 1}/${usable.length} ${e.path}`);
    }
    t.done(`${usable.length} Datei(en) hochgeladen${skipped ? `, ${skipped} übersprungen (Format nicht unterstützt)` : ''}`);
  } catch (err) {
    t.fail(err.message);
    return;
  }
  await runTask('/api/einlesen', { title: 'Hochgeladene Dateien werden eingelesen …' }).catch(() => {});
  state.sources = null;
  await loadSources();
}

/** Gezogene Dateien und Ordner (rekursiv) einsammeln. */
async function droppedEntries(items) {
  const out = [];
  const walk = async (entry, prefix) => {
    if (entry.isFile) {
      const file = await new Promise((ok, fail) => entry.file(ok, fail));
      out.push({ file, path: prefix + entry.name });
    } else if (entry.isDirectory) {
      const reader = entry.createReader();
      for (;;) {
        const batch = await new Promise((ok, fail) => reader.readEntries(ok, fail));
        if (!batch.length) break;
        for (const child of batch) if (!child.name.startsWith('.')) await walk(child, `${prefix}${entry.name}/`);
      }
    }
  };
  const roots = [...items].map((i) => i.webkitGetAsEntry?.()).filter(Boolean);
  for (const entry of roots) await walk(entry, '');
  const single = roots.length === 1 && roots[0].isDirectory ? roots[0].name : null;
  // Bei genau einem gezogenen Ordner wird er zur Quelle; sein Name muss nicht in jedem Pfad stehen
  if (single) out.forEach((e) => (e.path = e.path.slice(single.length + 1)));
  return { entries: out, name: single ?? `Upload ${today()}` };
}

function setupUpload() {
  const zone = $('#dropzone');
  zone.addEventListener('dragover', (e) => { e.preventDefault(); zone.classList.add('over'); });
  zone.addEventListener('dragleave', () => zone.classList.remove('over'));
  zone.addEventListener('drop', async (e) => {
    e.preventDefault();
    zone.classList.remove('over');
    const { entries, name } = await droppedEntries(e.dataTransfer.items);
    uploadFiles(entries, name);
  });
  $('#upload-files').addEventListener('click', () => $('#upload-files-input').click());
  $('#upload-folder').addEventListener('click', () => $('#upload-folder-input').click());
  $('#upload-files-input').addEventListener('change', (e) => {
    const files = [...e.target.files].map((file) => ({ file, path: file.name }));
    e.target.value = '';
    if (files.length) uploadFiles(files, `Upload ${today()}`);
  });
  $('#upload-folder-input').addEventListener('change', (e) => {
    const files = [...e.target.files].filter((f) => !f.webkitRelativePath.split('/').some((p) => p.startsWith('.')));
    e.target.value = '';
    if (!files.length) return;
    const root = files[0].webkitRelativePath.split('/')[0];
    uploadFiles(files.map((file) => ({ file, path: file.webkitRelativePath.slice(root.length + 1) })), root);
  });
}

/** Ordner-Browser: Ordner auf diesem Rechner wählen, ohne den Pfad abzutippen. */
async function browse(path) {
  const list = $('#browser-list');
  try {
    const d = await api(`/api/ordner?pfad=${encodeURIComponent(path)}`);
    state.browserPath = d.pfad;
    $('#browser-path').textContent = d.pfad;
    fill($('#browser-fav'), d.favoriten.map((f) => h('button', { class: 'chip', type: 'button', onclick: () => browse(f.pfad) }, f.name)));
    fill(list,
      d.eltern ? h('li', { class: 'up', onclick: () => browse(d.eltern) }, '↑ übergeordneter Ordner') : null,
      d.ordner.map((name) => h('li', { onclick: () => browse(`${d.pfad}/${name}`) }, h('span', { class: 'folder-icon' }), name)),
      d.ordner.length ? null : h('li', { class: 'up' }, 'Keine Unterordner'));
    list.scrollTop = 0;
    $('#browser-info').textContent = `${d.dateien} lesbare Datei(en) direkt in diesem Ordner, Unterordner werden mit eingelesen`;
  } catch (e) {
    $('#browser-info').textContent = e.message;
  }
}

// ---------- Vektorkarte ----------

async function loadMap(query = state.mapQuery) {
  state.mapQuery = query;
  $('#map-input').value = query;
  const canvas = $('#map-canvas');
  if (!state.map) fill(canvas, h('div', { class: 'empty-state' }, wait('Karte wird berechnet …')));
  renderMapChips();
  try {
    state.map = await api('/api/karte', { method: 'POST', body: { fragen: query ? [query] : [] } });
    renderMap();
  } catch (e) {
    fill(canvas, h('div', { class: 'empty-state' }, e.message));
    fill($('#map-side'));
  }
}

function renderMapChips() {
  const asked = [...new Set(state.messages.filter((m) => m.rolle === 'boss' && m.frage).map((m) => m.frage))].slice(-5).reverse();
  fill($('#map-chips'), asked.length ? ['Aus dem Chat:', asked.map((q) => h('button', { class: 'chip', type: 'button', onclick: () => loadMap(q) }, q))] : null);
}

function shape(p, x, y, color, opacity) {
  const ring = { stroke: 'var(--surface)', 'stroke-width': 2, 'fill-opacity': opacity };
  if (p.art === 'dok') return s('rect', { x: x - 4.5, y: y - 4.5, width: 9, height: 9, rx: 2, fill: color, ...ring });
  return s('circle', { cx: x, cy: y, r: p.vektor === 'original' ? 6 : 4, fill: color, ...ring });
}

const pointText = (p) => (p.art === 'faq' && p.vektor === 'original' ? p.text.split('\n').slice(1).join(' ') : p.art === 'dok' ? p.text.replace(/^[^\n]*\n/, '') : p.text);

function renderMap() {
  hideTip();
  const box = $('#map-canvas');
  const { punkte, fragen } = state.map;
  const W = box.clientWidth;
  const H = box.clientHeight;
  if (!punkte.length) {
    fill(box, h('div', { class: 'empty-state' }, 'Noch nichts eingelesen.'));
    return;
  }
  if (!W || !H) return;
  const pad = 46;
  const all = [...punkte, ...fragen];
  const xs = all.map((p) => p.x);
  const ys = all.map((p) => p.y);
  const [minX, maxX, minY, maxY] = [Math.min(...xs), Math.max(...xs), Math.min(...ys), Math.max(...ys)];
  const sc = Math.min((W - 2 * pad) / (maxX - minX || 1), (H - 2 * pad) / (maxY - minY || 1)); // gleicher Maßstab in x und y
  const ox = (W - (maxX - minX) * sc) / 2;
  const oy = (H - (maxY - minY) * sc) / 2;
  const X = (x) => ox + (x - minX) * sc;
  const Y = (y) => oy + (y - minY) * sc;

  const focus = state.mapPinned || state.mapHover; // unit
  const query = fragen[0];
  const byId = new Map(punkte.map((p) => [p.id, p]));
  const svg = s('svg', { viewBox: `0 0 ${W} ${H}`, role: 'img', 'aria-label': 'Vektorkarte des Wissens' });
  const focusHead = focus && punkte.find((p) => p.unit === focus && (p.vektor === 'original' || p.art === 'dok'));

  if (focusHead) {
    for (const p of punkte) {
      if (p.unit !== focus || p === focusHead) continue;
      svg.append(s('line', { x1: X(focusHead.x), y1: Y(focusHead.y), x2: X(p.x), y2: Y(p.y), stroke: 'var(--accent)', 'stroke-width': 1, 'stroke-opacity': 0.45 }));
    }
  }
  if (query) {
    for (const t of query.treffer) {
      const p = byId.get(t.punkt);
      if (p) svg.append(s('line', { x1: X(query.x), y1: Y(query.y), x2: X(p.x), y2: Y(p.y), stroke: 'var(--query)', 'stroke-width': 1.5, 'stroke-opacity': 0.6 }));
    }
  }
  const order = [...punkte].sort((a, b) => (a.unit === focus) - (b.unit === focus) || (a.vektor === 'original') - (b.vektor === 'original'));
  for (const p of order) {
    const inFocus = p.unit === focus;
    const color = inFocus ? 'var(--accent)' : p.art === 'dok' || p.vektor === 'original' ? 'var(--point-strong)' : 'var(--point)';
    svg.append(shape(p, X(p.x), Y(p.y), color, focus && !inFocus ? 0.55 : 1));
  }
  if (query) {
    query.treffer.forEach((t, i) => {
      const p = byId.get(t.punkt);
      if (p) svg.append(s('text', { x: X(p.x) + 8, y: Y(p.y) - 7, class: 'map-label' }, String(i + 1)));
    });
    const qx = X(query.x);
    const qy = Y(query.y);
    svg.append(s('path', { d: `M${qx} ${qy - 9} L${qx + 9} ${qy} L${qx} ${qy + 9} L${qx - 9} ${qy} Z`, fill: 'var(--query)', stroke: 'var(--surface)', 'stroke-width': 2 }));
    svg.append(s('text', { x: qx, y: qy + 24, class: 'map-label', 'text-anchor': 'middle' }, 'deine Frage'));
  }
  if (focusHead) {
    const right = X(focusHead.x) < W - 260;
    const label = focusHead.titel.length > 60 ? focusHead.titel.slice(0, 58) + ' …' : focusHead.titel;
    svg.append(s('text', { x: X(focusHead.x) + (right ? 10 : -10), y: Y(focusHead.y) + 4, class: 'map-label', 'text-anchor': right ? 'start' : 'end' }, label));
  }
  fill(box, svg);
  state.mapGeom = { points: punkte.map((p) => ({ p, px: X(p.x), py: Y(p.y) })) };
  renderMapSide();
}

function nearestPoint(e) {
  if (!state.mapGeom) return null;
  const r = $('#map-canvas').getBoundingClientRect();
  const mx = e.clientX - r.left;
  const my = e.clientY - r.top;
  let best = null;
  let bestD = 12; // Trefferradius in Pixeln, größer als der Punkt selbst
  for (const g of state.mapGeom.points) {
    const d = Math.hypot(g.px - mx, g.py - my);
    if (d < bestD) [best, bestD] = [g.p, d];
  }
  return best;
}

function setupMapEvents() {
  const canvas = $('#map-canvas');
  canvas.addEventListener('mousemove', (e) => {
    if (!state.map) return;
    const p = nearestPoint(e);
    const hover = p?.unit ?? null;
    if (hover !== state.mapHover) {
      state.mapHover = hover;
      renderMap();
    }
    if (p) {
      const label = p.art === 'dok' ? 'Dokument-Abschnitt' : p.vektor === 'original' ? 'Originaleintrag' : 'Variante';
      showTip([h('strong', {}, p.titel), h('div', { class: 'tt-row' }, label), h('div', { class: 'tt-quote' }, quote(pointText(p).slice(0, 200)))], e);
    } else hideTip();
  });
  canvas.addEventListener('mouseleave', () => {
    hideTip();
    if (state.mapHover) {
      state.mapHover = null;
      if (state.map) renderMap();
    }
  });
  canvas.addEventListener('click', (e) => {
    if (!state.map) return;
    const p = nearestPoint(e);
    state.mapPinned = p && p.unit !== state.mapPinned ? p.unit : null;
    renderMap();
  });
}

function legendShape(kind) {
  const svg = s('svg', { width: 18, height: 18, viewBox: '0 0 18 18' });
  if (kind === 'original') svg.append(s('circle', { cx: 9, cy: 9, r: 6, fill: 'var(--point-strong)' }));
  if (kind === 'variante') svg.append(s('circle', { cx: 9, cy: 9, r: 4, fill: 'var(--point)' }));
  if (kind === 'dok') svg.append(s('rect', { x: 4.5, y: 4.5, width: 9, height: 9, rx: 2, fill: 'var(--point-strong)' }));
  if (kind === 'frage') svg.append(s('path', { d: 'M9 1 L17 9 L9 17 L1 9 Z', fill: 'var(--query)' }));
  if (kind === 'fokus') svg.append(s('circle', { cx: 9, cy: 9, r: 5, fill: 'var(--accent)' }));
  return svg;
}

function renderMapSide() {
  const { punkte, fragen, gesamt } = state.map;
  const query = fragen[0];
  const focus = state.mapPinned || state.mapHover;
  const units = new Set(punkte.map((p) => p.unit)).size;
  const cards = [
    h('div', { class: 'card' },
      h('h2', {}, `${punkte.length} Vektoren aus ${units} Einträgen und Abschnitten`),
      gesamt > punkte.length ? h('div', { class: 'map-note', style: 'margin:-4px 0 8px' }, `Ausschnitt: ${punkte.length} von ${gesamt} Vektoren.`) : null,
      h('div', { class: 'legend' },
        h('div', { class: 'li' }, legendShape('original'), 'FAQ-Eintrag (Frage + Antwort)'),
        h('div', { class: 'li' }, legendShape('variante'), 'Variante, vom LLM umformuliert'),
        h('div', { class: 'li' }, legendShape('dok'), 'Dokument-Abschnitt'),
        h('div', { class: 'li' }, legendShape('fokus'), 'ausgewählt'),
        h('div', { class: 'li' }, legendShape('frage'), 'deine Frage'))),
  ];
  if (query) {
    cards.push(h('div', { class: 'card' },
      h('h2', {}, 'Nächste Treffer (Vektorsuche)'),
      h('div', { class: 'muted small', style: 'margin:-4px 0 8px' }, quote(query.text)),
      h('ol', { class: 'hitlist' }, query.treffer.map((t, i) =>
        h('li', {}, h('span', { class: 'rank' }, i + 1), h('span', {}, kindTag(t.art), ' ', t.titel), h('span', { class: 'd num' }, fmt(t.aehnlichkeit, 3))))),
      h('div', { class: 'map-note', style: 'margin-top:8px' }, 'Zahlen: Kosinus-Ähnlichkeit (1 = gleiche Bedeutung). Stichwortsuche und Reranking sind hier nicht berücksichtigt.')));
  }
  if (focus) {
    const pts = punkte.filter((p) => p.unit === focus);
    const head = pts.find((p) => p.vektor === 'original' || p.art === 'dok');
    const variants = pts.filter((p) => p.vektor === 'variante');
    cards.push(h('div', { class: 'card' },
      h('h2', {}, head?.titel ?? ''),
      head ? h('div', { class: 'small', style: 'margin-bottom:8px' }, pointText(head).slice(0, 300)) : null,
      variants.length ? h('ul', { class: 'qlist' }, variants.map((v) => h('li', {}, v.text))) : null,
      h('div', { class: 'map-note', style: 'margin-top:8px' }, state.mapPinned ? 'Festgehalten. Klick ins Leere hebt die Auswahl auf.' : 'Klick hält die Auswahl fest.')));
  }
  cards.push(h('div', { class: 'map-note' },
    'Die Karte drückt über tausend Dimensionen auf zwei zusammen (t-SNE). Was nah beieinander liegt, ist sich ähnlich. Abstände zwischen weit entfernten Gruppen sind nicht maßstabsgetreu.'));
  fill($('#map-side'), cards);
}

// ---------- Offene Fragen ----------

async function loadOpen() {
  const list = $('#open-list');
  fill(list, h('div', { class: 'empty-state' }, wait('Offene Fragen werden gruppiert …')));
  try {
    const data = await api('/api/offen');
    if (!data.gruppen.length) {
      fill(list, h('div', { class: 'empty-state' }, 'Keine offenen Fragen. Alles, was gefragt wurde, ließ sich beantworten.'));
    } else {
      fill(list,
        h('p', { class: 'muted', style: 'margin-bottom:12px' }, `${data.anzahl} offene Frage(n) zu ${data.gruppen.length} Thema/Themen.`),
        data.gruppen.map(openGroup));
    }
  } catch (e) {
    fill(list, h('div', { class: 'empty-state' }, e.message));
  }
  refreshStatus();
}

const day = (iso) => new Date(iso).toLocaleString('de-DE', { day: '2-digit', month: '2-digit', year: 'numeric', hour: '2-digit', minute: '2-digit' });

function openGroup(g) {
  const card = h('div', { class: 'card open-group' });
  const formSlot = h('div');
  const done = async () => {
    await api('/api/offen/erledigen', { method: 'POST', body: { ids: g.ids } });
    card.remove();
    loadOpen();
  };
  card.append(
    h('div', { class: 'open-top' },
      h('strong', {}, `${g.fragen.length}× gefragt`),
      g.abgedeckt ? h('span', { class: 'pill' }, zdot('antwort'), 'wird vermutlich schon beantwortet') : null),
    h('ul', { class: 'open-qs' }, g.fragen.map((f) => h('li', {}, h('span', {}, f.frage), h('time', {}, day(f.zeit))))),
    g.naechster
      ? h('div', { class: 'open-near' },
          h('div', { class: 'lbl' }, `Passendster vorhandener Treffer (${MODE[state.status?.modus ?? 'aehnlichkeit']})`),
          plotRows([{ label: g.naechster.titel, art: g.naechster.art, value: g.naechster.relevanz, top: true }], { legend: false, className: 'meter' }))
      : null,
    h('div', { class: 'open-actions' },
      h('button', { class: 'btn primary small', type: 'button', onclick: () => fill(formSlot, answerForm(g, formSlot)) }, 'Antworten'),
      g.abgedeckt ? h('button', { class: 'btn small', type: 'button', onclick: done }, 'Erledigt') : null,
      h('button', { class: 'btn small danger', type: 'button', onclick: done }, 'Verwerfen')),
    formSlot,
  );
  return card;
}

function answerForm(g, slot) {
  const answer = h('textarea', { placeholder: 'Deine Antwort, kurz und konkret' });
  const question = h('input', { placeholder: 'Frage für die Wissensbasis', disabled: true });
  const hint = wait('Allgemeine Formulierung für die Wissensbasis wird vorgeschlagen …');
  const save = h('button', { class: 'btn primary', type: 'submit' }, 'Speichern & einlesen');
  const form = h('form', { class: 'open-form' },
    h('label', { class: 'field' }, 'Deine Antwort', answer),
    h('label', { class: 'field' }, 'Frage für die Wissensbasis (ohne Namen, allgemein formuliert)', question, hint),
    h('div', { class: 'row' },
      h('button', { class: 'btn ghost', type: 'button', onclick: () => fill(slot) }, 'Abbrechen'),
      save));
  api('/api/offen/vorschlag', { method: 'POST', body: { ids: g.ids } })
    .then((r) => { question.value = r.frage; })
    .catch(() => { question.value = g.fragen[0].frage; })
    .finally(() => { question.disabled = false; hint.remove(); });
  form.addEventListener('submit', async (ev) => {
    ev.preventDefault();
    if (!answer.value.trim() || !question.value.trim()) return;
    save.disabled = true;
    try {
      await runTask('/api/offen/antworten', {
        body: { ids: g.ids, frage: question.value, antwort: answer.value },
        title: 'Antwort gespeichert, wird eingelesen …',
      });
      state.kb = null;
      loadOpen();
    } catch {
      save.disabled = false;
    }
  });
  setTimeout(() => answer.focus(), 0);
  return form;
}

// ---------- Einstellungen ----------

async function loadSettings() {
  try {
    state.settings = await api('/api/einstellungen');
  } catch (e) {
    fill($('#settings-form'), h('div', { class: 'empty-state' }, e.message));
    return;
  }
  state.form = clone(state.settings.werte);
  state.formKeys = {};
  renderSettings();
}

const setRow = (label, ...ctl) => h('div', { class: 'set-row' }, h('label', {}, label), h('div', { class: 'set-ctl' }, ...ctl));
const section = (title, sub, ...rows) => h('section', { class: 'card set-section' }, h('h2', {}, title), sub ? h('p', { class: 'muted small' }, sub) : null, ...rows);

function isLocalUrl(url) {
  try {
    const host = new URL(url).hostname.replace(/^\[|\]$/g, '');
    return ['localhost', '127.0.0.1', '::1'].includes(host) || host.endsWith('.local');
  } catch {
    return false;
  }
}

/** Anbieter, Adresse, API-Key, Modell und Test – für Sprachmodell und Embeddings gleich. */
function providerRows(area) {
  const f = state.form[area];
  const meta = state.settings.anbieter;
  const preset = meta[f.anbieter];
  const keyInfo = state.form.schluessel[f.anbieter] ?? {};
  const listId = `models-${area}`;
  const result = h('div', { class: 'hint' });
  const datalist = h('datalist', { id: listId });
  const privacy = h('div');
  const values = () => ({ anbieter: f.anbieter, modell: f.modell, url: f.url, schluessel: state.formKeys[f.anbieter] || undefined });
  const who = area === 'llm'
    ? 'Fragen, der Gesprächsverlauf und die gefundenen Textstellen'
    : 'Alle Texte aus deinem Wissen (beim Einlesen) und jede Frage';
  const updatePrivacy = () => {
    const url = f.url || preset.url;
    const local = isLocalUrl(url);
    privacy.className = `privacy${local ? ' local' : ''}`;
    privacy.textContent = local
      ? 'Läuft auf diesem Rechner, nichts verlässt ihn.'
      : `Extern: ${who} werden an ${preset.name} (${url || 'Adresse fehlt'}) gesendet.`;
  };
  updatePrivacy();

  const showResult = (ok, text) => {
    result.className = `hint ${ok ? 'ok' : 'bad'}`;
    fill(result, text);
  };

  return [
    setRow('Anbieter', h('select', {
      onchange: (e) => {
        const saved = state.settings.werte[area];
        f.anbieter = e.target.value;
        // Modellnamen gelten nur beim jeweiligen Anbieter; beim gespeicherten wieder dessen Werte nehmen
        f.url = f.anbieter === saved.anbieter ? saved.url : '';
        f.modell = f.anbieter === saved.anbieter ? saved.modell : '';
        renderSettings();
      },
    }, Object.entries(meta).map(([id, p]) => h('option', { value: id, selected: id === f.anbieter }, p.name)))),
    setRow('Adresse', h('input', {
      type: 'url', value: f.url, placeholder: preset.url || 'https://…/v1',
      oninput: (e) => { f.url = e.target.value.trim(); updatePrivacy(); },
    })),
    f.anbieter === 'ollama' ? null : setRow('API-Key',
      h('input', {
        type: 'password', autocomplete: 'off', value: state.formKeys[f.anbieter] ?? '',
        placeholder: keyInfo.gesetzt
          ? (keyInfo.aus_umgebung ? `aus Umgebungsvariable ${preset.env}` : `gespeichert (…${keyInfo.ende || '••••'})`)
          : preset.env ? `Key eingeben oder Umgebungsvariable ${preset.env}` : 'falls nötig',
        oninput: (e) => (state.formKeys[f.anbieter] = e.target.value),
      }),
      keyInfo.gesetzt && !keyInfo.aus_umgebung
        ? h('button', {
            class: 'btn small ghost', type: 'button',
            onclick: () => { state.formKeys[f.anbieter] = ''; state.form.schluessel[f.anbieter] = { gesetzt: false }; renderSettings(); },
          }, 'Entfernen')
        : null),
    setRow('Modell',
      h('input', {
        type: 'text', value: f.modell, list: listId, autocomplete: 'off', placeholder: 'Modellname, z. B. über „Modelle laden“',
        oninput: (e) => (f.modell = e.target.value.trim()),
      }),
      datalist,
      h('button', {
        class: 'btn small', type: 'button',
        onclick: async () => {
          fill(result, spinner());
          try {
            const r = await api('/api/modelle', { method: 'POST', body: { bereich: area, werte: values() } });
            fill(datalist, r.modelle.map((m) => h('option', { value: m })));
            showResult(true, r.modelle.length ? `${r.modelle.length} Modelle gefunden, ins Feld klicken zum Auswählen` : 'Keine passenden Modelle gefunden');
          } catch (e) {
            showResult(false, e.message);
          }
        },
      }, 'Modelle laden'),
      h('button', {
        class: 'btn small', type: 'button',
        onclick: async () => {
          fill(result, spinner());
          try {
            const r = await api('/api/einstellungen/test', { method: 'POST', body: { bereich: area, werte: values() } });
            if (!r.ok) return showResult(false, r.meldung);
            showResult(true, area === 'llm'
              ? `Funktioniert (${fmt(r.sekunden, 1)} s): ${quote(r.antwort)}`
              : `Funktioniert (${fmt(r.sekunden, 1)} s): ${r.dimensionen} Dimensionen`);
          } catch (e) {
            showResult(false, e.message);
          }
        },
      }, 'Testen')),
    result,
    privacy,
  ];
}

function renderSettings() {
  const f = state.form;
  const meta = state.settings;
  const su = f.suche;
  const mode = su.reranker === 'aus' ? 'aehnlichkeit' : su.reranker;
  const th = su.schwellen[mode];
  const num = (obj, key, attrs = {}) => h('input', { type: 'number', value: obj[key], ...attrs, oninput: (e) => (obj[key] = Number(e.target.value)) });
  const check = (obj, key, label, small) => h('label', { class: 'check' },
    h('input', { type: 'checkbox', checked: obj[key], onchange: (e) => { obj[key] = e.target.checked; } }),
    h('span', {}, label, small ? h('small', {}, small) : null));
  const slider = (key, label) => {
    const val = h('span', { class: 'val num' }, fmt(th[key]));
    return setRow(label,
      h('input', { type: 'range', min: 0, max: 1, step: 0.01, value: th[key], oninput: (e) => { th[key] = Number(e.target.value); val.textContent = fmt(th[key]); } }),
      val);
  };
  const temperature = () => {
    const val = h('span', { class: 'val num' }, fmt(f.llm.temperatur, 1));
    return [h('input', { type: 'range', min: 0, max: 1, step: 0.1, value: f.llm.temperatur,
      oninput: (e) => { f.llm.temperatur = Number(e.target.value); val.textContent = fmt(f.llm.temperatur, 1); } }), val];
  };
  const rerankModel = meta.reranker_modelle.find((m) => m.id === su.reranker_modell);
  const savedEmbedding = `${meta.werte.embedding.anbieter}:${meta.werte.embedding.modell}`;

  fill($('#settings-form'),
    section('Ansicht', null,
      check(f.ansicht, 'info', 'Info-Ansicht im Chat zeigen', 'Rechte Spalte „Was im Hintergrund passiert“: jeder Schritt der Pipeline mit Suche, Ranking, Entscheidung und Kontext.')),
    section('Sprachmodell', 'Formuliert die Antworten, schreibt Folgefragen und Umformulierungen und erzeugt beim Einlesen die Frage-Varianten.',
      ...providerRows('llm'),
      setRow('Temperatur', temperature())),
    section('Embeddings', 'Wandeln Texte in Vektoren für die Suche. Ein anderes Modell heißt: alles wird neu eingebettet. Tipp: Venice bietet mit text-embedding-bge-m3 dasselbe Modell wie lokal bge-m3.',
      ...providerRows('embedding'),
      `${f.embedding.anbieter}:${f.embedding.modell}` !== savedEmbedding
        ? h('div', { class: 'hint bad' }, 'Nach dem Speichern muss alles neu eingelesen werden.')
        : null),
    section('Suche & Ranking', null,
      check(su, 'hybrid', 'Hybride Suche', 'Vektorsuche plus Stichwortsuche (BM25), per Reciprocal Rank Fusion zusammengeführt. Findet auch Namen, Nummern und Fachbegriffe.'),
      setRow('Reranker', h('select', { onchange: (e) => { su.reranker = e.target.value; renderSettings(); } },
        Object.entries(meta.reranker).map(([id, name]) => h('option', { value: id, selected: id === su.reranker }, name)))),
      su.reranker === 'lokal' ? setRow('Reranker-Modell',
        h('select', { onchange: (e) => { su.reranker_modell = e.target.value; renderSettings(); } },
          meta.reranker_modelle.map((m) => h('option', { value: m.id, selected: m.id === su.reranker_modell }, m.name))),
        rerankModel?.bereit
          ? h('span', { class: 'hint ok' }, 'heruntergeladen, bereit')
          : h('button', {
              class: 'btn small', type: 'button',
              onclick: async () => {
                await runTask('/api/reranker/laden', { body: { modell: su.reranker_modell }, title: 'Reranker wird geladen …', summary: () => 'Reranker ist bereit' }).catch(() => {});
                const fresh = await api('/api/einstellungen');
                state.settings.reranker_modelle = fresh.reranker_modelle;
                renderSettings();
              },
            }, 'Jetzt herunterladen')) : null,
      su.reranker === 'lokal' ? h('p', { class: 'hint' }, 'Ein Cross-Encoder liest Frage und Text zusammen: deutlich genauer als der reine Vektorvergleich, läuft lokal in unter einer Sekunde. Wird einmalig heruntergeladen.') : null,
      su.reranker === 'llm' ? h('p', { class: 'hint' }, 'Eine zusätzliche Anfrage ans Sprachmodell pro Frage: genau, aber langsamer und bei externen Anbietern kostenpflichtig.') : null,
      setRow('Kontext (Top-K)', num(su, 'top_k', { min: 1, max: 12 }), h('span', { class: 'hint' }, 'Treffer, die das Sprachmodell als Quellen bekommt')),
      setRow('Kandidaten', num(su, 'kandidaten', { min: 3, max: 50 }), h('span', { class: 'hint' }, 'Treffer aus der Suche, die gerankt werden')),
      check(su, 'umformulieren', 'Bei unsicherem Treffer umformulieren', 'Das Sprachmodell schreibt 3 Fassungen der Frage, dann wird erneut gesucht.'),
      h('div', { class: 'thresholds' },
        h('p', { class: 'hint' }, `Schwellen für ${MODE[mode]} (Relevanz 0–1). Jeder Reranker hat eigene Werte.`),
        slider('antwort', 'Antworten ab'),
        slider('rueckfrage', 'Nachfragen ab'),
        h('div', {}, h('button', {
          class: 'btn small ghost', type: 'button',
          onclick: () => { su.schwellen[mode] = clone(meta.standard.suche.schwellen[mode]); renderSettings(); },
        }, 'Standardwerte')))),
    section('Einlesen', 'Gilt beim nächsten Einlesen. Andere Abschnittsgrößen heißen: Dokumente werden neu zerlegt.',
      setRow('Abschnittsgröße', num(f.dokumente, 'chunk_groesse', { min: 200, max: 4000, step: 100 }), h('span', { class: 'hint' }, 'Zeichen pro Abschnitt')),
      setRow('Überlappung', num(f.dokumente, 'ueberlappung', { min: 0, max: 1000, step: 50 }), h('span', { class: 'hint' }, 'Zeichen, die benachbarte Abschnitte teilen')),
      setRow('Varianten pro FAQ', num(su, 'varianten', { min: 0, max: 10 }), h('span', { class: 'hint' }, 'gilt für neue und geänderte Einträge'))),
    window.sprache?.einstellungenAbschnitt({ form: f, keys: state.formKeys, meta, neuZeichnen: renderSettings }),
    section('Persona', 'So stellt sich das Sprachmodell vor. Die Regeln (nur aus den Quellen antworten, Quellen angeben) hängt das System immer an.',
      h('textarea', { class: 'persona', oninput: (e) => (f.persona = e.target.value) }, f.persona)),
    h('div', { class: 'save-bar' },
      h('span', { class: 'hint', id: 'save-hint' }),
      h('button', { class: 'btn ghost', type: 'button', onclick: loadSettings }, 'Verwerfen'),
      h('button', { class: 'btn primary', type: 'submit' }, 'Speichern')),
  );
}

async function saveSettings(e) {
  e.preventDefault();
  const patch = clone(state.form);
  delete patch.schluessel;
  if (Object.keys(state.formKeys).length) patch.schluessel = state.formKeys;
  const hint = $('#save-hint');
  if (!patch.llm.modell || !patch.embedding.modell) {
    hint.className = 'hint bad';
    hint.textContent = 'Bitte für Sprachmodell und Embeddings ein Modell angeben.';
    return;
  }
  try {
    const r = await api('/api/einstellungen', { method: 'PUT', body: patch });
    state.settings.werte = r.werte;
    state.form = clone(r.werte);
    state.formKeys = {};
    await refreshStatus();
    renderSettings();
    if (r.neu_einlesen) {
      const t = toastStart('');
      t.done('Gespeichert. Das Wissen muss neu eingelesen werden.',
        h('button', {
          class: 'btn small primary', type: 'button', style: 'margin-top:8px',
          onclick: (ev) => { ev.stopPropagation(); runTask('/api/einlesen').catch(() => {}); },
        }, 'Jetzt einlesen'));
    } else {
      const fresh = $('#save-hint');
      fresh.className = 'hint ok';
      fresh.textContent = 'Gespeichert.';
      setTimeout(() => (fresh.textContent = ''), 2500);
    }
  } catch (err) {
    hint.className = 'hint bad';
    hint.textContent = err.message;
  }
}

// ---------- Navigation ----------

function route() {
  const view = location.hash.slice(1) || 'chat';
  document.querySelectorAll('.view').forEach((v) => (v.hidden = v.id !== `view-${view}`));
  document.querySelectorAll('.sidebar a').forEach((a) => a.classList.toggle('active', a.dataset.view === view));
  hideTip();
  if (view === 'wissen') setTab(state.tab);
  if (view === 'karte') {
    if (!state.mapQuery) {
      const lastAsked = [...state.messages].reverse().find((m) => m.rolle === 'boss' && m.frage);
      if (lastAsked) state.mapQuery = lastAsked.frage;
    }
    loadMap();
  }
  if (view === 'offen') loadOpen();
  window.sprache?.sichtbar(view === 'sprache');
  if (view === 'einstellungen') loadSettings();
  if (view === 'chat') {
    renderMessages({ scroll: false });
    renderInspector();
    $('#chat-input').focus();
  }
}

function init() {
  $('#chat-form').addEventListener('submit', (e) => {
    e.preventDefault();
    send($('#chat-input').value);
  });
  $('#quick').addEventListener('click', (e) => {
    const reply = e.target.closest('[data-reply]')?.dataset.reply;
    if (reply) send(reply);
  });
  $('#chat-new').addEventListener('click', () => {
    if (state.busy) return;
    api(`/api/chat/${state.sessionId}`, { method: 'DELETE' }).catch(() => {});
    state.sessionId = crypto.randomUUID();
    state.messages = [];
    state.selected = null;
    renderMessages();
    renderInspector();
  });
  document.querySelectorAll('.tab').forEach((b) => b.addEventListener('click', () => setTab(b.dataset.tab)));
  $('#kb-filter').addEventListener('input', renderKnowledge);
  $('#kb-add').addEventListener('click', () => { state.kbEditing = 'neu'; renderKnowledge(); });
  $('#kb-ingest').addEventListener('click', async () => {
    await runTask('/api/einlesen').catch(() => {});
    state.sources = null;
    setTab(state.tab);
  });
  $('#src-path-form').addEventListener('submit', (e) => {
    e.preventDefault();
    const path = $('#src-path').value.trim();
    if (path) addPathSource($('#src-type').value, path).then(() => ($('#src-path').value = '')).catch(() => {});
  });
  $('#src-browse').addEventListener('click', () => {
    $('#browser').showModal();
    browse(state.browserPath);
  });
  $('#browser-take').addEventListener('click', () => {
    $('#browser').close();
    addPathSource('ordner', state.browserPath).catch(() => {});
  });
  setupUpload();
  $('#map-form').addEventListener('submit', (e) => {
    e.preventDefault();
    loadMap($('#map-input').value.trim());
  });
  $('#map-clear').addEventListener('click', () => {
    state.mapPinned = null;
    loadMap('');
  });
  $('#open-reload').addEventListener('click', loadOpen);
  $('#settings-form').addEventListener('submit', saveSettings);
  setupMapEvents();
  let resizeTimer;
  addEventListener('resize', () => {
    clearTimeout(resizeTimer);
    resizeTimer = setTimeout(() => { if (state.map && !$('#view-karte').hidden) renderMap(); }, 120);
  });
  addEventListener('hashchange', route);

  refreshStatus().then(() => {
    renderMessages();
    renderInspector();
    route();
  });
}

// Brücke für ui/sprache.js: Nachrichten sehen dort genauso aus wie im Chat
window.fdb = { renderMessage, h, fill, $, api, spinner, secs };

init();
