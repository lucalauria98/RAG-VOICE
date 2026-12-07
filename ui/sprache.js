'use strict';
/* Tab „Sprache“: Gespräch per WebRTC (Mikrofon rein, Antwort raus), Anzeige über Server-Sent Events.
   Alles läuft über Port 8000 (/api/voice/…). Nachrichten werden mit renderMessage aus app.js gezeichnet. */
(() => {
  const { renderMessage, h, fill, $, api, spinner } = window.fdb;

  const v = {
    dienst: null, // Antwort von /api/voice/status
    tel: null, // Antwort von /api/voice/telefon
    telBusy: false,
    zustand: 'getrennt', // getrennt | verbindet | zuhoeren
    sitzung: null,
    pc: null, stream: null, audio: null, quelle: null, ctx: null, analyser: null, raf: 0,
    events: null, items: [], aktuell: null, poll: 0, sichtbar: false,
  };

  // ---------- Anzeige ----------

  function system(text) {
    v.items.push({ art: 'system', text });
  }

  function itemView(it) {
    if (it.art === 'system') return h('div', { class: 'voice-system' }, it.text);
    if (it.art === 'du') return h('div', { class: 'voice-item' }, h('div', { class: 'msg du' }, it.text));
    const m = it.msg;
    return h('div', { class: 'voice-item' },
      renderMessage(m),
      m.gesprochen ? h('details', { class: 'voice-note' }, h('summary', {}, 'gesprochen'), m.gesprochen) : null,
      m.barge ? h('div', { class: 'voice-note barge' }, 'unterbrochen (Barge-in)') : null);
  }

  function renderItems() {
    const box = $('#voice-messages');
    const unten = box.scrollHeight - box.scrollTop - box.clientHeight < 80;
    fill(box, v.items.map(itemView));
    if (unten) $('#view-sprache').scrollTop = $('#view-sprache').scrollHeight;
  }

  function renderKopf() {
    const d = v.dienst;
    const lauft = d?.dienst === 'laeuft';
    const pill = $('#voice-pill');
    const texte = { laeuft: 'Dienst läuft', startet: 'Dienst startet …', gestoppt: 'Dienst gestoppt', fehler: 'Dienst-Fehler' };
    fill(pill, d ? [spinner_if(d.dienst === 'startet'), texte[d.dienst] ?? d.dienst, d.extern ? ' · extern: Mistral' : ''] : 'Prüfe Dienst …');
    $('#voice-start').hidden = !d || lauft || d.dienst === 'startet';
    const main = $('#voice-main');
    main.disabled = !lauft && v.zustand === 'getrennt';
    main.classList.toggle('live', v.zustand !== 'getrennt');
    main.textContent = { getrennt: 'Verbinden', verbindet: 'Verbinde …', zuhoeren: 'Auflegen' }[v.zustand];
    if (v.zustand === 'verbindet') main.disabled = true;
    $('#nav-sprache').hidden = v.zustand !== 'zuhoeren';
    const tel = v.tel, anruf = !!tel?.laeuft;
    const call = $('#voice-call');
    call.hidden = !tel?.aktiv;
    call.disabled = v.telBusy || v.zustand !== 'getrennt' || (!anruf && !tel?.bereit);
    call.classList.toggle('live', anruf);
    call.textContent = anruf ? 'Auflegen (Telefon)' : v.telBusy ? 'Wähle …' : 'Mich anrufen';
    call.title = !anruf && tel && !tel.bereit ? tel.fehlt.join('; ') : '';
    if (anruf) main.disabled = true;
    $('#voice-hint').textContent =
      anruf ? `Telefon: Anruf an …${tel.ziel_ende} läuft. Sprich ins Handy, das Gespräch erscheint hier.`
      : tel?.aktiv && !tel.bereit && v.zustand === 'getrennt' ? `Telefon nicht bereit: ${tel.fehlt.join('; ')}.`
      : v.zustand === 'zuhoeren' ? 'Zuhören … sprich deine Frage. Die Antwort wird vorgelesen.'
      : d?.meldung ? d.meldung
      : d?.extern ? 'Spracherkennung und Stimme laufen über Mistral (extern); das Mikrofon wird nur während eines Gesprächs genutzt.'
      : '';
  }
  const spinner_if = (on) => (on ? spinner() : null);

  async function statusLaden() {
    try {
      v.dienst = await api('/api/voice/status');
    } catch {
      v.dienst = { dienst: 'fehler', meldung: 'RAG-Server antwortet nicht.' };
    }
    try { v.tel = await api('/api/voice/telefon'); } catch { v.tel = null; }
    renderKopf();
  }

  // ---------- Ereignisse vom Server ----------

  function neueAntwort() {
    const msg = { rolle: 'boss', pending: true, trace: [], statusText: 'denkt nach …', phase: null, stream: '', rerender: renderItems };
    v.aktuell = msg;
    v.items.push({ art: 'boss', msg });
    return msg;
  }

  function ereignis(ev) {
    switch (ev.typ) {
      case 'frage':
        v.items.push({ art: 'du', text: ev.text });
        neueAntwort();
        break;
      case 'schritt': {
        const m = v.aktuell;
        if (!m?.pending) break;
        if (ev.schritt === 'status') { m.statusText = ev.text; m.phase = ev.phase; } else m.trace.push(ev);
        break;
      }
      case 'fertig': {
        const m = v.aktuell ?? neueAntwort();
        Object.assign(m, { pending: false, text: ev.antwort, frage: ev.frage, ergebnis: ev.ergebnis, quellen: ev.quellen, wartet: ev.wartet_auf_ja_nein, zeit: ev.t });
        break;
      }
      case 'fehler': {
        const m = v.aktuell ?? neueAntwort();
        Object.assign(m, { pending: false, fehler: ev.meldung });
        break;
      }
      case 'gesprochen':
        if (v.aktuell) v.aktuell.gesprochen = ev.text;
        break;
      case 'barge_in':
        if (v.aktuell) v.aktuell.barge = true; else system('Unterbrochen');
        break;
      case 'verbunden': system('Verbunden'); break;
      case 'anruf': system({ waehlt: 'Wähle …', klingelt: 'Es klingelt …', angenommen: 'Angenommen' }[ev.zustand] ?? 'Anruf'); break;
      case 'getrennt':
        system(ev.grund ? `Anruf beendet: ${ev.grund}${ev.meldung ? ` (${ev.meldung})` : ''}` : 'Gespräch beendet');
        if (v.tel?.laeuft) setTimeout(() => { v.events?.close(); statusLaden(); }, 1500);
        break;
      default: return;
    }
    renderItems();
  }

  function abonnieren(sitzung) {
    v.events = new EventSource(`/api/voice/ereignisse?sitzung=${encodeURIComponent(sitzung)}`); // verbindet sich selbst neu, ohne Doppelte (Last-Event-ID)
    v.events.onmessage = (e) => { try { ereignis(JSON.parse(e.data)); } catch { /* kaputte Zeile ignorieren */ } };
  }

  // ---------- WebRTC ----------

  function pegel() {
    if (!v.analyser) return;
    const d = new Uint8Array(v.analyser.fftSize);
    v.analyser.getByteTimeDomainData(d);
    let max = 0;
    for (const x of d) max = Math.max(max, Math.abs(x - 128));
    $('#voice-level').style.width = `${Math.min(100, (max / 128) * 160)}%`;
    v.raf = requestAnimationFrame(pegel);
  }

  async function iceFertig(pc) {
    if (pc.iceGatheringState === 'complete') return;
    await new Promise((resolve) => {
      const fertig = () => { if (pc.iceGatheringState === 'complete') { pc.removeEventListener('icegatheringstatechange', fertig); resolve(); } };
      pc.addEventListener('icegatheringstatechange', fertig);
      setTimeout(resolve, 3000); // lokal geht das sofort; sonst nicht ewig warten
    });
  }

  async function verbinden() {
    v.zustand = 'verbindet';
    renderKopf();
    try {
      v.stream = await navigator.mediaDevices.getUserMedia({ audio: { echoCancellation: true, noiseSuppression: true, autoGainControl: true } });
      v.sitzung = `voice-${crypto.randomUUID().slice(0, 8)}`;
      v.items = [];
      v.aktuell = null;
      abonnieren(v.sitzung);

      v.ctx = new AudioContext();
      v.quelle = v.ctx.createMediaStreamSource(v.stream);
      v.analyser = v.ctx.createAnalyser();
      v.quelle.connect(v.analyser);
      pegel();

      const pc = (v.pc = new RTCPeerConnection({ iceServers: [] })); // lokal: keine STUN-Server
      v.audio = new Audio();
      v.audio.autoplay = true;
      pc.ontrack = (e) => { v.audio.srcObject = e.streams[0] ?? new MediaStream([e.track]); v.audio.play().catch(() => {}); };
      v.stream.getTracks().forEach((t) => pc.addTrack(t, v.stream));
      pc.createDataChannel('chat');
      pc.onconnectionstatechange = () => {
        if (pc !== v.pc) return;
        if (pc.connectionState === 'connected') { v.zustand = 'zuhoeren'; renderKopf(); }
        if (['failed', 'closed', 'disconnected'].includes(pc.connectionState)) { aufgelegt(); }
      };
      await pc.setLocalDescription(await pc.createOffer());
      await iceFertig(pc);
      const res = await fetch('/api/voice/offer', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ sdp: pc.localDescription.sdp, type: pc.localDescription.type, request_data: { sitzung: v.sitzung } }),
      });
      if (!res.ok) {
        let detail = `${res.status}`;
        try { const j = await res.json(); detail = typeof j.detail === 'string' ? j.detail : detail; } catch { /* kein JSON */ }
        throw new Error(detail);
      }
      const antwort = await res.json();
      await pc.setRemoteDescription({ type: antwort.type, sdp: antwort.sdp });
    } catch (e) {
      const text = e.name === 'NotAllowedError' ? 'Mikrofon nicht erlaubt.' : e.message;
      aufgelegt();
      system(`Verbindung fehlgeschlagen: ${text}`);
      renderItems();
    }
  }

  function aufgelegt() {
    cancelAnimationFrame(v.raf);
    v.pc?.close();
    v.stream?.getTracks().forEach((t) => t.stop());
    v.ctx?.close().catch(() => {});
    if (v.audio) v.audio.srcObject = null;
    v.pc = v.stream = v.ctx = v.analyser = v.quelle = v.audio = null;
    setTimeout(() => { if (!v.pc) v.events?.close(); }, 1500); // „getrennt“ vom Dienst noch abwarten
    $('#voice-level').style.width = '0';
    v.zustand = 'getrennt';
    statusLaden();
    renderKopf();
  }

  // ---------- Start ----------

  async function dienstStarten() {
    const knopf = $('#voice-start');
    knopf.disabled = true;
    fill($('#voice-pill'), spinner(), 'Dienst startet …');
    try { v.dienst = await api('/api/voice/start', { method: 'POST' }); } catch (e) { v.dienst = { dienst: 'fehler', meldung: e.message }; }
    knopf.disabled = false;
    renderKopf();
  }

  async function anrufen() {
    v.telBusy = true;
    renderKopf();
    try {
      if (v.tel?.laeuft) {
        await api('/api/voice/auflegen', { method: 'POST' });
      } else {
        v.events?.close();
        const r = await api('/api/voice/anruf', { method: 'POST' });
        system(`Rufe …${v.tel.ziel_ende} an`);
        abonnieren(r.sitzung);
      }
    } catch (e) {
      system(`Anruf nicht möglich: ${e.message}`);
      renderItems();
    }
    v.telBusy = false;
    await statusLaden();
  }

  function sichtbar(an) {
    v.sichtbar = an;
    clearInterval(v.poll);
    if (an) {
      statusLaden();
      renderItems();
      v.poll = setInterval(() => { if (v.zustand === 'getrennt') statusLaden(); }, v.tel?.laeuft ? 1500 : 3000);
    }
  }

  $('#voice-main').addEventListener('click', () => (v.zustand === 'getrennt' ? verbinden() : aufgelegt()));
  $('#voice-start').addEventListener('click', dienstStarten);
  $('#voice-call').addEventListener('click', anrufen);
  addEventListener('beforeunload', () => v.pc?.close());
  // ---------- Einstellungen (Abschnitt „Sprache“ im Tab Einstellungen) ----------

  const sx = { stimmen: null, fehler: '', laedt: false, probe: null };

  /** Baut den Abschnitt aus dem Formularzustand von app.js: ctx = {form, keys, meta, neuZeichnen}. */
  function einstellungenAbschnitt(ctx) {
    const f = ctx.form.stimme;
    const key = ctx.form.schluessel.mistral ?? {};
    const zeile = (label, ...ctl) => h('div', { class: 'set-row' }, h('label', {}, label), h('div', { class: 'set-ctl' }, ...ctl));
    const text = (obj, k, extra = {}) => h('input', { type: 'text', value: obj[k], autocomplete: 'off', ...extra, oninput: (e) => (obj[k] = e.target.value) });
    const zahl = (obj, k, attrs) => h('input', { type: 'number', value: obj[k], ...attrs, oninput: (e) => (obj[k] = Number(e.target.value)) });
    const haken = (obj, k, label, klein) => h('label', { class: 'check' },
      h('input', { type: 'checkbox', checked: obj[k], onchange: (e) => { obj[k] = e.target.checked; } }),
      h('span', {}, label, klein ? h('small', {}, klein) : null));

    const stimmenLaden = async () => {
      sx.laedt = true; sx.fehler = ''; ctx.neuZeichnen();
      try {
        sx.stimmen = (await api('/api/voice/stimmen')).stimmen;
      } catch (e) {
        sx.fehler = e.message;
      }
      sx.laedt = false; ctx.neuZeichnen();
    };
    const probe = async () => {
      if (!f.stimme) return;
      sx.fehler = '';
      try {
        const res = await fetch('/api/voice/hoerprobe', {
          method: 'POST', headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ stimme: f.stimme, text: f.saetze.begruessung, modell: f.tts_modell }),
        });
        if (!res.ok) throw new Error((await res.json().catch(() => ({}))).detail || `Fehler ${res.status}`);
        sx.probe?.pause();
        sx.probe = new Audio(URL.createObjectURL(await res.blob()));
        await sx.probe.play();
      } catch (e) {
        sx.fehler = e.message; ctx.neuZeichnen();
      }
    };

    const liste = sx.stimmen ?? (f.stimme ? [{ id: f.stimme, name: f.stimme_name || f.stimme }] : []);
    const auswahl = h('select', {
      onchange: (e) => {
        const st = liste.find((x) => x.id === e.target.value);
        f.stimme = st?.id ?? ''; f.stimme_name = st?.name ?? '';
      },
    }, h('option', { value: '' }, '– keine gewählt –'),
      liste.map((st) => h('option', { value: st.id, selected: st.id === f.stimme },
        st.name + (st.sprache ? ` (${st.sprache})` : ''))));

    const sektion = (...rows) => h('section', { class: 'card set-section' },
      h('h2', {}, 'Sprache ', h('span', { class: 'status-badge extern' }, 'extern')),
      h('p', { class: 'muted small' },
        'Sprachdienst (Tab „Sprache“): Mistral wandelt Sprache in Text und zurück. Mikrofon-Audio und die Antworttexte gehen dafür an Mistral, nicht an dein lokales Modell. Änderungen gelten ab dem nächsten Gespräch.'),
      ...rows);

    const sprache = sektion(
      zeile('Mistral-API-Key',
        h('input', {
          type: 'password', autocomplete: 'off', value: ctx.keys.mistral ?? '',
          placeholder: key.gesetzt
            ? (key.aus_umgebung ? 'aus Umgebungsvariable MISTRAL_API_KEY' : `gespeichert (…${key.ende || '••••'})`)
            : 'Key eingeben oder Umgebungsvariable MISTRAL_API_KEY',
          oninput: (e) => (ctx.keys.mistral = e.target.value),
        }),
        key.gesetzt && !key.aus_umgebung
          ? h('button', { class: 'btn small ghost', type: 'button',
              onclick: () => { ctx.keys.mistral = ''; ctx.form.schluessel.mistral = { gesetzt: false }; ctx.neuZeichnen(); } }, 'Entfernen')
          : null),
      zeile('Stimme', auswahl,
        h('button', { class: 'btn small', type: 'button', disabled: sx.laedt, onclick: stimmenLaden }, sx.laedt ? 'Lädt …' : 'Stimmen laden'),
        h('button', { class: 'btn small', type: 'button', disabled: !f.stimme, onclick: probe }, 'Hörprobe')),
      h('p', { class: 'hint' }, 'Stimmen laden und Hörprobe nutzen den gespeicherten Key und Text – ein neuer Key oder Satz erst nach „Speichern“. Jede neue Hörprobe kostet einen kleinen Mistral-Aufruf.'),
      sx.fehler ? h('div', { class: 'hint bad' }, sx.fehler) : null,
      zeile('Sprache', text(f, 'sprache', { style: 'max-width:90px', placeholder: 'de' })),
      zeile('Sprachausgabe-Modell', text(f, 'tts_modell', { placeholder: 'voxtral-mini-tts-3' })),
      zeile('Spracherkennung-Modell', text(f, 'stt_modell', { placeholder: 'leer = Standard' })),
      zeile('Begrüßung', text(f.saetze, 'begruessung')),
      zeile('Füllsatz', text(f.saetze, 'fuellsatz')),
      zeile('Bei Fehler', text(f.saetze, 'fehler')),
      zeile('Notfallsatz', text(f.saetze, 'notfall')),
      h('p', { class: 'hint' }, 'Der Notfallsatz wird einmal vorab als Audio erzeugt und kommt, wenn Mistral kein Budget mehr hat (402/429).'),
      zeile('Füllsatz nach', zahl(f, 'fuellsatz_nach_s', { min: 0, max: 10, step: 0.1 }), h('span', { class: 'hint' }, 'Sekunden Wartezeit auf die Antwort')),
      zeile('Zeitlimit', zahl(f, 'zeitlimit_s', { min: 5, max: 120, step: 1 }), h('span', { class: 'hint' }, 'Sekunden, dann Fehlersatz')),
      haken(f, 'barge_in', 'Unterbrechen erlauben (Barge-in)', 'Du kannst dem Assistenten ins Wort fallen. Ohne Kopfhörer kann Echo ihn versehentlich stoppen.'),
      zeile('Unterbrechen ab', zahl(f, 'barge_in_min_s', { min: 0, max: 3, step: 0.1 }), h('span', { class: 'hint' }, 'Sekunden Sprechen, die nötig sind (höher = weniger Echo-Fehlauslösung)')),
      haken(f.dienst, 'autostart', 'Sprachdienst mit der App starten', 'Gilt für „Frag den Boss.command“.'),
      zeile('Port des Dienstes', zahl(f.dienst, 'port', { min: 1024, max: 65535 }), h('span', { class: 'hint' }, 'Gilt nach Neustart des Sprachdienstes')),
    );

    // ---- Telefon (Twilio) ----
    const t = ctx.form.telefon;
    const schluessel = (name, label, platzhalter) => {
      const info = ctx.form.schluessel[name] ?? {};
      return zeile(label,
        h('input', {
          type: 'password', autocomplete: 'off', value: ctx.keys[name] ?? '',
          placeholder: info.gesetzt ? (info.aus_umgebung ? 'aus Umgebungsvariable' : `gespeichert (…${info.ende || '••••'})`) : platzhalter,
          oninput: (e) => (ctx.keys[name] = e.target.value),
        }),
        info.gesetzt && !info.aus_umgebung
          ? h('button', { class: 'btn small ghost', type: 'button',
              onclick: () => { ctx.keys[name] = ''; ctx.form.schluessel[name] = { gesetzt: false }; ctx.neuZeichnen(); } }, 'Entfernen')
          : null);
    };
    const telefon = h('section', { class: 'card set-section' },
      h('h2', {}, 'Telefon ', h('span', { class: 'status-badge extern' }, 'extern')),
      h('p', { class: 'muted small' },
        'Die App ruft deine Handynummer an (Twilio, USA) und du sprichst mit dem Boss am Telefon. Das Gespräch läuft über Twilio und den Tunnel (ngrok), zusätzlich zu Mistral. Es wird immer nur die hier eingetragene Nummer angerufen. Anrufe kosten Geld: Twilio-Ausgabelimit im Konto setzen.'),
      haken(t, 'aktiv', 'Telefon aktivieren', 'Öffnet einen eigenen Port (nur 127.0.0.1) für den Tunnel. Gilt nach Neustart des Sprachdienstes.'),
      schluessel('twilio_sid', 'Twilio Account-SID', 'AC…'),
      schluessel('twilio_token', 'Twilio Auth-Token', 'Token eingeben'),
      zeile('Deine Handynummer', text(t, 'ziel_nummer', { placeholder: '+491701234567' })),
      zeile('Absendernummer', text(t, 'absender_nummer', { placeholder: 'Twilio-Nummer, z. B. +1…' })),
      zeile('Tunnel-Adresse', text(t, 'tunnel_url', { placeholder: 'https://name.ngrok-free.app' })),
      h('p', { class: 'hint' }, `Tunnel starten mit: ngrok http ${t.port}  (mit fester Gratis-Domain: ngrok http --url=name.ngrok-free.app ${t.port}). Nur dieser Port wird veröffentlicht, nie die App selbst.`),
      zeile('Maximale Dauer', zahl(t, 'max_minuten', { min: 1, max: 15 }), h('span', { class: 'hint' }, 'Minuten pro Anruf, danach legt Twilio auf')),
      zeile('Telefon-Port', zahl(t, 'port', { min: 1024, max: 65535 })),
    );
    return [sprache, telefon];
  }

  window.sprache = { sichtbar, einstellungenAbschnitt };
})();
