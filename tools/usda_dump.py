#!/usr/bin/env python3
"""Estrae da USDA FoodData Central (SR Legacy e, se disponibile, FNDDS) un JSON compatto con i nutrienti
che servono a Salem: macronutrienti, vitamine, minerali, omega-3. Dati di pubblico dominio (USDA ARS)."""
import csv, gzip, io, json, os, re, sys, urllib.request, zipfile

SR = 'https://fdc.nal.usda.gov/fdc-datasets/FoodData_Central_sr_legacy_food_csv_2018-04.zip'
PAGE = 'https://fdc.nal.usda.gov/download-datasets'
NBR = {'203': 'p', '204': 'f', '205': 'carb', '208': 'kcal', '291': 'fib', '269': 'sug', '606': 'sf', '307': 'na', '221': 'alc',
       '320': 'vitA', '328': 'vitD', '323': 'vitE', '430': 'vitK', '401': 'vitC', '404': 'b1', '405': 'b2', '406': 'b3', '415': 'b6',
       '435': 'b9dfe', '417': 'b9', '418': 'b12', '301': 'ca', '303': 'fe', '304': 'mg', '306': 'k', '309': 'zn', '305': 'ph', '317': 'se',
       '629': 'epa', '621': 'dha', '631': 'dpa', '851': 'ala', '619': 'ala18', '255': 'water', '601': 'chol', '410': 'b5', '421': 'choline',
       '312': 'cu', '315': 'mn', '645': 'mufa', '646': 'pufa'}
UA = {'User-Agent': 'Mozilla/5.0 (salem-db)'}


def get(url, dest):
    if os.path.exists(dest) and os.path.getsize(dest) > 1e6:
        return dest
    print('scarico', url, flush=True)
    req = urllib.request.Request(url, headers=UA)
    with urllib.request.urlopen(req, timeout=600) as r, open(dest, 'wb') as fh:
        while True:
            b = r.read(1 << 20)
            if not b:
                break
            fh.write(b)
    return dest


def parse(zpath, kind):
    z = zipfile.ZipFile(zpath)
    names = z.namelist()
    def pick(suffix):
        for n in names:
            if n.endswith('/' + suffix) or n == suffix:
                return n
        return None
    def rd(n):
        return csv.DictReader(io.TextIOWrapper(z.open(pick(n)), encoding='utf-8'))
    nut = {}
    for r in rd('nutrient.csv'):
        nb = str(r.get('nutrient_nbr') or '').split('.')[0]
        if nb in NBR:
            nut[r['id']] = NBR[nb]
    cats = {}
    if pick('food_category.csv'):
        for r in rd('food_category.csv'):
            cats[r['id']] = r['description']
    wcat = {}
    if pick('wweia_food_category.csv'):
        for r in rd('wweia_food_category.csv'):
            wcat[r.get('wweia_food_category') or r.get('id')] = r.get('wweia_food_category_description') or r.get('description')
    foods = {}
    from collections import Counter
    dt = Counter()
    print(kind, 'file nello zip:', names[:40], flush=True)
    for r in rd('food.csv'):
        t = r.get('data_type') or ''
        dt[t] += 1
        if kind == 'fndds' and 'fndds' not in t and 'survey' not in t:
            continue
        if kind == 'sr' and t not in ('sr_legacy_food',):
            continue
        cid = r.get('food_category_id') or ''
        foods[r['fdc_id']] = {'id': int(r['fdc_id']), 'd': r['description'], 'cat': cats.get(cid, ''), 'src': kind, 'n': {}}
    if kind == 'fndds' and pick('survey_fndds_food.csv'):
        for r in rd('survey_fndds_food.csv'):
            f = foods.get(r['fdc_id'])
            if f:
                f['cat'] = wcat.get(r.get('wweia_category_code') or r.get('wweia_category_number'), f['cat'])
                f['code'] = r.get('food_code')
    for r in rd('food_nutrient.csv'):
        k = nut.get(r['nutrient_id'])
        f = foods.get(r['fdc_id'])
        if k and f is not None:
            try:
                a = float(r.get('amount'))
            except (TypeError, ValueError):
                continue
            f['n'][k] = round(a, 4)
    out = [f for f in foods.values() if f['n']]
    print(kind, 'tipi:', dict(dt), 'cibi letti:', len(foods), 'nutrienti mappati:', len(nut), flush=True)
    print(kind, len(out), 'alimenti', flush=True)
    return out


def main():
    os.makedirs('cache', exist_ok=True)
    allf = parse(get(SR, 'cache/sr.zip'), 'sr')
    try:
        html = urllib.request.urlopen(urllib.request.Request(PAGE, headers=UA), timeout=60).read().decode('utf-8', 'replace')
        links = sorted(set(re.findall(r'https?://[^"\']*survey_food_csv[^"\']*\.zip', html)))
        print('link FNDDS:', links, flush=True)
        if not links:
            links = ['https://fdc.nal.usda.gov/fdc-datasets/FoodData_Central_survey_food_csv_2024-10-31.zip']
        allf += parse(get(links[-1], 'cache/fndds.zip'), 'fndds')
    except Exception as e:
        print('FNDDS non disponibile:', repr(e), flush=True)
    os.makedirs('out', exist_ok=True)
    with gzip.open('out/usda.json.gz', 'wt', encoding='utf-8') as fh:
        json.dump(allf, fh, separators=(',', ':'))
    print('scritti', len(allf), 'alimenti', os.path.getsize('out/usda.json.gz') // 1024, 'KB')


if __name__ == '__main__':
    main()
