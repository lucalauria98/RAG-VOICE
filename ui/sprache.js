'use strict';
/* Tab „Sprache“: Gespräch per WebRTC (Mikrofon rein, Antwort raus), Anzeige über Server-Sent Events.
   Alles läuft über Port 8000 (/api/voice/…). Nachrichten werden mit renderMessage aus app.js gezeichnet. */
(() => {
  const { renderMessage, h, fill, $, api, spinner } = window.fdb;

  const v = {
    dienst: null, // Antwort von /api/voice/status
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
    $('#voice-hint').textContent =
      v.zustand === 'zuhoeren' ? 'Zuhören … sprich deine Frage. Die Antwort wird vorgelesen.'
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
      case 'getrennt': system('Gespräch beendet'); break;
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

  function sichtbar(an) {
    v.sichtbar = an;
    clearInterval(v.poll);
    if (an) {
      statusLaden();
      renderItems();
      v.poll = setInterval(() => { if (v.zustand === 'getrennt') statusLaden(); }, 3000);
    }
  }

  $('#voice-main').addEventListener('click', () => (v.zustand === 'getrennt' ? verbinden() : aufgelegt()));
  $('#voice-start').addEventListener('click', dienstStarten);
  addEventListener('beforeunload', () => v.pc?.close());
  window.sprache = { sichtbar };
})();
