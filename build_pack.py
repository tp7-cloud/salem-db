#!/usr/bin/env python3
"""Pacchetto prodotti completo per l'app Salem.

Legge l'intero export CSV di Open Food Facts (tutti i paesi), tiene ogni prodotto con nome e
valori nutrizionali credibili e produce:
  out/manifest.json      indice del pacchetto (versione, conteggi, offset dei blocchi)
  out/cNN.bin            50 file, ognuno è una concatenazione di 20 "shard" gzip (1000 shard in tutto,
                         per ultime 3 cifre del codice a barre). L'app salva ogni shard compresso e lo
                         decomprime solo quando serve.
  out/search.json.gz     indice di ricerca per nome dei prodotti più diffusi (Europa in testa)
I dati sono di Open Food Facts (licenza ODbL): https://world.openfoodfacts.org
"""
import argparse, datetime, gzip, io, json, os, shutil, subprocess, sys
import offlib
from offlib import log, download, parse_row, OFF_URL, fnum

EU = ('en:italy', 'en:france', 'en:germany', 'en:spain', 'en:switzerland', 'en:belgium', 'en:austria', 'en:netherlands',
      'en:portugal', 'en:united-kingdom', 'en:ireland', 'en:luxembourg', 'en:greece', 'en:poland', 'en:czech-republic',
      'en:sweden', 'en:denmark', 'en:finland', 'en:norway', 'en:romania', 'en:hungary', 'en:croatia', 'en:slovenia',
      'en:slovakia', 'en:bulgaria', 'en:lithuania', 'en:latvia', 'en:estonia', 'en:malta', 'en:cyprus', 'en:san-marino')
N_SHARDS, PER_CHUNK = 1000, 20


def lines(path):
    tool = 'pigz' if shutil.which('pigz') else 'gzip'
    p = subprocess.Popen([tool, '-dc', path], stdout=subprocess.PIPE, bufsize=1 << 20)
    for raw in p.stdout:
        yield raw.decode('utf-8', 'replace')
    p.wait()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--csv', help='CSV gzip già scaricato')
    ap.add_argument('--out', default='out')
    ap.add_argument('--search', type=int, default=200000)
    ap.add_argument('--tag', default='')
    ap.add_argument('--limit', type=int, default=0, help='solo per prove: righe massime')
    a = ap.parse_args()
    src = a.csv or download(OFF_URL, os.path.join('cache', 'off.csv.gz'))
    if not src:
        sys.exit('download fallito')
    it = lines(src)
    header = next(it).rstrip('\n').split('\t')
    col = {h: i for i, h in enumerate(header)}
    g = lambda r, k: r[col[k]] if k in col and col[k] < len(r) else ''
    rows = {}
    seen = bad = 0
    for line in it:
        r = line.rstrip('\n').split('\t')
        if len(r) < len(header) - 5:
            bad += 1
            continue
        seen += 1
        if a.limit and seen > a.limit:
            break
        if seen % 500000 == 0:
            log(f'{seen} righe lette, {len(rows)} prodotti validi')
        try:
            res = parse_row(r, g)
        except Exception:
            res = None
        if res is None:
            continue
        code, pop, rec = res
        ct = g(r, 'countries_tags')
        eu = any(c in ct for c in EU)
        pop = pop + (60 if 'en:italy' in ct else 25 if eu else 0)
        old = rows.get(code)
        if old is None or pop > old[0]:
            rows[code] = (pop, json.dumps(rec, ensure_ascii=False, separators=(',', ':')), eu)
    log(f'righe lette: {seen} · prodotti validi: {len(rows)} · malformate: {bad}')

    out = a.out
    if os.path.isdir(out):
        shutil.rmtree(out)
    os.makedirs(out)
    shards = [[] for _ in range(N_SHARDS)]
    for code, (_, js, _) in rows.items():
        shards[int(code[-3:])].append(f'"{code}":{js}')
    chunks, total = [], 0
    for c in range(N_SHARDS // PER_CHUNK):
        fn = f'c{c:02d}.bin'
        idx, off = [], 0
        with open(os.path.join(out, fn), 'wb') as fh:
            for s in range(c * PER_CHUNK, (c + 1) * PER_CHUNK):
                blob = gzip.compress(('{' + ','.join(shards[s]) + '}').encode('utf-8'), 9)
                fh.write(blob)
                idx.append([f'{s:03d}', off, len(blob)])
                off += len(blob)
        chunks.append({'f': fn, 'bytes': off, 'shards': idx})
        total += off
    log('shard scritti:', total // (1 << 20), 'MB')

    top = sorted(rows.items(), key=lambda kv: -kv[1][0])[:a.search]
    search = []
    for code, (_, js, _) in top:
        rec = json.loads(js)
        gi = lambda i: rec[i] if len(rec) > i else None
        search.append([code, rec[0], rec[1], rec[2], rec[3], rec[4], rec[5], gi(15), rec[10], gi(11), gi(16)])
    sb = gzip.compress(json.dumps(search, ensure_ascii=False, separators=(',', ':')).encode('utf-8'), 9)
    with open(os.path.join(out, 'search.json.gz'), 'wb') as fh:
        fh.write(sb)
    total += len(sb)
    man = {'v': 1, 'tag': a.tag, 'date': datetime.date.today().isoformat(), 'n': len(rows), 'eu': sum(1 for v in rows.values() if v[2]),
           'shards': N_SHARDS, 'chunks': chunks, 'search': {'f': 'search.json.gz', 'n': len(search), 'bytes': len(sb)},
           'bytes': total, 'source': 'Open Food Facts', 'license': 'ODbL 1.0 – https://opendatacommons.org/licenses/odbl/1-0/'}
    with open(os.path.join(out, 'manifest.json'), 'w') as fh:
        json.dump(man, fh, separators=(',', ':'))
    log(f"pacchetto: {man['n']} prodotti ({man['eu']} venduti in Europa), {total // (1 << 20)} MB, ricerca {len(search)}")


if __name__ == '__main__':
    main()
