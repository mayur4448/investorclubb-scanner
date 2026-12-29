"""Adds new NSE end-of-day prices, then locks the site with the login held in GitHub secrets."""
import os, sys, json, gzip, base64, csv, io, time, hashlib, datetime as dt, urllib.request, urllib.error
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

BASE = os.environ.get('NSE_BASE', 'https://nsearchives.nseindia.com')
b64 = lambda b: base64.b64encode(b).decode()
num = lambda x: float(str(x).replace(',', '').strip())


def need(name):
    v = os.environ.get(name, '')
    if not v.strip():
        sys.exit(f'Secret {name} is missing. Add it under Settings, Secrets and variables, Actions.')
    return v


def seal(key, data):
    iv = os.urandom(12)
    return iv, AESGCM(key).encrypt(iv, data, None)


def get(path):
    """Returns text, or None when NSE has no file for that day (404)."""
    err = None
    for i in range(3):
        try:
            q = urllib.request.Request(BASE + path, headers={'User-Agent': 'Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 Chrome/130 Safari/537.36', 'Accept': '*/*', 'Referer': 'https://www.nseindia.com/'})
            return urllib.request.urlopen(q, timeout=40).read().decode('utf-8-sig', 'replace')
        except urllib.error.HTTPError as e:
            if e.code == 404:
                return None
            err = e
        except Exception as e:
            err = e
        time.sleep(3 * (i + 1))
    raise RuntimeError(f'NSE did not answer: {err}')


def rows(text):
    r = csv.reader(io.StringIO(text))
    head = [h.strip().upper() for h in next(r)]
    return [dict(zip(head, [c.strip() for c in x])) for x in r if len(x) >= len(head) - 1]


def split_factor(prev, op):
    """A fall of more than 22% overnight is treated as a split or bonus."""
    r = op / prev
    if r > .78:
        return 1
    near = min((1/2, 1/3, 2/3, 1/4, 3/4, 1/5, 2/5, 1/10, 1/20), key=lambda f: abs(r / f - 1))
    return near if abs(r / near - 1) < .12 else r


def today():
    if os.environ.get('TODAY'): return dt.date.fromisoformat(os.environ['TODAY'])
    return (dt.datetime.now(dt.timezone.utc) + dt.timedelta(hours=5, minutes=30)).date()


def day(B, d):
    """Adds one trading day. Returns False when there was no trading file."""
    s = d.strftime('%d%m%Y'); iso = d.isoformat()
    t = get(f'/products/content/sec_bhavdata_full_{s}.csv')
    if t is None:
        return False
    R = [x for x in rows(t) if x.get('SERIES') in ('EQ', 'BE')]
    got = None
    try: got = dt.datetime.strptime(R[0]['DATE1'], '%d-%b-%Y').date()
    except (IndexError, KeyError, ValueError): pass
    if got != d:
        # On holidays NSE can answer with a web page or with another day's file.
        print(f'{iso}: answer has {len(R)} price rows dated {got}, starts {t[:60]!r}')
        if (got and got != d) or d < today():
            return False
        raise RuntimeError('the price file is not ready yet')
    if len(R) < 1000:
        raise RuntimeError('the price file is incomplete')
    F = B['files']; old = {x[0]: x for x in F['stocks']}; H = {h['s']: h for h in F['hist']}; funds = set(F['market'][0]['funds'])
    known = {n[0] for n in F['names']}; wk = {}
    try:
        w = get(f'/content/CM_52_wk_High_low_{s}.csv') or ''
        k = w.upper().find('SYMBOL'); k = max(0, w.rfind('\n', 0, k) + 1)
        for x in rows(w[k:]) if w else []:
            try: wk[x['SYMBOL']] = (num(x['ADJUSTED_52_WEEK_HIGH']), num(x['ADJUSTED_52_WEEK_LOW']))
            except (KeyError, ValueError): pass
    except Exception as e:
        print('52-week file skipped:', e)
    new = {}; back = (d - dt.timedelta(days=30)).isoformat()
    for x in R:
        n = x['SYMBOL']
        if n in funds: continue
        try: o, h, l, c, pc, v, to = (num(x[k]) for k in ('OPEN_PRICE', 'HIGH_PRICE', 'LOW_PRICE', 'CLOSE_PRICE', 'PREV_CLOSE', 'TTL_TRD_QNTY', 'TURNOVER_LACS'))
        except ValueError: continue
        if min(o, h, l, c, pc) <= 0: continue
        q = split_factor(pc, o); C = B['cl'].setdefault(n, [])
        if q != 1:
            print('price adjusted for a likely split or bonus:', n, round(q, 4))
            for y in C: y[1] = round(y[1] * q, 2)
            for y in H.get(n, {'d': []})['d']:
                for j in range(1, 5): y[j] = round(y[j] * q, 2)
                y[5] = int(y[5] / q)
        C.append([iso, c]); del C[:-45]
        m = [y[1] for y in C if y[0] <= back]
        ho, lo = (old[n][8] * q, old[n][9] * q) if n in old else (h, l)
        hi52, lo52 = wk.get(n, (max(ho, h), min(lo, l)))
        new[n] = [n, o, h, l, round(pc * q, 2), c, round((c / (pc * q) - 1) * 100, 2), round(to / 100, 2), round(max(hi52, h), 2), round(min(lo52, l), 2), round((c / m[-1] - 1) * 100, 2) if m else None, x['SERIES']]
        if n not in H and n not in old and n not in known and len(C) == 1:
            H[n] = {'s': n, 'listed': iso, 'd': []}
        if n in H:
            H[n]['d'].append([iso, o, h, l, c, int(v)]); del H[n]['d'][:-130]
    F['stocks'] = sorted(new.values(), key=lambda r: -r[7]); F['hist'] = list(H.values())
    F['market'][0]['asof'] = iso; B['last'] = iso
    return True


def indices(B):
    """Fills in index closes for any trading day a series is missing, then works out sector returns."""
    plain = lambda s: ''.join(c for c in s.lower() if c.isalnum())
    days = sorted({y[0] for n in ('RELIANCE', 'TCS', 'INFY') for y in B['cl'].get(n, [])})[-12:]
    for iso in days:
        lack = [n for n, C in B['sec'].items() if iso not in {y[0] for y in C}]
        if not lack: continue
        try:
            t = get('/content/indices/ind_close_all_' + dt.date.fromisoformat(iso).strftime('%d%m%Y') + '.csv'); X = {}
            for x in rows(t or 'x'):
                try: X[plain(x['INDEX NAME'])] = num(x['CLOSING INDEX VALUE'])
                except (KeyError, ValueError): pass
            for n in lack:
                if plain(n) in X:
                    B['sec'][n] = sorted(B['sec'][n] + [[iso, X[plain(n)]]])[-150:]
                else: print(iso, 'index not found:', n, [q for q in X if 'smallcap400' in q or '400' in q][:8])
        except Exception as e:
            print(iso, 'index file skipped:', e)
    M = B['files']['market'][0]; d = dt.date.fromisoformat(B['last'])
    M['index'] = B['sec'].get('Nifty MidSmallcap 400', M['index'])[-125:]
    out = []
    for z in M['sectors']:
        C = B['sec'].get(z[0]); r = [z[0]]
        for n in (7, 30, 91):
            p = [y[1] for y in C or [] if y[0] <= (d - dt.timedelta(days=n)).isoformat()]
            r.append(round((C[-1][1] / p[-1] - 1) * 100, 2) if p else None)
        out.append(r if C else z)
    M['sectors'] = out


def codes(B):
    """Symbol to ISIN, used only by the live price option in the page."""
    C = json.load(open('isin.json')); C.update(B['files'].get('isin') or {})
    try:
        for x in rows(get('/content/equities/EQUITY_L.csv') or 'x'):
            if len(x.get('ISIN NUMBER', '')) == 12: C[x['SYMBOL']] = x['ISIN NUMBER']
    except Exception as e:
        print('ISIN list skipped:', e)
    B['files']['isin'] = C; have = {x[0] for x in B['files']['stocks']}
    print('ISIN codes for', len(have & set(C)), 'of', len(have), 'stocks')


def main():
    skey = base64.b64decode(need('SITE_KEY').strip()); cfg = json.load(open('config.json')); accounts = bool(cfg['url'])
    if accounts: secret = need('SUPABASE_SECRET_KEY').strip()
    else: user = need('SITE_USER'); pw = need('SITE_PASSWORD').strip('\r\n')
    if not accounts and len(pw) < 10:
        sys.exit('SITE_PASSWORD needs 10 characters or more.')
    raw = open('data.enc', 'rb').read()
    B = json.loads(gzip.decompress(AESGCM(skey).decrypt(raw[:12], raw[12:], None)))
    page = open('page.enc', 'rb').read()
    html = gzip.decompress(AESGCM(skey).decrypt(page[:12], page[12:], None)).decode()
    d = dt.date.fromisoformat(B['last']) + dt.timedelta(days=1); failed = None
    while d <= today():
        snap = json.dumps(B)
        try: print(d, 'added' if day(B, d) else 'no trading file')
        except Exception as e:
            failed = e; B = json.loads(snap); break
        d += dt.timedelta(days=1)
    indices(B); codes(B)
    iv, ct = seal(skey, gzip.compress(json.dumps(B, ensure_ascii=False, separators=(',', ':')).encode(), 9))
    open('data.enc', 'wb').write(iv + ct)
    F = {k + '.json': json.dumps(v, ensure_ascii=False, separators=(',', ':')) for k, v in B['files'].items()}
    ident = os.urandom(8).hex()
    P = gzip.compress(json.dumps({'id': ident, 'html': html, 'files': F}, ensure_ascii=False).encode(), 9)
    os.makedirs('site', exist_ok=True)
    if accounts:
        if not cfg['key'].startswith('sb_publishable_') or not secret.startswith('sb_secret_'):
            sys.exit('config.json needs the sb_publishable_ key and SUPABASE_SECRET_KEY needs the sb_secret_ key.')
        q = urllib.request.Request(cfg['url'].rstrip('/') + '/storage/v1/object/app/scanner.json.gz', data=P, method='POST', headers={'apikey': secret, 'Content-Type': 'application/octet-stream', 'x-upsert': 'true', 'Cache-Control': 'max-age=60'})
        try: urllib.request.urlopen(q, timeout=120).read()
        except urllib.error.HTTPError as e: sys.exit(f'Supabase refused the upload ({e.code}): {e.read()[:300]!r}. Was setup.sql run?')
        page = open('accounts.html').read().replace('__CONFIG__', json.dumps({'url': cfg['url'].rstrip('/'), 'key': cfg['key']}))
    else:
        n = 600000; key = hashlib.pbkdf2_hmac('sha256', (user.strip().lower() + '\0' + pw).encode(), base64.b64decode(B['salt']), n)
        iv, ct = seal(key, P);
        page = open('login.html').read().replace('__PAYLOAD__', json.dumps({'n': n, 'salt': B['salt'], 'iv': b64(iv), 'd': b64(ct)}))
    open('site/index.html', 'w').write(page)
    json.dump({'id': ident, 'asof': B['last']}, open('site/version.json', 'w'))
    print('Site built. Prices as of', B['last'])
    if failed: print(f'::warning::Newer prices could not be loaded: {failed}')


if __name__ == '__main__':
    main()
