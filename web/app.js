'use strict';
const $ = id => document.getElementById(id);
const el = (tag, cls, text) => { const e = document.createElement(tag); if (cls) e.className = cls; if (text != null) e.textContent = text; return e; };

/* ---- HMAC-SHA256. http 페이지에서는 브라우저의 crypto.subtle을 못 써서 직접 계산 ---- */
const K = (() => { const k = []; let n = 2; while (k.length < 64) { let p = true; for (let i = 2; i * i <= n; i++) if (n % i === 0) { p = false; break; } if (p) k.push(Math.floor((Math.cbrt(n) % 1) * 2 ** 32) | 0); n++; } return k; })();
function sha256(bytes) {
  const n = bytes.length, len = ((n + 8) >> 6) * 64 + 64, m = new Uint8Array(len), dv = new DataView(m.buffer);
  m.set(bytes); m[n] = 128; dv.setUint32(len - 8, Math.floor(n / 2 ** 29)); dv.setUint32(len - 4, (n << 3) >>> 0);
  const h = [0x6a09e667, 0xbb67ae85, 0x3c6ef372, 0xa54ff53a, 0x510e527f, 0x9b05688c, 0x1f83d9ab, 0x5be0cd19], w = new Int32Array(64);
  const r = (x, k) => (x >>> k) | (x << (32 - k));
  for (let o = 0; o < len; o += 64) {
    for (let i = 0; i < 16; i++) w[i] = dv.getInt32(o + i * 4);
    for (let i = 16; i < 64; i++) { const a = w[i - 15], b = w[i - 2]; w[i] = (w[i - 16] + (r(a, 7) ^ r(a, 18) ^ (a >>> 3)) + w[i - 7] + (r(b, 17) ^ r(b, 19) ^ (b >>> 10))) | 0; }
    let [a, b, c, d, e, f, g, q] = h;
    for (let i = 0; i < 64; i++) {
      const t = (q + (r(e, 6) ^ r(e, 11) ^ r(e, 25)) + ((e & f) ^ (~e & g)) + K[i] + w[i]) | 0;
      const u = ((r(a, 2) ^ r(a, 13) ^ r(a, 22)) + ((a & b) ^ (a & c) ^ (b & c))) | 0;
      q = g; g = f; f = e; e = (d + t) | 0; d = c; c = b; b = a; a = (t + u) | 0;
    }
    [a, b, c, d, e, f, g, q].forEach((v, i) => { h[i] = (h[i] + v) | 0; });
  }
  const out = new Uint8Array(32), od = new DataView(out.buffer); h.forEach((v, i) => od.setInt32(i * 4, v)); return out;
}
const utf8 = s => new TextEncoder().encode(s);
const hex = b => Array.from(b, x => x.toString(16).padStart(2, '0')).join('');
function hmac(key, msg) {
  let k = utf8(key); if (k.length > 64) k = sha256(k);
  const a = new Uint8Array(64 + msg.length), b = new Uint8Array(96);
  for (let i = 0; i < 64; i++) { a[i] = (k[i] || 0) ^ 0x36; b[i] = (k[i] || 0) ^ 0x5c; }
  a.set(msg, 64); b.set(sha256(a), 64); return hex(sha256(b));
}

/* ---- 연결 ---- */
const store = { get: k => { try { return localStorage.getItem(k); } catch (e) { return null; } }, set: (k, v) => { try { localStorage.setItem(k, v); } catch (e) { /* 저장 못 해도 동작 */ } } };
const clean = s => (s || '').toLowerCase().replace(/[^a-z0-9]/g, '');
let key = clean((location.hash.match(/k=([^&]+)/) || [])[1]) || store.get('deck-key') || '';
if (key) store.set('deck-key', key);
let offset = 0;

async function call(path, data, retry = true, signal) {
  const body = JSON.stringify(data), ts = String(Math.round(Date.now() / 1000 + offset));
  const nonce = hex(crypto.getRandomValues(new Uint8Array(12)));
  const sig = hmac(key, utf8([path, ts, nonce, hex(sha256(utf8(body)))].join('\n')));
  const r = await fetch(path, { method: 'POST', body, signal, cache: 'no-store', headers: { 'Content-Type': 'application/json', 'X-Deck-Time': ts, 'X-Deck-Nonce': nonce, 'X-Deck-Sig': sig } });
  if (r.status === 401) {
    const e = await r.json();
    if (e.error === 'time' && retry) { offset = e.now - Date.now() / 1000; return call(path, data, false, signal); }
    const err = new Error('key'); err.key = e.error === 'key'; throw err;
  }
  if (!r.ok) throw new Error('http ' + r.status);
  return r.json();
}

/* ---- 화면 ---- */
let S = { v: -1, sessions: [], requests: [], pages: [], stats: {} };
let icons = {}, page = Number(store.get('deck-page')) || 0, got = Date.now(), drawnPages = '', askId = null, askTimer = 0, toastTimer = 0, memo = store.get('deck-mode') === 'memo', askOpen = false, build = '';
const STATE = { ask: '답변 필요', working: '작업 중', done: '끝남, 확인 전', error: '오류로 멈춤', idle: '쉬는 중', closed: '닫힘', link: '상태 모름' };

function toast(msg, stay) {
  const t = $('toast'); clearTimeout(toastTimer); t.textContent = msg; t.className = 'on' + (stay ? ' stay' : '');
  if (!stay) toastTimer = setTimeout(() => { t.className = ''; }, 2200);
}
function ago(s) { return s < 60 ? Math.max(0, Math.round(s)) + '초' : s < 3600 ? Math.floor(s / 60) + '분' : s < 86400 ? Math.floor(s / 3600) + '시간' : Math.floor(s / 86400) + '일'; }

function resets(t, now) {
  const m = Math.max(1, Math.round((t - now) / 60)), d = new Date(t * 1000);
  if (m < 1440) return (m >= 60 ? Math.floor(m / 60) + '시간 ' : '') + (m % 60 ? m % 60 + '분 ' : '') + '뒤';
  return (d.getMonth() + 1) + '/' + d.getDate() + ' ' + '일월화수목금토'[d.getDay()] + ' ' + String(d.getHours()).padStart(2, '0') + ':' + String(d.getMinutes()).padStart(2, '0');
}

function drawClock() {
  const d = new Date();
  $('time').textContent = String(d.getHours()).padStart(2, '0') + ':' + String(d.getMinutes()).padStart(2, '0');
  $('date').textContent = (d.getMonth() + 1) + '월 ' + d.getDate() + '일 ' + '일월화수목금토'[d.getDay()] + '요일';
}

function drawSide() {
  const past = (Date.now() - got) / 1000, ul = $('sessions'); ul.textContent = '';
  // 버튼 자리에 다 못 들어간 세션과, 답을 기다리는 세션만 옆에 보여줌
  const room = Math.max(0, ...S.pages.map(p => p.sessions || 0)), slots = S.slots || [], list = room ? S.sessions.filter(s => s.state === 'ask') : S.sessions;
  $('side-title').textContent = room ? '답 기다리는 세션' : 'Claude Code';
  if (!list.length) ul.append(el('li', 'empty', S.sessions.length ? '지금은 없어.' : '켜져 있는 클로드 세션이 없어.'));
  for (const s of list) {
    const li = el('li', s.state), old = s.state === 'working' && s.quiet + past > 600;
    const line = el('span'); line.append(el('em', '', STATE[s.state] + ' ' + ago(s.since + past)), old ? '  ' + ago(s.quiet + past) + '째 소식 없음' : s.detail ? '  ' + s.detail : '');
    li.append(el('i'), el('b', '', (s.host ? s.host + ' ' : '') + (s.name || '이름 없음')), line); li.dataset.id = s.id;
    ul.append(li);
  }
  document.querySelectorAll('#grid .ses').forEach(k => { const s = slots[k.dataset.slot]; if (s) k.querySelector('small').textContent = s.state === 'link' ? s.host || '링크로 열기' : (s.host ? s.host + ', ' : '') + ago(s.since + past) + (s.state === 'working' || s.state === 'ask' ? '째' : ' 전'); });
  const us = $('usage'), u = S.usage || {}, now = got / 1000 + past + (S.now - got / 1000); us.textContent = '';
  const rows = (u.rows || []).filter(w => !w.reset || w.reset > now); us.hidden = !rows.length; us.classList.toggle('many', rows.length > 4);
  if (rows.length) { const t = el('h2', '', 'Claude 사용량'); t.append(el('small', '', u.at && now - u.at > 900 ? ago(now - u.at) + ' 전 값' : '초기화')); us.append(t); }
  for (const w of rows) {
    const p = el('p'), bar = el('div', 'bar' + (w.used >= 80 ? ' hot' : '')), f = el('u'); f.style.width = Math.min(100, w.used) + '%'; bar.append(f);
    p.append(el('span', '', w.name), el('small', '', w.reset ? resets(w.reset, now) : ''), el('b', '', w.used + '%')); us.append(p, bar);
  }
  const dl = $('stats'), st = S.stats || {}; dl.textContent = '';
  for (const [name, v, extra] of [['CPU', st.cpu], ['메모리', st.ram], ['GPU', st.gpu, st.temp]]) {
    if (v == null) continue;
    const d = el('div', v >= 90 ? 'hot' : ''), bar = el('div', 'bar'), u = el('u'); u.style.width = v + '%'; bar.append(u);
    d.append(el('dt', '', name + (extra != null ? ' ' + extra + '°' : '')), el('dd', '', v + '%'), bar); dl.append(d);
  }
}

function icon(name) {
  const NS = 'http://www.w3.org/2000/svg', svg = document.createElementNS(NS, 'svg');
  for (const [k, v] of Object.entries({ viewBox: '0 0 24 24', fill: 'none', stroke: 'currentColor', 'stroke-width': '1.75', 'stroke-linecap': 'round', 'stroke-linejoin': 'round', 'aria-hidden': 'true' })) svg.setAttribute(k, v);
  svg.innerHTML = icons[name] || icons.square || ''; return svg;
}

function drawKeys(force) {
  const now = JSON.stringify([S.pages, page, memo, (S.slots || []).map(s => s && [s.id, s.name, s.state, s.sel]), S.answer]);
  if (!force && now === drawnPages) return;
  drawnPages = now; if (page >= S.pages.length) page = 0;
  const g = $('grid'), t = $('tabs'), p = S.pages[page] || { buttons: [] }; g.textContent = ''; t.textContent = '';
  const n = p.sessions || 0, z = p.first || 0;
  for (let i = z; i < z + n; i++) {
    const s = (S.slots || [])[i]; if (!s) { g.append(el('div', 'gap')); continue; }
    const k = el('button', 'key ses ' + s.state + (s.sel ? ' sel' : '')), b = el('b');
    (s.name || '이름 없음').split(/(?<=[-_/. ])/).forEach((w, j) => { if (j) b.append(el('wbr')); b.append(w); });
    k.append(el('em', '', STATE[s.state]), b, el('small')); k.dataset.slot = i; wire(k, () => jump(k, s.id)); g.append(k);
  }
  for (let i = 0; i < 20 - n; i++) {
    const b = p.buttons[i];
    if (!b) { g.append(el('div', 'gap')); continue; }
    const k = el('button', 'key ' + (/^[a-z]+$/.test(b.color) ? b.color : '') + (b.missing ? ' off' : ''));
    if (b.answer) {   // 번호 버튼은 누구한테 가는지, 무슨 보기인지 같이 보여줌
      const a = S.answer, can = a && b.answer <= a.n; k.classList.add('num'); if (!can) k.classList.add('rest');
      k.append(el('strong', '', String(b.answer)), el('small', '', !can ? '' : a.labels[b.answer - 1] || a.name));
    } else k.append(icon(b.icon), el('span', '', b.live || b.label));
    if (b.live) k.classList.add('live');
    if (b.missing) k.append(el('small', '', b.missing + ' 없음'));
    wire(k, () => tap(k, i, b)); g.append(k);
  }
  S.pages.forEach((q, i) => { const b = el('button', '', q.name); if (i === page && !memo) b.setAttribute('aria-current', 'page'); b.onclick = () => { page = i; store.set('deck-page', i); setMemo(false); }; t.append(b); });
  const m = el('button', 'memo'); m.append(icon('pencil'), el('span', '', '메모')); if (memo) m.setAttribute('aria-current', 'page'); m.onclick = () => setMemo(true); t.append(m);
}

function wire(k, fn) {
  k.addEventListener('pointerdown', () => k.classList.add('down'));
  for (const e of ['pointerup', 'pointercancel', 'pointerleave']) k.addEventListener(e, () => k.classList.remove('down'));
  k.addEventListener('click', fn);
}

let jumping = false;
// 목록은 1초마다 새로 그려져서, 누른 줄은 손가락 자리로 다시 찾음
$('sessions').addEventListener('click', e => { const t = document.elementFromPoint ? document.elementFromPoint(e.clientX, e.clientY) : e.target, li = t && t.closest('li[data-id]'); if (li) jump(li, li.dataset.id); });
async function jump(k, id) {
  if (jumping) return; jumping = true; k.classList.add('wait');
  let r; try { r = await call('/api/jump', { id }); } catch (e) { r = { ok: false, msg: 'PC에 안 닿았어' }; }
  jumping = false; k.classList.remove('wait'); const c = r.ok ? 'ok' : 'bad'; k.classList.add(c); setTimeout(() => k.classList.remove(c), 450);
  if (r.msg || !r.ok) toast(r.msg || '실패했어');
}

async function tap(k, i, b) {
  if (b.missing) return toast('PC에 ' + b.missing + '부터 설치해줘');
  if (b.view) return openView(b);
  if (b.show) return openCal(i, b);
  const label = k.querySelector('span') || k.querySelector('strong');
  if (b.confirm && !k.classList.contains('arm')) {
    k.classList.add('arm'); label.textContent = '한 번 더 눌러';
    setTimeout(() => { k.classList.remove('arm'); label.textContent = b.label; }, 2500); return;
  }
  if (b.confirm) { k.classList.remove('arm'); label.textContent = b.label; }
  let r; try { r = await call('/api/press', { page, button: i, label: b.label }); } catch (e) { r = { ok: false, msg: 'PC에 안 닿았어' }; }
  const c = r.ok ? 'ok' : 'bad'; k.classList.add(c); setTimeout(() => k.classList.remove(c), 450);
  if (r.msg || !r.ok) toast(r.msg || '실패했어');
}

/* ---- 허용 요청 ---- */
// 메모를 쓰거나 웹 페이지를 볼 때는 화면을 안 가리고 알림 버튼만 띄움. 누르면 요청이 열림
function drawAsk() {
  const r = S.requests[0], box = $('ask');
  for (const a of ['view-alert', 'memo-alert', 'cal-alert']) { $(a).hidden = !r; if (r) $(a).textContent = 'Claude 허용 요청 ' + S.requests.length + '개'; }
  if (!r) askOpen = false;
  const show = !!r && (!memo || askOpen);
  box.hidden = !show; $('main').hidden = show;
  if (!show) { askId = null; return; }
  if (r.id !== askId) {
    askId = r.id;
    $('ask-title').textContent = (r.agent ? r.agent + '가 ' : '') + r.tool + ' 써도 돼?';
    $('ask-note').textContent = r.note; $('ask-body').textContent = r.body + (r.extra ? '\n\n' + r.extra : ''); $('ask-body').scrollTop = 0;
    $('ask-warn').textContent = r.cut ? '내용이 길어서 다 못 보여줘. 허용은 터미널에서 보고 눌러줘.' : '';
    // 버튼판을 누르던 손가락이 허용을 누르지 않게 잠깐 잠금
    const bs = ['ask-deny', 'ask-term', 'ask-allow'].map($); bs.forEach(b => { b.disabled = true; });
    clearTimeout(askTimer); askTimer = setTimeout(() => bs.forEach(b => { b.disabled = b.id === 'ask-allow' && r.cut; }), 900);
  }
  $('ask-who').textContent = (r.session || r.cwd) + (S.requests.length > 1 ? '  (1/' + S.requests.length + ')' : '');
  tickAsk();
}
function tickAsk() { const r = S.requests[0]; if (r) $('ask-left').textContent = Math.max(0, Math.round(r.left - (Date.now() - got) / 1000)) + '초 남음'; }
async function decide(decision) {
  const id = askId; if (!id) return;
  ['ask-deny', 'ask-term', 'ask-allow'].forEach(b => { $(b).disabled = true; });
  try { const r = await call('/api/decide', { id, decision }); if (!r.ok) toast('이미 끝난 요청이야'); }
  catch (e) { toast('PC에 안 닿았어. 터미널에서 답해줘'); ['ask-deny', 'ask-term'].forEach(b => { $(b).disabled = false; }); }
}
$('ask-allow').onclick = () => decide('allow'); $('ask-deny').onclick = () => decide('deny'); $('ask-term').onclick = () => decide('terminal');

/* ---- 아이패드 안에서 웹 페이지 보기 ---- */
let viewUrl = '';
function openView(b) { viewUrl = b.view.replace('{host}', location.hostname); $('view-name').textContent = b.label; $('frame').src = viewUrl; $('view').hidden = false; }
function closeView() { $('view').hidden = true; $('frame').src = 'about:blank'; }
$('view-back').onclick = closeView; $('view-alert').onclick = closeView; $('memo-alert').onclick = () => { askOpen = true; drawAsk(); }; $('view-reload').onclick = () => { $('frame').src = viewUrl; };

/* ---- 연구실 캘린더. 보기만 함: 서버에 일정을 고치는 기능이 없음 ---- */
let cal = null, calTimer = 0, calBtn = null;
function openCal(i, b) { calBtn = { page, button: i, label: b.label }; $('cal').hidden = false; drawCal(); loadCal(); clearInterval(calTimer); calTimer = setInterval(loadCal, 60000); }
function closeCal() { $('cal').hidden = true; clearInterval(calTimer); }
async function loadCal(again) {
  try { cal = await call('/api/calendar', again === true ? { again: true } : {}); cal.got = Date.now(); } catch (e) { if (!cal) cal = { ready: null, error: 'PC에 안 닿았어' }; else cal.error = 'PC에 안 닿았어'; }
  drawCal(); if (!$('cal').hidden && (cal.ready == null || again === true)) setTimeout(loadCal, 3000);
}
function drawCal() {
  const g = $('cal-days'), now = Date.now() / 1000; g.textContent = '';
  $('cal-note').textContent = !cal ? '' : cal.error ? cal.error + (cal.at ? ', ' + ago(now - cal.at) + ' 전 내용이야' : '') : cal.at ? ago(Math.max(0, now - cal.at)) + ' 전에 읽음' + (cal.odd ? ', 못 읽은 반복 일정 ' + cal.odd + '개' : '') : '';
  $('cal-note').className = cal && cal.error ? 'bad' : '';
  if (!cal || !(cal.days || []).length) {
    g.append(el('p', 'cal-empty', !cal || cal.ready == null ? '읽는 중이야.' : cal.ready ? '아직 못 읽었어. 조금 뒤에 다시 해볼게.' : 'PC에 캘린더 주소를 한 번 넣어줘. PC 터미널에서 python3 ~/ipad-deck/deck.py calendar 를 실행하면 돼.')); return;
  }
  cal.days.forEach((d, i) => {
    const t = new Date(d.date + 'T00:00:00'), wd = t.getDay(), box = el('section', 'day' + (i ? '' : ' today') + (wd === 0 ? ' sun' : wd === 6 ? ' sat' : '')), h = el('h3'), ul = el('ul');
    h.append(el('b', '', i === 0 ? '오늘' : i === 1 ? '내일' : '일월화수목금토'[wd] + '요일'), el('span', '', (t.getMonth() + 1) + '월 ' + t.getDate() + '일' + (i < 2 ? ' ' + '일월화수목금토'[wd] : '')));
    for (const x of d.items) {
      const over = !i && x.till && x.till < now, on = !i && !x.allday && x.at && x.at <= now && x.till > now, li = el('li', (x.allday ? 'all' : '') + (over ? ' over' : '') + (on ? ' on' : ''));
      const end = x.to > d.date ? new Date(x.to + 'T00:00:00') : null;
      li.append(el('em', '', x.allday ? (end ? '하루 종일, ' + (end.getMonth() + 1) + '/' + end.getDate() + '까지' : '하루 종일') : x.start && x.end ? x.start + (x.start === x.end ? '' : ' ~ ' + x.end) : x.start ? x.start + '부터' : x.end + '까지'), el('b', '', x.title));
      if (x.place) li.append(el('small', '', x.place)); ul.append(li);
    }
    if (!d.items.length) ul.append(el('li', 'none', '일정 없음'));
    box.append(h, ul); g.append(box);
  });
}
$('cal-back').onclick = closeCal; $('cal-alert').onclick = closeCal; $('cal-reload').onclick = () => { toast('다시 읽는 중'); loadCal(true); };
$('cal-pc').onclick = async () => { let r; try { r = await call('/api/press', calBtn); } catch (e) { r = { ok: false, msg: 'PC에 안 닿았어' }; } toast(r.ok ? 'PC에서 열었어' : r.msg); };

/* ---- 메모: 글자는 아이패드의 손글씨 입력이 바꿔주고, 손글씨는 획을 그대로 그려서 PNG로 보냄 ---- */
let inkOn = store.get('memo-kind') === 'ink', erasing = false, strokes = [], cur = null, penId = null, penSeen = store.get('pen') === '1', saving = false, tried = null, noteTimer = 0;
try { strokes = JSON.parse(store.get('memo-ink') || '[]'); } catch (e) { strokes = []; }
const box = $('memo-text'), ink = $('ink'), PAPER = '#fbfbf9', INK = '#14191c';
box.value = store.get('memo-draft') || '';

function note(msg, bad) { const n = $('memo-note'); clearTimeout(noteTimer); n.textContent = msg; n.className = bad ? 'bad' : ''; if (!bad) noteTimer = setTimeout(drawMemo, 4000); }
function setMemo(on) { memo = on; askOpen = false; store.set('deck-mode', on ? 'memo' : 'deck'); if (!on) box.blur(); drawMemo(); drawKeys(true); drawAsk(); }
function setKind(on) { inkOn = on; erasing = false; store.set('memo-kind', on ? 'ink' : 'text'); if (on) box.blur(); drawMemo(); }
function drawMemo() {
  document.body.classList.toggle('memo', memo); $('memo').hidden = !memo;
  box.hidden = inkOn; ink.hidden = !inkOn; $('ink-undo').hidden = $('ink-erase').hidden = !inkOn;   // 손글씨일 때 글자칸을 숨겨야 글자 변환이 획을 안 뺏음
  $('kind-text').setAttribute('aria-pressed', String(!inkOn)); $('kind-ink').setAttribute('aria-pressed', String(inkOn)); $('ink-erase').setAttribute('aria-pressed', String(erasing));
  const empty = inkOn ? !strokes.length : !box.value.trim();
  $('memo-save').disabled = saving || empty; $('memo-clear').disabled = empty; $('ink-undo').disabled = !strokes.length;
  if (!$('memo-note').classList.contains('bad') || empty) { $('memo-note').className = ''; $('memo-note').textContent = empty ? '' : '아직 저장 안 함'; }
  if (memo && inkOn) sizeInk();
}

const width = p => 1.2 + 2.6 * p;
function line(c, a, b) { c.strokeStyle = INK; c.lineCap = 'round'; c.lineWidth = width(b[2]); c.beginPath(); c.moveTo(a[0], a[1]); c.lineTo(b[0], b[1]); c.stroke(); }
function paint(c, list) { for (const s of list) { if (s.length === 1) line(c, s[0], [s[0][0] + .1, s[0][1], s[0][2]]); for (let i = 1; i < s.length; i++) line(c, s[i - 1], s[i]); } }
function redraw() { const c = ink.getContext('2d'), k = window.devicePixelRatio || 1; c.setTransform(1, 0, 0, 1, 0, 0); c.fillStyle = PAPER; c.fillRect(0, 0, ink.width, ink.height); c.setTransform(k, 0, 0, k, 0, 0); paint(c, strokes); }
function sizeInk() { const k = window.devicePixelRatio || 1, w = Math.round(ink.clientWidth * k), h = Math.round(ink.clientHeight * k); if (w && h && (ink.width !== w || ink.height !== h)) { ink.width = w; ink.height = h; redraw(); } }
function keepInk() { store.set('memo-ink', JSON.stringify(strokes)); drawMemo(); }
function pointAt(e) { const r = ink.getBoundingClientRect(); return [Math.round((e.clientX - r.left) * 10) / 10, Math.round((e.clientY - r.top) * 10) / 10, e.pointerType === 'pen' ? Math.round((e.pressure || .3) * 100) / 100 : .45]; }
function erase(p) { const n = strokes.length; strokes = strokes.filter(s => !s.some(q => Math.hypot(q[0] - p[0], q[1] - p[1]) < 14)); if (strokes.length !== n) redraw(); }
ink.addEventListener('pointerdown', e => {
  e.preventDefault();
  if (e.pointerType === 'pen' && !penSeen) { penSeen = true; store.set('pen', '1'); }
  if (penId !== null || (penSeen && e.pointerType === 'touch')) return;   // 펜슬을 한 번 쓰면 손바닥과 손가락은 무시
  penId = e.pointerId; try { ink.setPointerCapture(penId); } catch (x) { /* 없어도 그려짐 */ }
  const p = pointAt(e); if (erasing) return erase(p);
  cur = [p]; strokes.push(cur); paint(ink.getContext('2d'), [cur]);
});
ink.addEventListener('pointermove', e => {
  if (e.pointerId !== penId) return; e.preventDefault();
  const more = e.getCoalescedEvents ? e.getCoalescedEvents() : [];
  for (const m of more.length ? more : [e]) {
    const p = pointAt(m); if (erasing) { erase(p); continue; }
    const a = cur[cur.length - 1]; if (Math.hypot(p[0] - a[0], p[1] - a[1]) < .4) continue;
    cur.push(p); line(ink.getContext('2d'), a, p);
  }
});
for (const n of ['pointerup', 'pointercancel']) ink.addEventListener(n, e => { if (e.pointerId !== penId) return; penId = null; cur = null; keepInk(); });

function inkPng() {
  let x0 = 1e9, y0 = 1e9, x1 = 0, y1 = 0;
  for (const s of strokes) for (const p of s) { x0 = Math.min(x0, p[0]); y0 = Math.min(y0, p[1]); x1 = Math.max(x1, p[0]); y1 = Math.max(y1, p[1]); }
  const m = 24, k = 2, c = document.createElement('canvas'); c.width = Math.ceil((x1 - x0 + 2 * m) * k); c.height = Math.ceil((y1 - y0 + 2 * m) * k);
  const g = c.getContext('2d'); g.fillStyle = '#ffffff'; g.fillRect(0, 0, c.width, c.height); g.setTransform(k, 0, 0, k, (m - x0) * k, (m - y0) * k); paint(g, strokes);
  return c.toDataURL('image/png').split(',')[1];
}
async function saveMemo() {
  if (saving) return; saving = true; $('memo-save').disabled = true;
  const wasInk = inkOn, sent = box.value, sentInk = new Set(strokes);
  try {
    const d = wasInk ? { kind: 'ink', png: inkPng() } : { kind: 'text', text: sent }, same = JSON.stringify(d);
    // 답을 못 받아 다시 보내는 같은 메모는 같은 번호를 써서 두 번 안 적히게
    if (!tried || tried.same !== same) tried = { same, id: hex(crypto.getRandomValues(new Uint8Array(12))) };
    const r = await call('/api/memo', Object.assign({ id: tried.id }, d));
    if (r.ok) {   // 저장하는 사이에 더 쓴 건 남김
      tried = null;
      if (wasInk) { strokes = strokes.filter(s => !sentInk.has(s)); redraw(); store.set('memo-ink', JSON.stringify(strokes)); }
      else { box.value = box.value.startsWith(sent) ? box.value.slice(sent.length).replace(/^\n+/, '') : box.value; store.set('memo-draft', box.value); }
    }
    saving = false; $('memo-note').className = ''; drawMemo(); note(r.msg, !r.ok);
  } catch (e) { saving = false; drawMemo(); note('PC에 안 닿았어. 메모는 여기 남아 있으니 다시 저장해줘', true); }
}
box.addEventListener('input', () => { store.set('memo-draft', box.value); drawMemo(); });
$('kind-text').onclick = () => setKind(false); $('kind-ink').onclick = () => setKind(true);
$('ink-undo').onclick = () => { strokes.pop(); redraw(); keepInk(); };
$('ink-erase').onclick = () => { erasing = !erasing; drawMemo(); };
$('memo-clear').onclick = () => {
  const b = $('memo-clear');
  if (!b.classList.contains('arm')) { b.classList.add('arm'); b.textContent = '한 번 더'; setTimeout(() => { b.classList.remove('arm'); b.textContent = '비우기'; }, 2500); return; }
  b.classList.remove('arm'); b.textContent = '비우기'; $('memo-note').className = '';
  if (inkOn) { strokes = []; redraw(); keepInk(); } else { box.value = ''; store.set('memo-draft', ''); drawMemo(); }
};
$('memo-save').onclick = saveMemo;
$('memo-open').onclick = async () => { try { const r = await call('/api/memo_open', {}); note(r.msg, !r.ok); } catch (e) { note('PC에 안 닿았어', true); } };
window.addEventListener('resize', () => { if (memo && inkOn) sizeInk(); });

/* ---- 연결 키 입력 ---- */
$('pair-form').onsubmit = e => { e.preventDefault(); key = clean($('pair-key').value); store.set('deck-key', key); $('pair').hidden = true; if (document.activeElement) document.activeElement.blur(); S.v = -1; poll(); };

/* ---- 돌리기 ---- */
let turn = 0, abort = null;
function draw(force) { drawSide(); drawKeys(force); drawAsk(); }
async function poll() {
  const me = ++turn; let fails = 0; if (abort) abort.abort();
  while (me === turn) {
    if (!key) { $('pair').hidden = false; return; }
    abort = new AbortController(); const stop = setTimeout(() => abort.abort(), 30000);
    try {
      const s = await call('/api/state', { v: S.v }, true, abort.signal); if (me !== turn) return;
      const lost = fails > 1; fails = 0; S = s; got = Date.now();
      if (!build) build = s.build; else if (s.build && s.build !== build && penId === null && !saving) { location.reload(); return; }   // PC 쪽 화면 파일이 새로 바뀜. 쓰던 메모는 저장돼 있어서 그대로 돌아옴
      draw();
      if (s.error) toast('설정 오류: ' + s.error, true); else if (lost || $('toast').classList.contains('stay')) toast('연결됐어');
    } catch (e) {
      if (me !== turn) return;
      if (e.key) { $('pair-title').textContent = '연결 키가 안 맞아'; $('pair').hidden = false; return; }
      S.v = -1;   // 서버가 다시 켜졌을 수 있으니 처음부터 받음
      if (++fails > 1) { S = Object.assign({}, S, { v: -1, requests: [] }); drawAsk(); toast('PC랑 연결이 끊겼어. 다시 붙는 중', true); }
      await new Promise(r => setTimeout(r, Math.min(5000, 700 * fails)));
    } finally { clearTimeout(stop); }
  }
}
document.addEventListener('visibilitychange', () => { if (!document.hidden) poll(); });
for (const e of ['gesturestart', 'contextmenu', 'dblclick']) document.addEventListener(e, x => { if (x.target !== box) x.preventDefault(); });
document.addEventListener('touchmove', e => { if (!e.target.closest('#sessions, #ask-body, #memo-text, #cal ul')) e.preventDefault(); }, { passive: false });
setInterval(() => { drawClock(); drawSide(); tickAsk(); }, 1000);
drawClock(); drawMemo();
fetch('/icons.json').then(r => r.json()).then(j => { icons = j; drawKeys(true); }).catch(() => {});
poll();
