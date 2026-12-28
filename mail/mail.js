/* 받은편지함과 나눠 둔 폴더를 읽기만 해서 이 PC(127.0.0.1)의 버튼판 서버에 목록을 보냄.
   보내는 것: 보낸 사람 이름, 제목, 시각, 읽었는지, 별표, 폴더 이름. 본문, 주소, 첨부는 안 읽고 안 보냄.
   key.js는 deck.py newmail이 만들고, 그 키로는 메일 목록 넣기만 됨. */
'use strict';
const DAY = 86400000, MOST = 60;
let timer = 0, busy = false, again = false;

const who = a => { const m = /^\s*"?([^"<]*?)"?\s*<([^>]*)>/.exec(a || ''); return ((m && (m[1] || m[2])) || a || '').trim(); };

// 목록은 여러 장으로 나뉘어 옴. 폴더가 커도 days 안쪽만 봄
async function find(id, days, more) {
  const out = [];
  let page = await messenger.messages.query({ folderId: [id], fromDate: new Date(Date.now() - days * DAY), ...more });
  for (let i = 0; i < 40; i++) {
    out.push(...page.messages); if (!page.id) break;
    page = await messenger.messages.continueList(page.id);
  }
  return out;
}
const newest = list => list.sort((a, b) => b.date - a.date).slice(0, MOST);

// 새 메일이 아닌 폴더. 보낸 편지함이나 휴지통은 썬더버드가 알려주지만, Outlook의 보낼 편지함, 메모 같은 것은 이름으로만 알 수 있음
const SKIP = /^(보낸 ?편지함|보낼 ?편지함|임시 ?보관함|보관|지운 ?편지함|삭제된 ?항목|정크.*|스팸.*|광고.*|대화 ?(내용|기록)|동기화 ?문제|메모|일정|연락처|작업|업무 ?일지|sent( items| mail)?|outbox|unsent messages|drafts|archives?|trash|deleted( items)?|junk.*|spam.*|promotions?|conversation history|sync issues|notes|calendar|contacts|tasks|journal|rss.*)$/i;
async function boxes() {
  const all = (await messenger.folders.query({})).filter(f => f.path !== '/' && !f.isRoot && !f.isVirtual && !f.isUnified && !f.isTag);
  const feeds = new Set((await messenger.accounts.list(false)).filter(a => a.type === 'rss' || a.type === 'nntp').map(a => a.id));
  const use = f => f.specialUse || [], out = all.filter(f => !use(f).includes('inbox') && (use(f).length || SKIP.test(f.name)));
  return all.filter(f => !feeds.has(f.accountId) && !out.some(o => o.accountId === f.accountId && (f.path === o.path || f.path.startsWith(o.path + '/'))));
}

async function look() {
  const list = await boxes(), near = [], left = [];
  let unread = 0, bad = null, ok = 0;
  for (const { id, name, specialUse } of list) {
    const box = (specialUse || []).includes('inbox') ? '받은 편지함' : name;
    try {   // 한 번도 안 열린 폴더는 못 읽을 때가 있음. 그 폴더만 건너뜀
      const a = await find(id, 14, {}), b = await find(id, 60, { unread: true });
      unread += (await messenger.folders.getFolderInfo(id)).unreadMessageCount || 0;
      for (const m of [...a, ...b]) m.box = box;
      near.push(...a); left.push(...b); ok++;
    } catch (e) { bad = e; }
  }
  if (bad && !ok) throw bad;
  const all = new Map();
  for (const m of [...newest(near), ...newest(left)]) all.set(m.id, m);
  return { unread, boxes: ok, rows: [...all.values()].map(m => ({ id: String(m.id), from: who(m.author), subject: m.subject || '', at: Math.floor(m.date.getTime() / 1000), unread: !m.read, star: !!m.flagged, box: m.box })) };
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
