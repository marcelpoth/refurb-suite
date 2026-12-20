/* Guided functional test. Each step collects {result, note}; the lot is POSTed to the API. */
(() => {
  const tag = document.body.dataset.tag;
  const app = document.getElementById('app');
  const overlay = document.getElementById('overlay');
  const results = {};
  const startedAt = new Date().toISOString();

  // What the bench agent found decides which steps make sense: a desktop has no battery, lid or built-in keyboard,
  // and only gets the webcam / wireless steps when such hardware was actually detected.
  const d = document.body.dataset;
  const chassis = d.chassis || '';
  const portable = ['laptop', 'tablet', 'convertible', 'notebook'].includes(chassis);
  const allInOne = chassis === 'all-in-one';
  const hasScreen = portable || allInOne;               // a desktop's monitor is bench equipment, not the product
  const hasBattery = d.battery === '1';
  const hasWebcam = d.webcam === '1' || portable;       // laptops nearly always have one even if no driver loaded
  const hasWireless = d.wlan === '1' || d.bluetooth === '1' || portable;
  results.profile = portable ? 'laptop' : allInOne ? 'all-in-one' : 'desktop';

  const allSteps = [
    { id: 'screen', title: 'Screen', when: hasScreen, text: 'Click the button, then click or press a key to cycle white, black, red, green, blue. Look for dead pixels, bright spots, lines and backlight bleed.',
      render(el) { const b = document.createElement('button'); b.textContent = 'Start colour test'; b.onclick = () => colourCycle(); el.appendChild(b); } },
    { id: 'video_out', title: 'Video outputs', when: !hasScreen, text: 'Move the monitor cable to every video output on the machine (HDMI, DisplayPort, VGA/DVI, USB-C). Each should give a picture. Note any dead or loose port.', render() {} },
    { id: 'keyboard', title: 'Keyboard', when: portable || allInOne, text: 'Press every key once. Keys light up as they register. Check for sticky or wobbly keys by feel.',
      render(el) {
        const layout = 'Escape F1 F2 F3 F4 F5 F6 F7 F8 F9 F10 F11 F12 Backquote Digit1 Digit2 Digit3 Digit4 Digit5 Digit6 Digit7 Digit8 Digit9 Digit0 Minus Equal Backspace Tab KeyQ KeyW KeyE KeyR KeyT KeyY KeyU KeyI KeyO KeyP BracketLeft BracketRight Enter CapsLock KeyA KeyS KeyD KeyF KeyG KeyH KeyJ KeyK KeyL Semicolon Quote Backslash ShiftLeft KeyZ KeyX KeyC KeyV KeyB KeyN KeyM Comma Period Slash ShiftRight ControlLeft MetaLeft AltLeft Space AltRight ControlRight ArrowLeft ArrowUp ArrowDown ArrowRight Delete Home End PageUp PageDown Insert'.split(' ');
        const grid = document.createElement('div'); grid.className = 'keys';
        const cells = {};
        layout.forEach(k => { const s = document.createElement('span'); s.textContent = k.replace(/^Key|^Digit|^Arrow/, ''); cells[k] = s; grid.appendChild(s); });
        el.appendChild(grid);
        const count = document.createElement('p'); count.className = 'progress'; count.textContent = '0 keys registered'; el.appendChild(count);
        const hit = new Set();
        const h = e => { if (!document.getElementById('step-keyboard')) { window.removeEventListener('keydown', h); return; } e.preventDefault(); hit.add(e.code); if (cells[e.code]) cells[e.code].classList.add('hit'); count.textContent = hit.size + ' keys registered'; results.keyboard_keys = [...hit]; };
        window.addEventListener('keydown', h);
      } },
    { id: 'touchpad', title: 'Touchpad / mouse', when: portable, text: 'Move the pointer over the grey area, left click, right click, and scroll. Check tap-to-click and two-finger scroll too.',
      render(el) {
        const pad = document.createElement('div'); pad.className = 'pad'; pad.textContent = 'move · click · right-click · scroll here';
        const seen = new Set(); const upd = () => pad.textContent = [...seen].join(' · ') || 'move · click · right-click · scroll here';
        pad.onmousemove = () => { seen.add('move'); upd(); };
        pad.onclick = () => { seen.add('left click'); upd(); };
        pad.oncontextmenu = e => { e.preventDefault(); seen.add('right click'); upd(); };
        pad.onwheel = e => { e.preventDefault(); seen.add('scroll'); upd(); };
        el.appendChild(pad);
      } },
    { id: 'webcam', title: 'Webcam', when: hasWebcam, text: 'You should see yourself. Check focus and that the privacy shutter, if any, opens.',
      async render(el) {
        const v = document.createElement('video'); v.className = 'cam'; v.autoplay = true; v.muted = true; v.playsInline = true; el.appendChild(v);
        try { v.srcObject = await navigator.mediaDevices.getUserMedia({ video: true }); }
        catch (e) { el.appendChild(note('Camera not available: ' + e.message + ' (missing driver, hardware switch, or the page is not on a secure origin)')); }
      } },
    { id: 'microphone', title: 'Microphone', when: portable || allInOne, text: 'Speak. The bar should move.',
      async render(el) {
        const m = document.createElement('div'); m.className = 'meter'; const i = document.createElement('i'); m.appendChild(i); el.appendChild(m);
        try {
          const s = await navigator.mediaDevices.getUserMedia({ audio: true });
          const ctx = new AudioContext(); const src = ctx.createMediaStreamSource(s); const an = ctx.createAnalyser(); an.fftSize = 512; src.connect(an);
          const buf = new Uint8Array(an.frequencyBinCount);
          const loop = () => { if (!document.getElementById('step-microphone')) { s.getTracks().forEach(t => t.stop()); return; } an.getByteTimeDomainData(buf); let peak = 0; for (const x of buf) peak = Math.max(peak, Math.abs(x - 128)); i.style.width = Math.min(100, peak * 1.6) + '%'; requestAnimationFrame(loop); };
          loop();
        } catch (e) { el.appendChild(note('Microphone not available: ' + e.message)); }
      } },
    { id: 'speakers', title: portable || allInOne ? 'Speakers' : 'Audio jacks', text: 'Play left, then right. Listen for crackle and that each side plays.',
      render(el) {
        const row = document.createElement('div'); row.className = 'toolbar';
        [['Left', -1], ['Right', 1], ['Both', 0]].forEach(([label, pan]) => { const b = document.createElement('button'); b.textContent = '▶ ' + label; b.onclick = () => tone(pan); row.appendChild(b); });
        el.appendChild(row);
      } },
    { id: 'ports', title: 'USB and other ports', text: portable ? 'Plug any USB stick into every USB port in turn; it should register each time. Also check the charger port, HDMI/DP, audio jack, SD slot and Ethernet by hand.' : 'Plug any USB stick into every USB port, front and back, in turn; it should register each time. Check the Ethernet port and the audio jacks too. Count ports that are loose or dead.',
      render(el) {
        const p = document.createElement('p'); p.className = 'progress'; el.appendChild(p);
        const seen = new Set();
        const poll = async () => { if (!document.getElementById('step-ports')) return; try { if (navigator.usb) { const d = await navigator.usb.getDevices(); d.forEach(x => seen.add(x.serialNumber || x.productName || x.productId)); } } catch (e) {} p.textContent = seen.size ? 'USB devices seen: ' + seen.size : 'Browser cannot list USB devices here; count the ports by hand.'; results.usb_devices_seen = seen.size; setTimeout(poll, 1000); };
        poll();
      } },
    { id: 'charging', title: 'Charger and battery', when: hasBattery, text: 'Plug in the charger. The status below should change to charging.',
      async render(el) {
        const p = document.createElement('p'); p.className = 'progress'; el.appendChild(p);
        if (!navigator.getBattery) { p.textContent = 'No battery API in this browser: check the charging LED instead.'; return; }
        const b = await navigator.getBattery();
        const upd = () => { p.textContent = `Battery ${Math.round(b.level * 100)} %, ${b.charging ? 'CHARGING' : 'not charging'}`; results.charging_detected = results.charging_detected || b.charging; };
        b.onchargingchange = upd; b.onlevelchange = upd; upd();
      } },
    { id: 'wireless', title: 'Wi-Fi and Bluetooth', when: hasWireless, text: 'The agent recorded which radios exist. Confirm Wi-Fi sees networks (the bench agent checks this on boot).', render() {} },
    { id: 'power', title: 'Power, fans and noise', when: !portable, text: 'Listen with the side panel on: fans should spin up quietly, no rattling, grinding or coil whine. Power button and LED work. Note loose panels or missing screws.', render() {} },
    { id: 'cosmetic', title: 'Cosmetics', text: portable
        ? 'Lid, palm rest, hinges (should hold at any angle), rubber feet, screen bezel, scratches, dents, missing keys. Write what you see in the note. This decides the grade.'
        : 'Case panels, front bezel, feet, drive bay covers, dust inside, scratches, dents, stickers, yellowing. Write what you see in the note. This decides the grade.', render() {} },
  ];
  const steps = allSteps.filter(s => s.when === undefined || s.when);

  function note(t) { const p = document.createElement('p'); p.className = 'progress'; p.textContent = t; return p; }

  function tone(pan) {
    const ctx = new AudioContext(); const o = ctx.createOscillator(); const g = ctx.createGain(); const p = ctx.createStereoPanner();
    o.frequency.value = 440; g.gain.value = 0.3; p.pan.value = pan; o.connect(g).connect(p).connect(ctx.destination); o.start(); o.stop(ctx.currentTime + 1.2);
  }

  function colourCycle() {
    const colours = ['#fff', '#000', '#f00', '#0f0', '#00f', '#888'];
    let i = 0; overlay.hidden = false; overlay.style.background = colours[0]; overlay.textContent = 'click or press a key for next colour';
    document.documentElement.requestFullscreen?.().catch(() => {});
    const next = () => { i++; if (i >= colours.length) { overlay.hidden = true; document.exitFullscreen?.().catch(() => {}); overlay.onclick = null; window.removeEventListener('keydown', kh); return; } overlay.style.background = colours[i]; overlay.style.color = i === 1 ? '#444' : '#888'; };
    const kh = e => { e.preventDefault(); next(); };
    overlay.onclick = next; window.addEventListener('keydown', kh);
  }

  let idx = 0;
  function show() {
    app.innerHTML = '';
    if (idx >= steps.length) return finish();
    const s = steps[idx];
    const el = document.createElement('section'); el.className = 'step'; el.id = 'step-' + s.id;
    el.innerHTML = `<div class="progress">Step ${idx + 1} of ${steps.length}</div><h2>${s.title}</h2><p>${s.text}</p>`;
    const body = document.createElement('div'); el.appendChild(body);
    const v = document.createElement('div'); v.className = 'verdict';
    const noteIn = document.createElement('input'); noteIn.placeholder = 'note (optional)';
    [['pass', 'Pass'], ['fail', 'Fail'], ['skip', 'Skip']].forEach(([r, label]) => { const b = document.createElement('button'); b.className = r; b.textContent = label; b.onclick = () => { results[s.id] = { result: r, note: noteIn.value || undefined }; idx++; show(); }; v.appendChild(b); });
    v.appendChild(noteIn); el.appendChild(v);
    if (idx > 0) { const back = document.createElement('button'); back.textContent = '← back'; back.className = 'skip'; back.onclick = () => { idx--; show(); }; v.appendChild(back); }
    app.appendChild(el);
    Promise.resolve(s.render(body)).catch(e => body.appendChild(note(String(e))));
  }

  async function finish() {
    const failed = steps.filter(s => results[s.id]?.result === 'fail');
    const status = failed.length ? 'fail' : 'pass';
    const summary = failed.length ? 'Failed: ' + failed.map(s => s.title + (results[s.id].note ? ` (${results[s.id].note})` : '')).join(', ') : 'All functional checks passed' + (results.cosmetic?.note ? '. Cosmetics: ' + results.cosmetic.note : '');
    app.innerHTML = `<div class="big-result ${status}">${status.toUpperCase()}</div><p class="progress">Sending to inventory…</p>`;
    try {
      const r = await fetch('/api/ingest/test', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ asset_tag: tag, kind: 'functional', status, started_at: startedAt, finished_at: new Date().toISOString(), summary, results }) });
      const j = await r.json();
      app.innerHTML += `<ul class="summary">${steps.map(s => `<li>${results[s.id]?.result === 'pass' ? '✅' : results[s.id]?.result === 'fail' ? '❌' : '⏭'} ${s.title} ${results[s.id]?.note ? '— ' + results[s.id].note : ''}</li>`).join('')}</ul><p class="progress">Saved. Device ${j.asset_tag} is now <b>${j.status}</b>, suggested grade ${j.grade_suggested || '?'}.</p><p class="progress">The bench agent closes this screen in about 20 s and then reboots (pipeline) or powers off (manual run) by itself.</p><div class="toolbar"><button onclick="location.href='/devices/${tag}'">Open device</button><button onclick="location.reload()">Run again</button></div>`;
    } catch (e) { app.innerHTML += `<p class="bad">Could not save: ${e}</p>`; }
  }
  show();
})();
