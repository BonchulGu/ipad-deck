/* 받은편지함을 읽기만 해서 이 PC(127.0.0.1)의 버튼판 서버에 목록을 보냄.
   보내는 것: 보낸 사람 이름, 제목, 시각, 읽었는지, 별표. 본문, 주소, 첨부는 안 읽고 안 보냄.
   key.js는 deck.py newmail이 만들고, 그 키로는 메일 목록 넣기만 됨. */
'use strict';
const DAY = 86400000, MOST = 60;
let timer = 0, busy = false, again = false;

const who = a => { const m = /^\s*"?([^"<]*?)"?\s*<([^>]*)>/.exec(a || ''); return ((m && (m[1] || m[2])) || a || '').trim(); };

// 목록은 여러 장으로 나뉘어 옴. 받은편지함이 커도 days 안쪽만 봄
async function find(folders, days, more) {
  const out = []; if (!folders.length) return out;
  let page = await messenger.messages.query({ folderId: folders, fromDate: new Date(Date.now() - days * DAY), ...more });
  for (let i = 0; i < 40; i++) {
    out.push(...page.messages); if (!page.id) break;
    page = await messenger.messages.continueList(page.id);
  }
  return out.sort((a, b) => b.date - a.date).slice(0, MOST);
}

async function look() {
  const boxes = await messenger.folders.query({ specialUse: ['inbox'] }), ids = boxes.map(f => f.id);
  let unread = 0;
  for (const id of ids) unread += (await messenger.folders.getFolderInfo(id)).unreadMessageCount || 0;
  const all = new Map();
  for (const m of [...await find(ids, 14, {}), ...await find(ids, 60, { unread: true })]) all.set(m.id, m);
  return { unread, boxes: ids.length, rows: [...all.values()].map(m => ({ id: String(m.id), from: who(m.author), subject: m.subject || '', at: Math.floor(m.date.getTime() / 1000), unread: !m.read, star: !!m.flagged })) };
}

async function send() {
  if (busy) { again = true; return; }
  busy = true;
  try {
    let d; try { d = await look(); } catch (e) { d = { error: '썬더버드에서 목록을 못 읽었어' }; console.error(e); }
    await fetch('http://127.0.0.1:' + DECK.port + '/hook/mail', { method: 'POST', body: JSON.stringify(d), headers: { Authorization: 'Bearer ' + DECK.key } });
  } catch (e) { /* 버튼판 서버가 꺼져 있음. 1분 뒤에 다시 */ }
  busy = false; if (again) { again = false; soon(); }
}
function soon() { clearTimeout(timer); timer = setTimeout(send, 1500); }

messenger.messages.onNewMailReceived.addListener(soon);
for (const k of ['onUpdated', 'onMoved', 'onDeleted', 'onCopied']) messenger.messages[k].addListener(soon);
setInterval(send, 60000); send();
