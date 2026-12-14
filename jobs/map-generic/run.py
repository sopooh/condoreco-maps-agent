# Mappe generiche per i caroselli: legge le ricette in recipes/*.json (scritte dal Map Creator),
# scarica il dataset pubblico, lo collega ai quartieri (Milano NIL, Roma zone urbanistiche),
# fa i conti, controlla la copertura e disegna la mappa. Risultato in out/<id>/result.json + map.jpg.
# I numeri vengono sempre dal file scaricato: se qualcosa non torna la ricetta viene scartata con il motivo.
import csv, difflib, io, json, math, os, re, sys, traceback, unicodedata, urllib.request, zipfile
from shapely.geometry import shape, Point
from shapely.prepared import prep
from PIL import Image, ImageDraw

HERE = os.path.dirname(os.path.abspath(__file__))
UA = {'User-Agent': 'Mozilla/5.0 condoreco-map-creator/1.0', 'Accept': '*/*'}


def get(url, timeout=240):
    with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=timeout) as r:
        return r.read()


def norm(s):
    s = unicodedata.normalize('NFKD', str(s)).encode('ascii', 'ignore').decode().upper()
    s = re.sub(r'\bS\.\s*', 'SAN ', s)
    s = re.sub(r'[^A-Z0-9 ]+', ' ', s)
    return re.sub(r'\s+', ' ', s).strip()


def num(v):
    if v is None:
        return None
    if isinstance(v, (int, float)):
        return float(v)
    t = str(v).strip().replace(' ', '').replace(' ', '')
    if not t or t in ('-', '..', 'n.d.', 'nd'):
        return None
    if re.fullmatch(r'-?\d{1,3}(\.\d{3})+(,\d+)?', t):
        t = t.replace('.', '')
    t = t.replace(',', '.')
    try:
        return float(t)
    except ValueError:
        return None


# ── lettura dataset ─────────────────────────────────────────────
def records(d):
    if d['url'].startswith('repo:'):  # file già nel repository (prove e mappe interne)
        raw = open(os.path.join(HERE, '..', '..', d['url'][5:]), 'rb').read()
    else:
        raw = get(d['url'])
    fmt = (d.get('format') or '').lower() or d['url'].split('?')[0].rsplit('.', 1)[-1].lower()
    if fmt == 'zip':
        z = zipfile.ZipFile(io.BytesIO(raw))
        inner = d.get('zip_file') or next(n for n in z.namelist() if n.lower().endswith(('.csv', '.json', '.geojson', '.xlsx')))
        raw = z.read(inner); fmt = inner.rsplit('.', 1)[-1].lower()
    if fmt in ('csv', 'txt'):
        for enc in (d.get('encoding'), 'utf-8-sig', 'latin-1'):
            if not enc:
                continue
            try:
                txt = raw.decode(enc); break
            except UnicodeDecodeError:
                pass
        head = txt[:3000]
        delim = d.get('delimiter') or max([';', ',', '\t', '|'], key=head.count)
        return list(csv.DictReader(io.StringIO(txt), delimiter=delim))
    if fmt in ('json', 'geojson'):
        js = json.loads(raw.decode('utf-8-sig'))
        if isinstance(js, dict) and js.get('type') == 'FeatureCollection':
            out = []
            for f in js['features']:
                r = dict(f.get('properties') or {})
                g = f.get('geometry')
                if g:
                    c = shape(g).representative_point()
                    r['__lon'], r['__lat'] = c.x, c.y
                out.append(r)
            return out
        for k in (d.get('json_path') or '').split('.'):
            if k:
                js = js[k]
        if isinstance(js, dict):
            js = next((v for v in js.values() if isinstance(v, list)), [])
        return js
    if fmt in ('xlsx', 'xls'):
        import openpyxl
        wb = openpyxl.load_workbook(io.BytesIO(raw), read_only=True, data_only=True)
        ws = wb[d['sheet']] if d.get('sheet') else wb.worksheets[0]
        rows = list(ws.iter_rows(values_only=True))
        hr = int(d.get('header_row', 1)) - 1
        hdr = [str(h).strip() if h is not None else f'col{i}' for i, h in enumerate(rows[hr])]
        return [dict(zip(hdr, r)) for r in rows[hr + 1:]]
    raise ValueError(f'formato non gestito: {fmt}')


def col(r, name):
    if name in r:
        return r[name]
    low = {str(k).strip().lower(): k for k in r}
    k = low.get(str(name).strip().lower())
    return r[k] if k is not None else None


# ── collegamento ai quartieri ───────────────────────────────────
def matcher(areas):
    by_id = {norm(a['id']): a for a in areas}
    by_name = {norm(a['name']): a for a in areas}
    names = list(by_name)
    cache = {}

    def find(v):
        if v is None:
            return None
        key = norm(v)
        if key in cache:
            return cache[key]
        a = by_id.get(key) or by_name.get(key)
        if not a and re.fullmatch(r'\d+(\.0)?', key or ''):
            a = by_id.get(str(int(float(key))))
        if not a and key:
            m = difflib.get_close_matches(key, names, n=1, cutoff=0.86)
            if m:
                a = by_name[m[0]]
            else:  # nomi composti: "BRERA" contro "BRERA - ..."
                hits = [n for n in names if n.startswith(key + ' ') or key.startswith(n + ' ')]
                if len(hits) == 1:
                    a = by_name[hits[0]]
        cache[key] = a
        return a
    return find


def compute(rec, areas):
    d = rec['data']
    rows = records(d)
    for c, v in (d.get('filter') or {}).items():
        rows = [r for r in rows if str(col(r, c)).strip().lower() == str(v).strip().lower()]
    mode = d.get('mode', 'value')
    vals, unmatched = {}, set()
    if mode == 'count_points':
        prepped = [(a, prep(a['geom'])) for a in areas]
        for r in rows:
            lat = num(col(r, d.get('lat_col', '__lat'))); lon = num(col(r, d.get('lon_col', '__lon')))
            if lat is None or lon is None:
                continue
            if abs(lat) > 90:  # colonne scambiate
                lat, lon = lon, lat
            p = Point(lon, lat)
            a = next((a for a, pg in prepped if pg.contains(p)), None)
            if a:
                vals[a['id']] = vals.get(a['id'], 0) + 1
        for a in areas:
            vals.setdefault(a['id'], 0)
            if d.get('per_km2'):
                vals[a['id']] = vals[a['id']] / max(a['km2'], 0.05)
    else:
        find = matcher(areas)
        acc = {}
        for r in rows:
            a = find(col(r, d['area_col']))
            if not a:
                v = col(r, d['area_col'])
                if v not in (None, ''):
                    unmatched.add(str(v))
                continue
            if mode == 'ratio':
                n_, dn = num(col(r, d['num_col'])), num(col(r, d['den_col']))
                if n_ is None or dn is None:
                    continue
                s = acc.setdefault(a['id'], [0.0, 0.0]); s[0] += n_; s[1] += dn
            else:
                v = num(col(r, d['value_col']))
                if v is None:
                    continue
                acc.setdefault(a['id'], []).append(v)
        for k, v in acc.items():
            if mode == 'ratio':
                if v[1] > 0:
                    vals[k] = v[0] / v[1] * float(d.get('scale', 100))
            else:
                agg = d.get('agg', 'sum')
                vals[k] = sum(v) if agg == 'sum' else (sum(v) / len(v) if agg == 'mean' else v[-1])
    return vals, rows, sorted(unmatched)[:30]


# ── mappa ───────────────────────────────────────────────────────
def maptiler_key():
    k = os.environ.get('MAPTILER_KEY') or ''
    if k:
        return k
    try:
        html = get('https://www.condoreco.com/cerca').decode('utf-8', 'replace')
        for src in sorted(set(re.findall(r'/_next/static/chunks/[^"\']+\.js', html))):
            js = get('https://www.condoreco.com' + src).decode('utf-8', 'replace')
            m = re.search(r'"([A-Za-z0-9]{16,40})"\s*\|\|\s*"get_your_own', js) or re.search(r'api\.maptiler\.com[^"\'`]*?key=([A-Za-z0-9]{16,40})', js)
            if m:
                return m.group(1)
    except Exception:
        pass
    return 'get_your_own_D6rA4zTHduk6KOKTXzGB'


COL = {'teal': (13, 103, 111), 'yellow': (244, 180, 0), 'orange': (232, 101, 26)}


def draw(areas, cls, path, zoom):
    T = 512

    def proj(lon, lat):
        s = math.sin(math.radians(lat)); n = T * 2 ** zoom
        return (lon + 180) / 360 * n, (0.5 - math.log((1 + s) / (1 - s)) / (4 * math.pi)) * n

    def polys(g):
        return [g] if g.geom_type == 'Polygon' else list(g.geoms)
    xs, ys = [], []
    for a in areas:
        for p in polys(a['geom']):
            for x, y in p.exterior.coords:
                px, py = proj(x, y); xs.append(px); ys.append(py)
    pad = 40
    x0, x1, y0, y1 = min(xs) - pad, max(xs) + pad, min(ys) - pad, max(ys) + pad
    W, H = int(x1 - x0), int(y1 - y0)
    key = maptiler_key()
    base = Image.new('RGBA', (W, H), (245, 246, 247, 255))
    for ty in range(int(y0 // T), int(y1 // T) + 1):
        for tx in range(int(x0 // T), int(x1 // T) + 1):
            try:
                t = Image.open(io.BytesIO(get(f'https://api.maptiler.com/maps/dataviz-v4/{zoom}/{tx}/{ty}.png?key={key}', 60))).convert('RGBA')
                if t.size != (T, T):
                    t = t.resize((T, T))
                base.paste(t, (int(tx * T - x0), int(ty * T - y0)))
            except Exception as ex:
                print('tile fallita', tx, ty, ex)
    S = 2
    over = Image.new('RGBA', (W * S, H * S), (0, 0, 0, 0)); d = ImageDraw.Draw(over)
    lines = Image.new('RGBA', (W * S, H * S), (0, 0, 0, 0)); dl = ImageDraw.Draw(lines)
    for a in areas:
        c = COL[cls[a['id']]] + (165,) if a['id'] in cls else (150, 150, 150, 60)
        for p in polys(a['geom']):
            pp = [((proj(x, y)[0] - x0) * S, (proj(x, y)[1] - y0) * S) for x, y in p.exterior.coords]
            d.polygon(pp, fill=c)
            dl.line(pp + [pp[0]], fill=(255, 255, 255, 230), width=2 * S)
    over = Image.alpha_composite(over, lines).resize((W, H), Image.LANCZOS)
    img = Image.alpha_composite(base, over).convert('RGB')
    if img.width > 1500:
        img = img.resize((1500, round(img.height * 1500 / img.width)), Image.LANCZOS)
    img.save(path, quality=88)
    return img.size


def load_areas(city):
    gj = json.load(open(os.path.join(HERE, 'areas', f'{city}.geojson')))
    out = []
    for f in gj['features']:
        g = shape(f['geometry'])
        lat = g.centroid.y
        km2 = g.area * (111.32 ** 2) * math.cos(math.radians(lat))
        out.append({'id': str(f['properties']['id']), 'name': f['properties']['name'], 'geom': g, 'km2': km2, 'pop': f['properties'].get('pop')})
    return out


def fmt(v, dec):
    s = f'{v:,.{dec}f}'.replace(',', 'X').replace('.', ',').replace('X', '.')
    return s


def run(rec):
    rid = rec['id']
    out = os.path.join(HERE, 'out', rid); os.makedirs(out, exist_ok=True)
    res = {'id': rid, 'ok': False, 'recipe': rec}
    try:
        city = rec['city']
        areas = load_areas(city)
        vals, rows, unmatched = compute(rec, areas)
        res['rows_read'] = len(rows)
        res['unmatched_sample'] = unmatched
        vals = {k: v for k, v in vals.items() if v is not None and math.isfinite(v)}
        cov = len(vals) / len(areas)
        res['coverage'] = round(cov, 3)
        errs = []
        if len(rows) == 0:
            errs.append('il file non contiene righe')
        if cov < float(rec.get('min_coverage', 0.6)):
            errs.append(f'solo {len(vals)} quartieri su {len(areas)} hanno un dato')
        if vals and len(set(round(v, 6) for v in vals.values())) < int(rec.get('min_distinct', 3)):
            errs.append('i valori sono quasi tutti uguali')
        if vals and min(vals.values()) < 0 and not rec.get('allow_negative'):
            errs.append('ci sono valori negativi')
        if errs:
            res['errors'] = errs
            return res
        srt = sorted(vals.values())
        t1, t2 = srt[len(srt) // 3], srt[2 * len(srt) // 3]
        if isinstance(rec.get('breaks'), list) and len(rec['breaks']) == 2:  # soglie fisse (es. calo / stabile / crescita)
            t1, t2 = float(rec['breaks'][0]), float(rec['breaks'][1])
        low, high = ('orange', 'teal') if rec.get('high_color') == 'teal' else ('teal', 'orange')
        cls = {k: (low if v < t1 else ('yellow' if v < t2 else high)) for k, v in vals.items()}
        dec = int(rec.get('decimals', 0))
        byid = {a['id']: a for a in areas}
        # classifiche solo su zone abitate davvero (a Roma ci sono zone archeologiche, parchi, cimiteri)
        min_pop = int(rec.get('min_pop', 8000 if city == 'roma' else 0))
        excl = {norm(x) for x in rec.get('exclude', [])}
        # Milano: parchi e aree quasi senza abitanti non entrano nelle classifiche
        if city == 'milano':
            excl |= {norm(a['name']) for a in areas if re.match(r'(?i)^(parco|giardini|bosco)', a['name'])}
            excl |= {norm(x) for x in ['Cascina Merlata', 'Ronchetto delle Rane', 'Triulzo Superiore', 'Quintosole', 'Chiaravalle', 'Cantalupa', 'Scalo Romana', 'Ortomercato', 'Assiano', 'Muggiano']}
        ok_rank = lambda k: (not min_pop or (byid[k].get('pop') or 0) >= min_pop) and norm(byid[k]['name']) not in excl
        ranked = sorted(((k, v) for k, v in vals.items() if ok_rank(k)), key=lambda kv: -kv[1])
        def row(k, v):
            return {'name': byid[k]['name'], 'value': fmt(v, dec), 'raw': v, 'color': cls[k]}
        size = draw(areas, cls, os.path.join(out, 'map.jpg'), int(rec.get('zoom', 12 if city == 'milano' else 11)))
        legend = rec.get('legend') or ['Valori bassi', 'Nella media', 'Valori alti']
        res.update({
            'ok': True, 'city': city, 'title': rec.get('title'), 'kicker': rec.get('kicker'), 'metric': rec.get('metric'),
            'source': rec.get('source'), 'thresholds': [t1, t2],
            'legend': [[low, legend[0]], ['yellow', legend[1]], [high, legend[2]]],
            'top': [row(k, v) for k, v in ranked[:5]], 'bottom': [row(k, v) for k, v in ranked[-5:][::-1]],
            'median': fmt(srt[len(srt) // 2], dec), 'ranking_note': f'Zone con almeno {min_pop:,} abitanti'.replace(',', '.') if min_pop else ('Classifiche senza parchi e aree quasi disabitate' if city == 'milano' else ''), 'areas_with_data': len(vals), 'areas_total': len(areas),
            'map': 'map.jpg', 'ratio': round(size[1] / size[0], 3),
        })
    except Exception as ex:
        res['errors'] = [f'{type(ex).__name__}: {ex}']
        res['trace'] = traceback.format_exc()[-1500:]
    finally:
        json.dump(res, open(os.path.join(out, 'result.json'), 'w'), ensure_ascii=False, indent=1)
    return res


if __name__ == '__main__':
    rdir = os.path.join(HERE, 'recipes')
    done = 0
    for fn in sorted(os.listdir(rdir)):
        if not fn.endswith('.json'):
            continue
        rec = json.load(open(os.path.join(rdir, fn)))
        rec.setdefault('id', fn[:-5])
        if os.path.exists(os.path.join(HERE, 'out', rec['id'], 'result.json')) and '--all' not in sys.argv:
            continue
        r = run(rec); done += 1
        print(rec['id'], 'ok' if r['ok'] else r.get('errors'))
    print('ricette elaborate:', done)
