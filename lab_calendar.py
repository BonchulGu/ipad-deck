"""구글 캘린더의 읽기 전용 주소(iCal)를 읽어서 앞으로 며칠의 일정을 돌려줌.

읽기만 함. 이 파일에는 일정을 만들거나 고치는 코드가 없고, 주소 자체도 읽기 전용이야.
제목, 시간, 장소만 남기고 설명, 참석자, 첨부는 읽자마자 버림.
주소는 비밀번호와 같아서 ~/.config/ipad-deck/calendar.url 에 나만 읽게 저장하고, 화면이나 기록에 안 씀.
"""
import calendar
import datetime as dt
import re
import urllib.error
import urllib.request

try:
    from zoneinfo import ZoneInfo
except ImportError:          # 파이썬 3.8
    ZoneInfo = None

URL_OK = re.compile(r'^https://calendar\.google\.com/calendar/ical/[^\s/?#]+/(?:private-[0-9a-f]+|public)/(?:basic|full)\.ics$')
MAX_BYTES = 30_000_000
DAYS = ('MO', 'TU', 'WE', 'TH', 'FR', 'SA', 'SU')
KEEP = ('UID', 'DTSTART', 'DTEND', 'DURATION', 'SUMMARY', 'LOCATION', 'RRULE', 'EXDATE', 'RDATE', 'RECURRENCE-ID', 'STATUS')
LINK = re.compile(r'(?:https?://|www\.)\S+', re.I)
HERE = dt.datetime.now().astimezone().tzinfo


class CalendarError(Exception):
    pass


class SameHost(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a):
        return None          # 주소에 비밀이 들어 있어서 딴 데로 안 따라감


def fetch(url, opener=None):
    if not URL_OK.match(url):
        raise CalendarError('주소 모양이 달라')
    try:
        with (opener or urllib.request.build_opener(SameHost)).open(url, timeout=25) as r:
            data = r.read(MAX_BYTES + 1)
    except urllib.error.HTTPError as e:
        if e.code == 404 and '/public/' in url:
            raise CalendarError('이건 공개 주소야. 연구실 캘린더는 공개가 아니라서 그 주소로는 안 열려 (404)') from None
        if e.code == 404:
            raise CalendarError('비공개 주소는 맞는데 구글에 그런 주소가 없대. 끝까지 복사됐는지 보고, 설정 화면을 새로 고친 뒤 다시 복사해줘 (404)') from None
        raise CalendarError('구글이 주소를 안 받았어 (%d)' % e.code) from None
    except (OSError, ValueError):
        raise CalendarError('구글에 연결이 안 돼') from None
    if len(data) > MAX_BYTES:
        raise CalendarError('캘린더가 너무 커')
    t = data.decode('utf-8', 'replace')
    if not t.lstrip().startswith('BEGIN:VCALENDAR'):
        raise CalendarError('캘린더 내용이 아니야')
    return t


# ---------------------------------------------------------------- 읽기

def blocks(t):
    """VEVENT마다 필요한 줄만. [{이름: [(옵션, 값)]}]"""
    out, cur, deep = [], None, 0
    for ln in re.sub(r'\r?\n[ \t]', '', t).splitlines():
        if ln == 'BEGIN:VEVENT':
            cur, deep = {}, 0
        elif cur is None:
            continue
        elif ln == 'END:VEVENT':
            out.append(cur)
            cur = None
        elif ln.startswith('BEGIN:'):   # 알림 같은 안쪽 덩어리는 건너뜀
            deep += 1
        elif ln.startswith('END:'):
            deep -= 1
        elif not deep:
            m = re.match(r'([A-Z-]+)((?:;[^:;="]+=(?:"[^"]*"|[^:;"]*))*):(.*)$', ln)
            if m and m.group(1) in KEEP:
                opt = dict(x.split('=', 1) for x in re.findall(r';([^:;="]+=(?:"[^"]*"|[^:;"]*))', m.group(2)))
                cur.setdefault(m.group(1), []).append((opt, m.group(3)))
    return out


def zone(name):
    name = (name or '').strip('"')
    if ZoneInfo and name:
        try:
            return ZoneInfo(name)
        except Exception:
            pass
    return HERE


def when(opt, v):
    """(값, 하루 종일인지). 시간이 있으면 시간대가 붙은 datetime, 하루 종일이면 date."""
    v = v.strip()
    if opt.get('VALUE') == 'DATE' or len(v) == 8:
        return dt.datetime.strptime(v[:8], '%Y%m%d').date(), True
    if v.endswith('Z'):
        return dt.datetime.strptime(v, '%Y%m%dT%H%M%SZ').replace(tzinfo=dt.timezone.utc), False
    return dt.datetime.strptime(v[:15], '%Y%m%dT%H%M%S').replace(tzinfo=zone(opt.get('TZID'))), False


def length(v):
    m = re.match(r'^([+-]?)P(?:(\d+)W)?(?:(\d+)D)?(?:T(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?)?$', v.strip())
    if not m:
        return dt.timedelta(0)
    w, d, h, mi, s = (int(x or 0) for x in m.groups()[1:])
    return dt.timedelta(weeks=w, days=d, hours=h, minutes=mi, seconds=s)


def words(v, limit):
    v = re.sub(r'\\([nN,;\\])', lambda m: ' ' if m.group(1) in 'nN' else m.group(1), v)
    v = LINK.sub('온라인 링크', v)     # 회의 링크에는 암호가 들어 있기도 해서 주소는 안 보여줌
    v = ''.join(c for c in v if c.isprintable())
    return ' '.join(v.split())[:limit]


# ---------------------------------------------------------------- 반복 일정

def month_days(y, m, rule):
    """그 달에서 규칙에 맞는 날들."""
    last = calendar.monthrange(y, m)[1]
    hit = None
    if rule['monthday']:
        hit = {d if d > 0 else last + 1 + d for d in rule['monthday']}
    if rule['day']:
        by = set()
        for n, w in rule['day']:
            ds = [d for d in range(1, last + 1) if dt.date(y, m, d).weekday() == w]
            if not n:
                by.update(ds)
            elif abs(n) <= len(ds):
                by.add(ds[n - 1] if n > 0 else ds[n])
        hit = by if hit is None else hit & by
    return sorted(d for d in hit or () if 1 <= d <= last)


def repeat(rrule, first, stop):
    """반복 규칙으로 날짜를 앞에서부터. first는 첫 날(date), stop 다음 날부터는 안 봄. 모르는 규칙이면 CalendarError."""
    r = dict(x.split('=', 1) for x in rrule.strip().split(';') if '=' in x)
    if set(r) - {'FREQ', 'INTERVAL', 'COUNT', 'UNTIL', 'BYDAY', 'BYMONTHDAY', 'BYMONTH', 'BYSETPOS', 'WKST'}:
        raise CalendarError('모르는 반복')
    step = max(1, int(r.get('INTERVAL', 1)))
    rule = {'monthday': [int(x) for x in r['BYMONTHDAY'].split(',')] if r.get('BYMONTHDAY') else [], 'day': []}
    for x in filter(None, r.get('BYDAY', '').split(',')):
        m = re.match(r'^([+-]?\d+)?(MO|TU|WE|TH|FR|SA|SU)$', x)
        if not m:
            raise CalendarError('모르는 반복')
        rule['day'].append((int(m.group(1) or 0), DAYS.index(m.group(2))))
    months = [int(x) for x in r['BYMONTH'].split(',')] if r.get('BYMONTH') else []
    pos = [int(x) for x in r['BYSETPOS'].split(',')] if r.get('BYSETPOS') else []
    f = r.get('FREQ')

    def pick(ds):
        ds = sorted(set(ds))
        if pos:
            ds = sorted({ds[p - 1 if p > 0 else p] for p in pos if abs(p) <= len(ds)})
        return ds

    if f == 'DAILY':
        d = first
        while d <= stop:
            if (not months or d.month in months) and (not rule['monthday'] or d.day in month_days(d.year, d.month, dict(rule, day=[]))) \
                    and (not rule['day'] or d.weekday() in [w for _, w in rule['day']]):
                yield d
            d += dt.timedelta(days=step)
    elif f == 'WEEKLY':
        wk = DAYS.index(r.get('WKST', 'MO'))
        d = first - dt.timedelta(days=(first.weekday() - wk) % 7)
        ws = sorted(((w - wk) % 7 for _, w in rule['day'])) or [(first.weekday() - wk) % 7]
        while d <= stop:
            for x in pick(d + dt.timedelta(days=w) for w in ws):
                if x >= first and (not months or x.month in months):
                    yield x
            d += dt.timedelta(weeks=step)
    elif f in ('MONTHLY', 'YEARLY'):
        y, m = first.year, first.month
        if f == 'YEARLY' and rule['day'] and not months:
            raise CalendarError('모르는 반복')
        while dt.date(y, m if f == 'MONTHLY' else 1, 1) <= stop:
            ds = []
            for mm in ([m] if f == 'MONTHLY' else sorted(months) or [first.month]):
                if f == 'MONTHLY' and months and mm not in months:
                    continue
                if rule['monthday'] or rule['day']:
                    ds += [dt.date(y, mm, x) for x in month_days(y, mm, rule)]
                elif first.day <= calendar.monthrange(y, mm)[1]:   # 31일이 없는 달은 건너뜀
                    ds.append(dt.date(y, mm, first.day))
            for x in pick(ds):
                if x >= first:
                    yield x
            if f == 'MONTHLY':
                k = y * 12 + m - 1 + step
                y, m = k // 12, k % 12 + 1
            else:
                y += step
    else:
        raise CalendarError('모르는 반복')


def starts(ev, begin, day0, day1):
    """이 일정이 시작하는 때들. day0에서 day1 사이에 걸칠 수 있는 것만."""
    allday = not isinstance(begin, dt.datetime)
    make = (lambda d: d) if allday else (lambda d: dt.datetime.combine(d, begin.timetz()))
    first = begin if allday else begin.date()
    skip = set()
    for opt, v in ev.get('EXDATE', []):
        for x in v.split(','):
            skip.add(same(when(opt, x)[0]))
    found = set()
    if ev.get('RRULE'):
        for _, rr in ev['RRULE']:
            m = re.search(r'UNTIL=(\w+)', rr)
            until = when({}, m.group(1))[0] if m else None
            m = re.search(r'COUNT=(\d+)', rr)
            left = int(m.group(1)) if m else None
            for d in repeat(rr, first, day1):
                s = make(d)
                if until is not None:
                    if isinstance(until, dt.datetime) and not allday:
                        if s > until:
                            break
                    elif d > (until if not isinstance(until, dt.datetime) else until.date()):
                        break
                if left is not None:
                    if not left:
                        break
                    left -= 1
                if day0 <= d <= day1:
                    found.add(s)
    if day0 <= first <= day1:
        found.add(begin)
    for opt, v in ev.get('RDATE', []):
        for x in v.split(','):
            s = when(opt, x.split('/')[0])[0]
            if day0 <= (s.date() if isinstance(s, dt.datetime) else s) <= day1:
                found.add(s)
    return [s for s in found if same(s) not in skip]


def same(v):
    """같은 때인지 견주는 값."""
    return v.astimezone(dt.timezone.utc) if isinstance(v, dt.datetime) else v


def agenda(text, today=None, days=7, tz=None):
    """today부터 며칠. text는 받은 글자나 blocks(글자). [{date, items: [{id, title, place, start, end, allday, from, to}]}], 못 읽은 반복 일정 수.
    여러 날에 걸친 일정은 날마다 하나씩 들어가고 id가 같음."""
    tz = tz or HERE
    today = today or dt.datetime.now(tz).date()
    last = today + dt.timedelta(days=days - 1)
    evs, moved, odd = blocks(text) if isinstance(text, str) else text, {}, 0
    for ev in evs:
        if ev.get('RECURRENCE-ID') and ev.get('UID'):
            moved.setdefault(ev['UID'][0][1], set()).add(same(when(*ev['RECURRENCE-ID'][0])[0]))
    out = {today + dt.timedelta(days=i): [] for i in range(days)}
    for num, ev in enumerate(evs):
        try:
            if not ev.get('DTSTART') or ev.get('STATUS', [({}, '')])[0][1].strip() == 'CANCELLED':
                continue
            begin, allday = when(*ev['DTSTART'][0])
            if ev.get('DTEND'):
                end = when(*ev['DTEND'][0])[0]
                span = end - begin if isinstance(end, dt.datetime) == (not allday) else dt.timedelta(0)
            elif ev.get('DURATION'):
                span = length(ev['DURATION'][0][1])
            else:
                span = dt.timedelta(days=1) if allday else dt.timedelta(0)
            pad = dt.timedelta(days=span.days + 2)
            again = not ev.get('RECURRENCE-ID') and (ev.get('RRULE') or ev.get('RDATE'))
            ss = starts(ev, begin, today - pad, last + dt.timedelta(days=2)) if again else [begin]
            gone = moved.get(ev['UID'][0][1], ()) if ev.get('UID') and not ev.get('RECURRENCE-ID') else ()
            for s in ss:
                if same(s) in gone:
                    continue
                e = s + span
                if allday:
                    a, b = s, max(s, e - dt.timedelta(days=1))
                else:
                    s, e = s.astimezone(tz), e.astimezone(tz)
                    a, b = s.date(), (e - dt.timedelta(seconds=1)).date() if e > s else s.date()
                d = max(a, today)
                while d <= min(b, last):
                    out[d].append({'id': '%d.%s' % (num, a.isoformat()),
                        'title': words(ev.get('SUMMARY', [({}, '')])[0][1], 120) or '제목 없음',
                        'place': words(ev.get('LOCATION', [({}, '')])[0][1], 80), 'allday': allday or (a < d < b),
                        'start': '' if allday or a < d else s.strftime('%H:%M'), 'end': '' if allday or d < b else e.strftime('%H:%M'),
                        'from': a.isoformat(), 'to': b.isoformat(), 'at': 0 if allday or a < d else int(s.timestamp()), 'till': 0 if allday else int(e.timestamp())})
                    d += dt.timedelta(days=1)
        except (CalendarError, ValueError, KeyError, IndexError, OverflowError):
            odd += 1
    for v in out.values():
        v.sort(key=lambda x: (not x['allday'], x['start'], x['title']))
    return [{'date': d.isoformat(), 'items': v} for d, v in sorted(out.items())], odd
