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

/* 메일 목록은 서버가 연결 키로 암호화해서 보냄 */
function unseal(r) {
  const k = w => hmac(key, utf8('ipad-deck ' + w)); if (hmac(k('mail-mac'), utf8(r.n + ':' + r.box)) !== r.tag) throw new Error('tag');
  const n = r.box.length / 2, out = new Uint8Array(n), ek = k('mail-enc');
  for (let i = 0; i < n; i += 32) { const pad = hmac(ek, utf8(r.n + ':' + i / 32)); for (let q = i; q < Math.min(n, i + 32); q++) out[q] = parseInt(r.box.substr(q * 2, 2), 16) ^ parseInt(pad.substr((q - i) * 2, 2), 16); }
  return JSON.parse(new TextDecoder().decode(out));
}

/* ---- 화면 ---- */
let S = { v: -1, sessions: [], requests: [], pages: [], stats: {} };
let icons = {}, page = Number(store.get('deck-page')) || 0, got = Date.now(), drawnPages = '', askId = null, askTimer = 0, toastTimer = 0, memo = false, calTemp = false, askOpen = false, build = '';
const STATE = { ask: '답변 필요', working: '작업 중', done: '확인 안 함', error: '오류로 멈춤', idle: '쉬는 중', closed: '닫힘', link: '상태 모름' };

function toast(msg, stay) {
  const t = $('toast'); clearTimeout(toastTimer); t.textContent = msg; t.className = 'on' + (stay ? ' stay' : '');
  if (!stay) toastTimer = setTimeout(() => { t.className = ''; }, 2200);
}
// 1초마다 바뀌는 숫자는 안 씀
function since(s, on) { return s < 60 ? '방금' : ago(s) + (on ? '째' : ' 전'); }
function ago(s) { return s < 60 ? '1분' : s < 3600 ? Math.floor(s / 60) + '분' : s < 86400 ? Math.floor(s / 3600) + '시간' : Math.floor(s / 86400) + '일'; }

function resets(t, now) {
  const m = Math.max(1, Math.round((t - now) / 60)), d = new Date(t * 1000);
  if (m < 1440) return (m >= 60 ? Math.floor(m / 60) + '시간 ' : '') + (m % 60 ? m % 60 + '분 ' : '') + '뒤';
  return (d.getMonth() + 1) + '/' + d.getDate() + ' ' + '일월화수목금토'[d.getDay()] + ' ' + String(d.getHours()).padStart(2, '0') + ':' + String(d.getMinutes()).padStart(2, '0');
}

// 같은 글이면 화면을 안 건드림. 가만히 있을 때 아이패드가 쉬게
function put(e, text) { if (e.textContent !== text) e.textContent = text; }
function look(e, cls) { if (e.className !== cls) e.className = cls; }
function show(e, on) { if (e.hidden === on) e.hidden = !on; }

function drawClock() {
  const d = new Date();
  put($('time'), String(d.getHours()).padStart(2, '0') + ':' + String(d.getMinutes()).padStart(2, '0'));
  put($('date'), (d.getMonth() + 1) + '월 ' + d.getDate() + '일 ' + '일월화수목금토'[d.getDay()] + '요일');
}

let pcWas = '';
function drawPc() {
  const p = S.pc; $('pc').hidden = !p; if (!p) { pcWas = ''; return; }
  for (const m of ['here', 'win', 'auto']) { const b = $('pc-' + m), v = String(p.mode === m); if (b.getAttribute('aria-pressed') !== v) b.setAttribute('aria-pressed', v); look(b, (p.now === m ? 'now' : '') + (m === 'win' && !p.up ? ' off' : '')); }
  const now = p.now + p.mode; if (pcWas && pcWas !== now) toast(p.now === 'win' ? (p.up ? '이제 윈도우에서 눌려' : '윈도우 PC가 안 붙어 있어') : '이제 리눅스에서 눌려'); pcWas = now;
}
for (const m of ['here', 'win', 'auto']) $('pc-' + m).onclick = async () => { try { await call('/api/pc', { mode: m === 'auto' && S.pc && S.pc.mode === 'auto' ? S.pc.now : m });   // 켜진 자동을 누르면 지금 PC로 고정
    } catch (e) { toast('PC에 안 닿았어'); } };
const onPc = () => S.pc ? { pc: S.pc.now } : {};   // 화면에 보이는 PC를 같이 보냄. 누르는 순간 자동으로 바뀌어도 보던 PC에서 눌림

const asking = () => S.sessions.filter(s => s.state === 'ask').sort((p, q) => q.since - p.since);   // 오래 기다린 것부터
let usageWas = '';
function drawTop() {
  drawPc();
  const past = (Date.now() - got) / 1000;
  document.querySelectorAll('#grid .ses').forEach(k => { const s = (S.slots || [])[k.dataset.slot]; if (s) put(k.querySelector('em span'), s.since == null ? '' : since(s.since + past, s.state === 'ask' || s.state === 'working')); });
  const u = S.usage || {}, now = S.now ? S.now + past : Date.now() / 1000, rows = (u.rows || []).filter(x => !x.reset || x.reset > now), late = u.at ? now - u.at : 0, us = $('usage');
  const list = rows.slice(0, 4).map((x, i) => [(i ? '' : '클로드 ') + short(x.name), Math.round(x.used)]), same = JSON.stringify(list);
  if (same !== usageWas) { usageWas = same; show(us, !!list.length); us.replaceChildren(...list.map(x => ring(...x))); }
  look(us, 'card' + (list.length > 3 ? ' four' : '') + (late > 3600 ? ' old' : ''));   // 한 시간 넘은 값은 흐리게
  const st = S.stats || {}, ls = [['CPU', st.cpu], ['메모리', st.ram], ['GPU', st.gpu]].filter(x => x[1] != null);
  lines($('stats'), ls.map(x => [...x, x[1] >= 90]));
  if ($('use-box').hidden) return;
  put($('use-note'), !rows.length ? '아직 읽은 값이 없어.' : late > 900 ? ago(late) + ' 전 값이야. Claude Code 상태줄이 떠 있어야 새로 고쳐져.' : '오른쪽은 다시 채워지는 때야.');
  lines($('use-list'), rows.map(x => [x.name, Math.round(x.used), x.used >= 80, x.reset ? resets(x.reset, now) : '']));
  lines($('use-stats'), ls.map(x => [...x, x[1] >= 90, x[0] === 'GPU' && st.temp != null ? st.temp + '°' : '']));
}
function short(n) { return n === '이번 주 전체' ? '주간' : n.replace('이번 주 ', ''); }
function ring(name, v) {
  const d = el('div', 'ring' + (v >= 80 ? ' hot' : '')), b = el('b', '', String(v)), len = 2 * Math.PI * 36.5; b.append(el('small', '', '%'));
  d.innerHTML = '<svg viewBox="0 0 82 82" fill="none" stroke-width="9" stroke-linecap="round" aria-hidden="true"><circle cx="41" cy="41" r="36.5" stroke="#2f3a42"/>' + (v > 0 ? '<circle cx="41" cy="41" r="36.5" transform="rotate(-90 41 41)" stroke="' + (v >= 80 ? '#ffb224' : '#e08a66') + '" stroke-dasharray="' + (len * Math.min(100, v) / 100).toFixed(1) + ' ' + len.toFixed(1) + '"/>' : '') + '</svg>';
  d.append(b, el('span', '', name)); return d;
}
// 줄마다 이름, 막대, 숫자. 있는 줄은 바뀐 데만 고침
function lines(box, list) {
  while (box.children.length > list.length) box.lastChild.remove();
  list.forEach(([n, v, hot, more], i) => {
    let d = box.children[i]; if (!d) { d = el(box.tagName === 'UL' ? 'li' : 'div', 'line'); const m = el('em'); m.append(el('u')); d.append(el('span'), m, el('b')); if (more != null) d.append(el('small')); box.append(d); }
    put(d.children[0], n); put(d.children[2], v + '%'); look(d, 'line' + (hot ? ' hot' : '')); if (more != null) put(d.children[3], more);
    const w = Math.min(100, v) + '%', f = d.children[1].firstChild; if (f.style.width !== w) f.style.width = w;
  });
}
$('usage').onclick = $('stats').onclick = () => { $('use-box').hidden = false; drawTop(); };
$('use-close').onclick = () => { $('use-box').hidden = true; }; $('use-box').onclick = e => { if (e.target === $('use-box')) $('use-box').hidden = true; };

const LOGOS = {};
function icon(name) {
  if (/^logo:[a-z]+$/.test(name)) {   // 진짜 로고 그림. 다시 그릴 때마다 새로 받지 않게 같은 그림을 옮겨 씀
    let m = LOGOS[name]; if (m && !m.isConnected) return m;
    m = LOGOS[name] = el('img'); m.decoding = 'sync'; m.alt = ''; m.draggable = false; m.src = '/logos/' + name.slice(5) + '.png'; return m;
  }
  const NS = 'http://www.w3.org/2000/svg', svg = document.createElementNS(NS, 'svg');
  for (const [k, v] of Object.entries({ viewBox: '0 0 24 24', fill: 'none', stroke: 'currentColor', 'stroke-width': '1.75', 'stroke-linecap': 'round', 'stroke-linejoin': 'round', 'aria-hidden': 'true' })) svg.setAttribute(k, v);
  svg.innerHTML = icons[name] || icons.square || ''; return svg;
}

function drawKeys(force) {
  const now = JSON.stringify([S.pages, page, memo, calTemp, S.unread, S.fresh, asking().length, (S.slots || []).map(s => s && [s.id, s.name, s.state, s.sel, s.pc]), S.answer]);
  if (!force && now === drawnPages) return;
  drawnPages = now; if (S.pages.length && page >= S.pages.length) page = 0;
  const g = $('grid'), t = $('tabs'), p = S.pages[page] || { buttons: [] }; g.textContent = ''; t.textContent = '';
  const n = p.sessions || 0, z = p.first || 0;
  for (let i = z; i < z + n; i++) {
    const s = (S.slots || [])[i]; if (!s) { g.append(el('div', 'gap')); continue; }
    const k = el('button', 'key ses ' + s.state + (s.sel ? ' sel' : '')), b = el('b');
    (s.name || '이름 없음').split(/(?<=[-_/. ])/).forEach((w, j) => { if (j) b.append(el('wbr')); b.append(w); });
    const em = el('em', '', STATE[s.state]); em.append(el('span')); k.append(em, b, el('small', (s.pc || '').length > 13 ? 'long' : '', s.pc || (s.state === 'link' ? '링크로 열기' : ''))); k.dataset.slot = i; wire(k, () => jump(k, s.id)); g.append(k);
  }
  for (let i = 0; i < 20 - n; i++) {
    const b = p.buttons[i];
    if (!b) { g.append(el('div', 'gap')); continue; }
    const k = el('button', 'key ' + (/^[a-z]+$/.test(b.color) ? b.color : '') + (b.missing || b.no ? ' off' : ''));
    if (b.answer) {   // 번호 버튼은 누구한테 가는지, 무슨 보기인지 같이 보여줌
      const a = S.answer, can = a && b.answer <= a.n; k.classList.add('num'); if (!can) k.classList.add('rest');
      k.append(el('strong', '', String(b.answer)), el('small', '', !can ? '' : a.labels[b.answer - 1] || a.name));
      if (can && a.step) k.append(el('small', 'step', (a.labels[b.answer - 1] ? a.name + ' ' : '') + a.step));   // 질문이 여러 개면 누구의 몇 번째 질문인지
    } else k.append(icon(b.icon), el('span', '', b.live || b.label));
    if (b.live) k.classList.add('live');
    if (b.missing || b.no) k.append(el('small', '', b.no || b.missing + ' 없음'));
    wire(k, () => tap(k, i, b)); g.append(k);
  }
  const asks = asking().length, home = S.pages.findIndex(q => q.sessions);   // 답 기다리는 세션 수는 세션 버튼이 있는 탭에
  S.pages.forEach((q, i) => {
    const on = i === page && !memo && !calTemp, b = tab(q.name, icons[q.icon] ? q.icon : q.mail ? 'mail' : q.calendar ? 'calendar-days' : q.sessions ? 'house' : q.name === '웹' ? 'globe' : 'app-window', on, () => { const a = asking()[0]; if (i === home && a && page === i && !memo && !calTemp) jump(b, a.id); else goPage(i); });   // 메인에서 한 번 더 누르면 오래 기다린 세션으로
    if (i === home && asks) { b.append(el('i', 'asks', String(asks))); if (!on) b.classList.add('call'); }
    if (q.mail && S.unread) { b.append(el('i', '', S.unread > 99 ? '99+' : String(S.unread))); b.classList.add('unread'); if (S.fresh) b.classList.add('fresh'); }
    t.append(b);
  });
  if (home >= 0) { const b = tab('최근순', 'rotate-cw', false, () => { if (page !== home || memo || calTemp) goPage(home); sortNow(); }); b.className = 'sort'; b.setAttribute('aria-label', '세션을 최근에 쓴 순서로 다시 놓기'); t.append(b); }
  // 메모 탭은 일단 뺌. 되살리려면 여기에 tab('메모', 'pencil', memo, () => setMemo(true))를 붙임
  showWide(); showCal(); showMail();
}
function tab(name, pic, on, fn) { const b = el('button'); b.append(icon(pic), el('span', '', name)); if (on) b.setAttribute('aria-current', 'page'); b.onclick = fn; return b; }
function showWide() { $('grid').hidden = memo || calOn() || mailOn(); }
function goPage(i) { page = i; calTemp = false; store.set('deck-page', i); setMemo(false); }

function wire(k, fn) {
  k.addEventListener('pointerdown', () => k.classList.add('down'));
  for (const e of ['pointerup', 'pointercancel', 'pointerleave']) k.addEventListener(e, () => k.classList.remove('down'));
  k.addEventListener('click', fn);
}

async function sortNow() {
  try { await call('/api/sort', {}); toast('최근에 쓴 순서로 놓았어'); } catch (e) { toast('PC에 안 닿았어'); }
}
// 1시간마다 저절로 다시 놓음. 누르려는 순간에 자리가 바뀌지 않게, 화면을 30초 넘게 안 만졌을 때만
setInterval(() => {
  if (document.hidden || S.v < 0 || S.sorted == null || S.sorted + (Date.now() - got) / 1000 < 3600 || Date.now() - touched < 30000) return;
  call('/api/sort', { auto: true }).catch(() => {});
}, 10000);

let jumping = false;
async function jump(k, id) {
  if (jumping) return; jumping = true; k.classList.add('wait');
  let r; try { r = await call('/api/jump', Object.assign({ id }, onPc())); } catch (e) { r = { ok: false, msg: 'PC에 안 닿았어' }; }
  jumping = false; k.classList.remove('wait'); const c = r.ok ? 'ok' : 'bad'; k.classList.add(c); setTimeout(() => k.classList.remove(c), 450);
  if (r.msg || !r.ok) toast(r.msg || '실패했어');
}

async function tap(k, i, b) {
  if (b.no) return toast('이 버튼은 윈도우에서 못 써');
  if (b.missing) return toast('PC에 ' + b.missing + '부터 설치해줘');
  if (b.view) return openView(b);
  if (b.show) { const c = S.pages.findIndex(p => p.calendar); if (c >= 0) goPage(c); else { calTemp = true; askOpen = false; drawKeys(true); drawAsk(); } return; }
  const label = k.querySelector('span') || k.querySelector('strong');
  if (b.confirm && !k.classList.contains('arm')) {
    k.classList.add('arm'); label.textContent = '한 번 더 눌러';
    setTimeout(() => { k.classList.remove('arm'); label.textContent = b.label; }, 2500); return;
  }
  if (b.confirm) { k.classList.remove('arm'); label.textContent = b.label; }
  let r; try { r = await call('/api/press', Object.assign({ page, button: i, label: b.label }, onPc())); } catch (e) { r = { ok: false, msg: 'PC에 안 닿았어' }; }
  const c = r.ok ? 'ok' : 'bad'; k.classList.add(c); setTimeout(() => k.classList.remove(c), 450);
  if (r.msg || !r.ok) toast(r.msg || '실패했어');
}

/* ---- 허용 요청 ---- */
// 메모를 쓰거나 웹 페이지를 볼 때는 화면을 안 가리고 알림 버튼만 띄움. 누르면 요청이 열림
function drawAsk() {
  const r = S.requests[0], box = $('ask');
  for (const a of ['view-alert', 'memo-alert', 'cal-alert', 'mail-alert']) { $(a).hidden = !r; if (r) $(a).textContent = 'Claude 허용 요청 ' + S.requests.length + '개'; }
  if (!r) askOpen = false;
  const open = !!r && (!(memo || calOn() || mailOn()) || askOpen);
  box.hidden = !open; $('main').hidden = open; clearInterval(askTick);
  if (!open) { askId = null; return; }
  askTick = setInterval(tickAsk, 1000);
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
let askTick = 0;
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
let cal = null, calKept = {}, calTimer = 0, calKind = store.get('cal-kind') === 'week' ? 'week' : 'month', calAt = '', calDrawn = '', calOne = '', calSwiped = 0, calAsk = 0;
const WD = '일월화수목금토', DAY = s => new Date(s + 'T00:00:00'), YMD = d => d.getFullYear() + '-' + String(d.getMonth() + 1).padStart(2, '0') + '-' + String(d.getDate()).padStart(2, '0');
const plus = (s, n) => { const d = DAY(s); d.setDate(d.getDate() + n); return YMD(d); }, MD = d => (d.getMonth() + 1) + '월 ' + d.getDate() + '일';
const calToday = () => (cal && cal.today) || YMD(new Date());
function calOn() { return !memo && (calTemp || !!(S.pages[page] || {}).calendar); }
// 화면에 나올 첫 날과 날 수. 한 주는 일요일부터
function calSpan(at) {
  if (calKind === 'week') return [plus(at, -DAY(at).getDay()), 7];
  const a = DAY(at); a.setDate(1); const n = new Date(a.getFullYear(), a.getMonth() + 1, 0).getDate(), w = a.getDay();
  return [plus(YMD(a), -w), Math.ceil((w + n) / 7) * 7];
}
function calStep(at, n) { if (calKind === 'week') return plus(at, 7 * n); const d = DAY(at); d.setDate(1); d.setMonth(d.getMonth() + n); return YMD(d); }
function showCal() {
  const on = calOn(); if ($('cal').hidden === !on) return;
  $('cal').hidden = !on; clearInterval(calTimer);
  if (!on) { calAt = ''; closeOne(); return; }
  drawCal(); loadCal(); calTimer = setInterval(() => { if (!document.hidden) loadCal(); }, 180000);
}
async function loadCal(again) {
  const me = ++calAsk, at = calAt || calToday(), get = async (x, more) => {
    const [from, days] = calSpan(x), r = await call('/api/calendar', Object.assign({ from, days }, more));
    if (!cal || r.at !== cal.at) calKept = {};   // 새로 읽었으면 갖고 있던 달은 버림
    cal = r; if (r.days) calKept[from + ':' + days] = r.days;
  };
  try { await get(at, again === true ? { again: true } : {}); } catch (e) { cal = Object.assign({ ready: null }, cal, { error: 'PC에 안 닿았어' }); }
  drawCal(); if ($('cal').hidden || me !== calAsk) return;
  if (cal.ready == null || again === true) { setTimeout(loadCal, 3000); return; }
  // 옆 달과 옆 주를 미리 받아 둠. 넘길 때 안 기다리게
  for (const n of [1, -1]) { const x = calStep(at, n), k = calSpan(x).join(':'); if (me === calAsk && !calKept[k] && !cal.error) try { await get(x); } catch (e) { return; } }
}
function calGo(n) { calAt = n ? calStep(calAt || calToday(), n) : ''; closeOne(); drawCal(); const g = $('cal-days'); g.classList.remove('from-left', 'from-right'); void g.offsetWidth; if (n) g.classList.add(n > 0 ? 'from-right' : 'from-left'); loadCal(); }
function setCalKind(k) { const t = calToday(), [a, n] = calSpan(calAt || t), inside = t >= a && t < plus(a, n); calKind = k; store.set('cal-kind', k); if (inside) calAt = ''; drawCal(); loadCal(); }

function calItem(x, date) {
  const now = Date.now() / 1000, today = date === calToday(), over = today && x.till && x.till < now, on = today && !x.allday && x.at && x.at <= now && x.till > now;
  const li = el('li', (x.allday ? 'all' : '') + (over ? ' over' : '') + (on ? ' on' : '')), end = x.to > date ? DAY(x.to) : null;
  li.append(el('em', '', x.allday ? (end ? '종일, ' + (end.getMonth() + 1) + '/' + end.getDate() + '까지' : '하루 종일') : x.start && x.end ? x.start + (x.start === x.end ? '' : ' ~ ' + x.end) : x.start ? x.start + '부터' : x.end + '까지'), el('b', '', x.title));
  if (x.place) li.append(el('small', '', x.place)); return li;
}
function calList(items, date) { const ul = el('ul'); items.forEach(x => ul.append(calItem(x, date))); if (!items.length) ul.append(el('li', 'none', '일정 없음')); return ul; }
const dayClass = (date, more) => { const w = DAY(date).getDay(); return (w === 0 ? ' sun' : w === 6 ? ' sat' : '') + (date === calToday() ? ' today' : '') + (more || ''); };

function drawCal() {
  if ($('cal').hidden) return;
  const g = $('cal-days'), now = Date.now() / 1000, t = calToday(), at = calAt || t, [from, n] = calSpan(at), days = calKept[from + ':' + n], a = DAY(from), z = DAY(plus(from, n - 1)), d = DAY(at), year = x => x.getFullYear() !== DAY(t).getFullYear() ? x.getFullYear() + '년 ' : '';
  $('cal-title').textContent = calKind === 'month' ? d.getFullYear() + '년 ' + (d.getMonth() + 1) + '월' : year(a) + MD(a) + ' ~ ' + (year(z) && year(a) !== year(z) ? year(z) : '') + MD(z);
  $('kind-month').setAttribute('aria-pressed', String(calKind === 'month')); $('kind-week').setAttribute('aria-pressed', String(calKind === 'week')); $('cal-now').disabled = t >= from && t < plus(from, n) && (calKind === 'week' || d.getMonth() === DAY(t).getMonth());
  $('cal-note').textContent = !cal ? '' : cal.error ? cal.error + (cal.at ? ', ' + ago(now - cal.at) + ' 전 내용이야' : '') : cal.at ? ago(Math.max(0, now - cal.at)) + ' 전에 읽음' + (cal.odd ? ', 못 읽은 반복 일정 ' + cal.odd + '개' : '') : '';
  $('cal-note').className = cal && cal.error ? 'bad' : '';
  const same = JSON.stringify([calKind, from, n, t, days, cal && [cal.ready, !!cal.error, !!cal.at], Math.floor(now / 300)]); if (same === calDrawn && g.firstChild) return;
  calDrawn = same; g.textContent = ''; g.className = calKind + (days && n / 7 > 5 ? ' six' : '');
  if (!days) {
    g.className = 'empty'; g.append(el('p', 'cal-empty', cal && cal.ready === false ? 'PC에 캘린더 주소를 한 번 넣어줘. PC 터미널에서 python3 ~/ipad-deck/deck.py calendar 를 실행하면 돼.' : cal && cal.error ? '아직 못 읽었어. 조금 뒤에 다시 해볼게.' : '읽는 중이야.')); return;
  }
  if (calKind === 'week') days.forEach(x => {
    const w = DAY(x.date), box = el('section', 'day' + dayClass(x.date)), h = el('h3'); h.append(el('b', '', WD[w.getDay()]), el('span', '', (w.getMonth() + 1) + '/' + w.getDate()), el('i', '', x.date === t ? '오늘' : ''));
    box.append(h, calList(x.items, x.date)); box.onclick = () => openOne(x.date); g.append(box);
  }); else drawMonth(g, days, d.getMonth());
  if (calOne) openOne(calOne);
}
function drawMonth(g, days, month) {
  const head = el('div', 'wd'); for (let i = 0; i < 7; i++) head.append(el('span', i === 0 ? 'sun' : i === 6 ? 'sat' : '', WD[i])); g.append(head);
  const weeks = days.length / 7, tall = g.clientHeight, L = tall ? Math.max(1, Math.min(5, Math.floor(((tall - 18 - 4 * weeks) / weeks - 24) / 17))) : weeks > 5 ? 3 : weeks > 4 ? 4 : 5;   // 한 칸에 보이는 줄 수. 화면 높이에 맞춤
  for (let w = 0; w < weeks; w++) {
    const row = days.slice(w * 7, w * 7 + 7), box = el('div', 'wk'), bars = new Map(), hidden = Array(7).fill(0), full = new Set(), lanes = [];
    row.forEach((d, i) => d.items.forEach(x => { const o = bars.get(x.id); if (o) o.n = i - o.i + 1; else bars.set(x.id, { x, i, n: 1 }); }));
    // 여러 날짜리부터, 그다음 이른 것부터 빈 줄에 놓음
    const list = [...bars.values()].sort((p, q) => p.i - q.i || q.n - p.n || q.x.allday - p.x.allday || (p.x.start < q.x.start ? -1 : p.x.start > q.x.start ? 1 : 0));
    for (const b of list) { b.lane = 0; while ((lanes[b.lane] || []).some(q => b.i < q.i + q.n && q.i < b.i + b.n)) b.lane++; (lanes[b.lane] = lanes[b.lane] || []).push(b); }
    const each = (b, f) => { for (let i = b.i; i < b.i + b.n; i++) f(i); };
    list.filter(b => b.lane >= L).forEach(b => each(b, i => full.add(i)));
    // 넘치는 날은 마지막 줄을 "+몇 개"에 내줌. 그 줄에 걸친 긴 일정도 같이 숨기고 셈
    for (let more = true; more;) { more = false; for (const b of list) if (!b.off && (b.lane >= L || (b.lane === L - 1 && [...Array(b.n).keys()].some(k => full.has(b.i + k))))) { b.off = more = true; each(b, i => { hidden[i]++; full.add(i); }); } }
    row.forEach((d, i) => {
      const c = el('button', 'cell' + dayClass(d.date, DAY(d.date).getMonth() !== month ? ' out' : '')); c.style.gridColumn = i + 1; c.append(el('b', '', String(DAY(d.date).getDate())));
      c.setAttribute('aria-label', MD(DAY(d.date)) + ', 일정 ' + d.items.length + '개'); c.onclick = () => openOne(d.date); box.append(c);
    });
    for (const b of list) if (!b.off) {
      const x = b.x, wide = x.allday || x.from !== x.to, e = el('span', 'ev' + (wide ? ' all' : '') + (x.from < row[b.i].date ? ' cut-l' : '') + (x.to > row[b.i + b.n - 1].date ? ' cut-r' : '') + (row[b.i + b.n - 1].date < calToday() || (x.till && x.till < Date.now() / 1000) ? ' over' : ''));
      if (!x.allday && x.start) e.append(el('i', '', x.start)); e.append(x.title); e.style.gridColumn = (b.i + 1) + ' / span ' + b.n; e.style.gridRow = b.lane + 2; box.append(e);
    }
    hidden.forEach((n, i) => { if (n) { const e = el('span', 'ev more', '+' + n + '개'); e.style.gridColumn = i + 1; e.style.gridRow = L + 1; box.append(e); } });
    g.append(box);
  }
}
function openOne(date) {
  if (Date.now() - calSwiped < 400) return;
  const d = Object.values(calKept).reduce((r, a) => r || a.find(x => x.date === date), null); if (!d) return closeOne();
  const t = DAY(date), box = $('cal-one').firstElementChild, h = el('h3'), x = el('button', '', '닫기'), old = calOne === date && box.querySelector('ul'), top = old ? old.scrollTop : 0; calOne = date; x.onclick = closeOne;
  h.append(el('b', '', MD(t) + ' ' + WD[t.getDay()] + '요일'), el('span', '', (date === calToday() ? '오늘, ' : '') + '일정 ' + d.items.length + '개'), x); box.className = 'day' + dayClass(date);
  const ul = calList(d.items, date); box.replaceChildren(h, ul); $('cal-one').hidden = false; ul.scrollTop = top;
}
function closeOne() { calOne = ''; $('cal-one').hidden = true; }
$('cal-one').onclick = e => { if (e.target === $('cal-one')) closeOne(); };
$('cal-prev').onclick = () => calGo(-1); $('cal-next').onclick = () => calGo(1); $('cal-now').onclick = () => calGo(0);
$('kind-week').onclick = () => setCalKind('week'); $('kind-month').onclick = () => setCalKind('month');
$('cal-alert').onclick = () => { askOpen = true; drawAsk(); }; $('cal-reload').onclick = () => { toast('다시 읽는 중'); loadCal(true); };
$('cal-pc').onclick = async () => { let r; try { r = await call('/api/calendar', Object.assign({ open: true }, onPc())); } catch (e) { r = {}; } toast(r.ok ? (S.pc ? (S.pc.now === 'win' ? '윈도우' : '리눅스') + ' ' : '') + 'PC에서 열었어' : r.msg || 'PC에 안 닿았어'); };
// 옆으로 밀어서 넘기기. 손가락을 조금 따라오다가, 충분히 밀었을 때만 넘어감
let calDrag = null;
$('cal-days').addEventListener('touchstart', e => { const p = e.touches[0]; calDrag = e.touches.length === 1 ? { x: p.clientX, y: p.clientY, side: null } : null; }, { passive: true });
$('cal-days').addEventListener('touchmove', e => {
  if (!calDrag) return; const p = e.touches[0], dx = p.clientX - calDrag.x, dy = p.clientY - calDrag.y;
  if (calDrag.side == null && Math.hypot(dx, dy) > 9) calDrag.side = Math.abs(dx) > 1.3 * Math.abs(dy);
  if (calDrag.side) { if (e.cancelable) e.preventDefault(); calDrag.dx = dx; $('cal-days').style.transform = 'translateX(' + Math.round(dx * .45) + 'px)'; }
}, { passive: false });
for (const k of ['touchend', 'touchcancel']) $('cal-days').addEventListener(k, () => {
  const d = calDrag; calDrag = null; $('cal-days').style.transform = ''; if (!d || !d.side) return;
  calSwiped = Date.now(); if (k === 'touchend' && Math.abs(d.dx) > 70) calGo(d.dx < 0 ? 1 : -1);
});

/* ---- 메일. 받은편지함 목록만 봄. 보내기, 지우기, 읽음 표시는 서버에 아예 없음 ---- */
let mail = null, mailV = -1, mailNew = store.get('mail-all') !== '1', mailDrawn = '';
function mailOn() { return !memo && !calTemp && !!(S.pages[page] || {}).mail; }
function showMail() {
  const on = mailOn(); if ($('mail').hidden === !on) return;
  $('mail').hidden = !on;
  if (!on) { mail = null; mailDrawn = ''; $('mail-list').textContent = ''; return; }   // 나가면 목록을 화면에서 지움
  drawMail(); loadMail();
}
async function loadMail() {
  mailV = S.mailv;   // 목록이 바뀌었을 때만 다시 받음
  try { const m = unseal(await call('/api/mail', { seen: Date.now() - touched < 90000 })); if (!mailOn()) return; mail = m; } catch (e) { mail = Object.assign({}, mail, { error: 'PC에 안 닿았어' }); }
  drawMail();
}
function mailWhen(at) {
  const d = new Date(at * 1000), n = Math.round((DAY(YMD(new Date())) - DAY(YMD(d))) / 864e5), hm = String(d.getHours()).padStart(2, '0') + ':' + String(d.getMinutes()).padStart(2, '0');
  return n <= 0 ? hm : n === 1 ? '어제 ' + hm : (d.getMonth() + 1) + '/' + d.getDate() + ' ' + WD[d.getDay()];
}
function drawMail() {
  if ($('mail').hidden) return;
  const m = mail, g = $('mail-list'), rows = ((m && m.rows) || []).filter(r => !mailNew || r.unread), late = m && S.unread == null;
  $('mail-title').textContent = '메일' + (m && m.rows ? ' 안 읽음 ' + m.unread : '');
  $('mail-new').setAttribute('aria-pressed', String(mailNew)); $('mail-all').setAttribute('aria-pressed', String(!mailNew));
  $('mail-note').textContent = !m || !m.rows ? '' : m.error || (late ? '썬더버드가 꺼진 것 같아. 마지막으로 받은 목록이야' : '보낸 사람과 제목만 보여줘'); $('mail-note').className = m && (m.error || late) ? 'bad' : '';
  const same = JSON.stringify([mailNew, rows, !!m, m && m.set, m && !m.rows && m.error, YMD(new Date())]); if (same === mailDrawn) return; mailDrawn = same; g.textContent = '';
  if (!m || !m.rows) { g.append(el('li', 'none', !m ? '읽는 중이야.' : m.error ? m.error : m.set ? '썬더버드가 켜지면 목록이 나와.' : 'PC에서 한 번 준비해줘. PC 터미널에서 python3 ~/ipad-deck/deck.py newmail 을 실행하면 돼.')); return; }
  for (const r of rows) { const li = el('li', (r.unread ? 'new' : '') + (r.star ? ' star' : '')); li.append(el('i'), el('b', '', r.from || '보낸 사람 없음'), el('span', '', r.subject || '제목 없음'), el('em', '', r.box || ''), el('time', '', mailWhen(r.at))); g.append(li); }
  if (!rows.length) g.append(el('li', 'none', mailNew ? '안 읽은 메일이 없어.' : '최근 2주 메일이 없어.'));
}
$('mail-new').onclick = () => { mailNew = true; store.set('mail-all', '0'); drawMail(); }; $('mail-all').onclick = () => { mailNew = false; store.set('mail-all', '1'); drawMail(); };
$('mail-alert').onclick = () => { askOpen = true; drawAsk(); };
$('mail-pc').onclick = async () => { let r; try { r = await call('/api/mail', Object.assign({ open: true }, onPc())); } catch (e) { r = {}; } toast(r.ok ? (S.pc ? (S.pc.now === 'win' ? '윈도우' : '리눅스') + ' ' : '') + 'PC에서 열었어' : r.msg || 'PC에 안 닿았어'); };

// 새 메일 알림. 한 번만 위에 잠깐 띄움
let newsId = '', newsTimer = 0, memId = '';
function drawNews() {
  const w = S.mem;   // PC 메모리 경고. 심한 것은 누를 때까지 떠 있고, 풀리면 저절로 사라짐
  if (!w && memId) { memId = ''; $('news').hidden = true; }
  if (w && w.id !== memId) { memId = w.id; const b = $('news'); put(b.children[1], w.title); put(b.children[2], w.text); b.dataset.mem = '1'; b.hidden = false; clearTimeout(newsTimer); if (!w.hard) newsTimer = setTimeout(() => { b.hidden = true; }, 30000); return; }
  if (w && !$('news').hidden && $('news').dataset.mem) return;
  const n = S.news; if (!n || n.id === newsId) return; newsId = n.id; if (!S.pages.some(p => p.mail)) return;
  let m; try { m = unseal(n); } catch (e) { return; }
  const b = $('news'); delete b.dataset.mem; put(b.children[1], m.from || '보낸 사람 없음'); put(b.children[2], (m.subject || '제목 없음') + (m.n > 1 ? ' 외 ' + (m.n - 1) + '통' : '')); b.hidden = false; clearTimeout(newsTimer); newsTimer = setTimeout(() => { b.hidden = true; }, 9000);
}
$('news').onclick = () => { $('news').hidden = true; if ($('news').dataset.mem) return; const i = S.pages.findIndex(p => p.mail); if (i >= 0) goPage(i); };

/* ---- 화면 켜두기. 웹 페이지는 아이패드의 자동 잠금 설정을 못 바꿔서, 켜둘 동안만 소리 없는 영상을 틀어 잠기지 않게 함.
   http라 Wake Lock을 못 쓰고, 영상은 소리 트랙이 있고 loop가 아니어야 iPadOS가 화면을 안 끔 ---- */
const AW = Object.assign({ mode: 'auto', off: 10, until: 0 }, (() => { try { return JSON.parse(store.get('awake') || '{}'); } catch (e) { return {}; } })());
let film = null, filmOk = false, touched = Date.now(), wakeLock = null;
const saveAwake = () => store.set('awake', JSON.stringify(AW));
// 사람이 마지막으로 뭘 한 지 몇 초인지. 아이패드 터치, PC 키보드와 마우스, Claude한테 한 말 중 가장 최근
function awayFor() { const mine = (Date.now() - touched) / 1000; return S.away == null ? mine : Math.min(mine, S.away + (Date.now() - got) / 1000); }
function awakeWant() { return AW.mode === 'auto' ? awayFor() < AW.off * 60 : AW.mode === 'until' ? Date.now() < AW.until : AW.mode === 'always'; }
fetch('/awake.mp4').then(r => r.arrayBuffer()).then(b => {
  let s = ''; new Uint8Array(b).forEach(x => { s += String.fromCharCode(x); });
  film = document.createElement('video'); film.id = 'film'; film.setAttribute('playsinline', ''); film.title = '화면 켜두는 중'; film.src = 'data:video/mp4;base64,' + btoa(s);
  film.addEventListener('pause', () => { filmOk = false; }); document.body.append(film);
}).catch(() => {});
async function hold(byHand) {   // 처음 한 번은 손으로 누른 순간에만 틀 수 있음
  if (navigator.wakeLock) { if (!wakeLock) try { wakeLock = await navigator.wakeLock.request('screen'); wakeLock.addEventListener('release', () => { wakeLock = null; }); filmOk = true; return; } catch (e) { wakeLock = null; } else return; }
  if (!film || (filmOk && !film.paused)) return;
  try { await film.play(); filmOk = true; } catch (e) { filmOk = false; }
  drawAwake();
}
function letGo() { if (wakeLock) { wakeLock.release(); wakeLock = null; } if (film && !film.paused) film.pause(); filmOk = false; }
function tickAwake() {
  if (film && film.currentTime > 480) film.currentTime = 0;   // 10분짜리. 끝나기 전에 처음으로
  if (AW.mode === 'until' && Date.now() >= AW.until) { AW.mode = 'auto'; saveAwake(); }
  if (awakeWant()) { if (!document.hidden) hold(); } else letGo();
  drawAwake();
}
function drawAwake() {
  const left = Math.ceil((AW.until - Date.now()) / 60000), on = awakeWant(), t = AW.mode === 'auto' ? '사람 있으면 켜둠' : AW.mode === 'until' ? '켜둠 ' + (left > 59 ? Math.floor(left / 60) + '시간 ' : '') + left % 60 + '분 더' : AW.mode === 'always' ? '화면 계속 켜둠' : '화면 켜두기 꺼짐';
  put($('awake'), on && !filmOk ? '화면을 한 번 눌러줘' : t); look($('awake'), AW.mode === 'none' ? '' : on && filmOk ? 'on' : 'wait'); look($('clock'), on && !filmOk ? 'card need' : 'card');
}
function pick(id, list, now, fn) { const g = $(id); g.textContent = ''; for (const [v, t] of list) { const b = el('button', '', t); b.setAttribute('aria-pressed', String(v === now)); b.onclick = () => { fn(v); saveAwake(); tickAwake(); drawAwakeBox(); }; g.append(b); } }
function drawAwakeBox() {
  const left = AW.mode === 'until' ? 'until' : AW.mode;
  pick('awake-mode', [['auto', '사람 있으면'], ['60', '1시간'], ['120', '2시간'], ['always', '계속'], ['none', '안 켜둠']], left, v => { if (v > 0) { AW.mode = 'until'; AW.until = Date.now() + v * 60000; } else AW.mode = v; });
  if (AW.mode === 'until') { const h = Math.round((AW.until - Date.now()) / 60000) > 60 ? 2 : 1; $('awake-mode').children[h].setAttribute('aria-pressed', 'true'); }
  pick('awake-off', [[3, '3분'], [5, '5분'], [10, '10분'], [20, '20분'], [30, '30분'], [60, '1시간']], AW.off, v => { AW.off = v; });
  $('awake-auto').hidden = AW.mode !== 'auto';
  $('awake-say').textContent = AW.mode === 'auto' ? '아이패드를 만지거나, 이 PC를 쓰거나, Claude한테 말하면 사람이 있는 걸로 봐. 놓은 뒤에는 아이패드의 자동 잠금 시간대로 꺼져.' : AW.mode === 'none' ? '아이패드에 정해 둔 자동 잠금 시간대로 꺼져.' : '시간이 지나거나 바꿀 때까지 화면이 안 꺼져.';
}
$('clock').onclick = () => { drawAwakeBox(); $('awake-box').hidden = false; }; $('awake-close').onclick = () => { $('awake-box').hidden = true; };
$('awake-box').onclick = e => { if (e.target === $('awake-box')) $('awake-box').hidden = true; };
// 아이패드를 다시 켜면 사람이 온 것. 바로 다시 붙잡고, 안 되면 다음에 누를 때 붙잡음
document.addEventListener('visibilitychange', () => { if (document.hidden) return; touched = Date.now(); tickAwake(); });
for (const k of ['pointerdown', 'touchend', 'click', 'keydown']) document.addEventListener(k, () => { touched = Date.now(); if (awakeWant()) hold(true); }, { capture: true, passive: true });

/* ---- 메모: 글자는 아이패드의 손글씨 입력이 바꿔주고, 손글씨는 획을 그대로 그려서 PNG로 보냄 ---- */
let inkOn = store.get('memo-kind') === 'ink', erasing = false, strokes = [], cur = null, penId = null, penSeen = store.get('pen') === '1', saving = false, tried = null, noteTimer = 0;
try { strokes = JSON.parse(store.get('memo-ink') || '[]'); } catch (e) { strokes = []; }
const box = $('memo-text'), ink = $('ink'), PAPER = '#fbfbf9', INK = '#14191c';
box.value = store.get('memo-draft') || '';

function note(msg, bad) { const n = $('memo-note'); clearTimeout(noteTimer); n.textContent = msg; n.className = bad ? 'bad' : ''; if (!bad) noteTimer = setTimeout(drawMemo, 4000); }
function setMemo(on) { memo = on; if (on) calTemp = false; askOpen = false; store.set('deck-mode', on ? 'memo' : 'deck'); if (!on) box.blur(); drawMemo(); drawKeys(true); drawAsk(); }
function setKind(on) { inkOn = on; erasing = false; store.set('memo-kind', on ? 'ink' : 'text'); if (on) box.blur(); drawMemo(); }
function drawMemo() {
  $('memo').hidden = !memo;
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
$('memo-open').onclick = async () => { try { const r = await call('/api/memo_open', onPc()); note(r.msg, !r.ok); } catch (e) { note('PC에 안 닿았어', true); } };
window.addEventListener('resize', () => { if (memo && inkOn) sizeInk(); calDrawn = ''; drawCal(); });

/* ---- 연결 키 입력 ---- */
$('pair-form').onsubmit = e => { e.preventDefault(); key = clean($('pair-key').value); store.set('deck-key', key); $('pair').hidden = true; if (document.activeElement) document.activeElement.blur(); S.v = -1; poll(); };

/* ---- 돌리기 ---- */
let turn = 0, abort = null;
function draw(force) { drawKeys(force); drawTop(); drawAsk(); drawNews(); if (mailOn() && S.mailv !== mailV) loadMail(); else drawMail(); }
async function poll() {
  const me = ++turn; let fails = 0; if (abort) abort.abort();
  while (me === turn) {
    if (!key) { $('pair').hidden = false; return; }
    if (document.hidden) return;   // 화면이 꺼지면 쉬고, 켜지면 다시 시작
    abort = new AbortController(); const stop = setTimeout(() => abort.abort(), 55000);
    try {
      const s = await call('/api/state', { v: S.v, short: true }, true, abort.signal); if (me !== turn) return;
      const lost = fails > 1; fails = 0;
      if (s.same) { S.away = s.away == null ? null : s.away - (Date.now() - got) / 1000; if (lost || $('toast').classList.contains('stay')) toast('연결됐어'); continue; }
      S = s; got = Date.now();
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
document.addEventListener('visibilitychange', () => { if (document.hidden) { turn++; if (abort) abort.abort(); } else { drawClock(); drawTop(); poll(); } });
for (const e of ['gesturestart', 'contextmenu', 'dblclick']) document.addEventListener(e, x => { if (x.target !== box) x.preventDefault(); });
document.addEventListener('touchmove', e => { if (!e.target.closest('#ask-body, #memo-text, #cal ul, #mail-list')) e.preventDefault(); }, { passive: false });
// 시계가 넘어갈 때와 20초마다만 돎. 바뀐 글자만 고침
function tick() { if (!document.hidden) { drawClock(); drawTop(); tickAwake(); } setTimeout(tick, Math.min(20000, 60050 - Date.now() % 60000)); }
tick(); drawMemo();
fetch('/icons.json').then(r => r.json()).then(j => { icons = j; $('cal-prev').replaceChildren(icon('arrow-left')); $('cal-next').replaceChildren(icon('arrow-right')); drawKeys(true); }).catch(() => {});
poll();
