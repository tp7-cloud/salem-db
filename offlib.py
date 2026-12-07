#!/usr/bin/env python3
"""
Costruisce il database alimenti offline di Salem (eseguito da GitHub Actions).

1) Alimenti di base (www/js/data/foods_base.js) confrontati con USDA FoodData Central SR Legacy:
   - se le calorie concordano (±20%) si aggiungono vitamine/minerali ufficiali e il bollino di verifica;
   - per le voci con prefisso "!" si adottano anche i macronutrienti USDA (convertiti alla convenzione UE).
2) Open Food Facts: tutti i prodotti venduti in Italia con valori nutrizionali validi
   -> www/db/off/b/NN.json (ricerca per codice a barre) + www/db/off/search.json (ricerca per nome).

Lo script non fa mai fallire la build: se un download non riesce, l'app usa comunque la tabella di base
e la ricerca online.
"""
import argparse, csv, gzip, io, json, os, re, shutil, subprocess, sys, time, urllib.request, zipfile, datetime

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OFF_URL = 'https://static.openfoodfacts.org/data/en.openfoodfacts.org.products.csv.gz'
USDA_URL = 'https://fdc.nal.usda.gov/fdc-datasets/FoodData_Central_sr_legacy_food_csv_2018-04.zip'
UA = 'SalemApp/1.0 (app personale; build GitHub Actions)'
csv.field_size_limit(10**9)


def log(*a):
    print('[fooddb]', *a, flush=True)


def download(url, dest, tries=3):
    if os.path.exists(dest) and os.path.getsize(dest) > 1000:
        log('in cache:', os.path.basename(dest))
        return dest
    os.makedirs(os.path.dirname(dest), exist_ok=True)
    for i in range(tries):
        try:
            log('scarico', url)
            req = urllib.request.Request(url, headers={'User-Agent': UA})
            with urllib.request.urlopen(req, timeout=120) as r, open(dest + '.part', 'wb') as f:
                shutil.copyfileobj(r, f, 1 << 20)
            os.replace(dest + '.part', dest)
            log('ok', os.path.getsize(dest) // (1 << 20), 'MB')
            return dest
        except Exception as e:
            log('errore download', e)
            time.sleep(5 * (i + 1))
    return None


def fnum(v):
    if v is None:
        return None
    v = str(v).strip().replace(',', '.')
    if not v:
        return None
    try:
        x = float(v)
    except ValueError:
        return None
    if x != x or x < 0:
        return None
    return x


def r2(x, d=2):
    if x is None:
        return None
    y = round(x, d)
    return int(y) if y == int(y) else y


# ---------------- punteggio qualità (porting di foodScore in foods.js) ----------------
def pts(v, th):
    v = v or 0
    return sum(1 for t in th if v > t)


def food_score(n, grp, name='', nova=None, base=False):
    kcal = n.get('kcal')
    if kcal is None:
        return None
    if grp == 'bev':
        return 95 if kcal < 5 else 70
    if grp == 'bzu':
        return max(5, min(60, round(55 - (n.get('sug') or 0) * 4)))
    if grp == 'alc':
        return 8
    if grp == 'gra':
        return 78 if 'oliv' in name.lower() else max(8, min(70, round(80 - (n.get('sf') or 0) * 1.3)))
    kj = kcal * 4.184
    N = (pts(kj, [335, 670, 1005, 1340, 1675, 2010, 2345, 2680, 3015, 3350])
         + pts(n.get('sug'), [3.4, 6.8, 10, 14, 17, 20, 24, 27, 31, 34, 37, 41, 44, 48, 51])
         + pts(n.get('sf'), [1, 2, 3, 4, 5, 6, 7, 8, 9, 10])
         + pts(n.get('salt'), [.2, .4, .6, .8, 1, 1.2, 1.4, 1.6, 1.8, 2, 2.2, 2.4, 2.6, 2.8, 3, 3.2, 3.4, 3.6, 3.8, 4]))
    fvl = 5 if grp in ('ver', 'fru', 'leg') else 0
    pf = pts(n.get('fib'), [3, 4.1, 5.2, 6.3, 7.4])
    pp = pts(n.get('p'), [2.4, 4.8, 7.2, 9.6, 12, 14, 17])
    if N >= 11 and fvl < 5 and grp != 'lat':
        prot = 0
    else:
        prot = min(pp, 2) if grp in ('car', 'cpl') else pp
    ns = N - pf - fvl - prot
    q = 100 - (ns + 10) * 2
    if grp in ('ver', 'fru', 'leg', 'sec', 'pes', 'cei'):
        q += 8
    if grp == 'cpl':
        q -= 15
    if grp == 'fri':
        q -= 10
    if grp in ('dol', 'sna'):
        q -= 5
    if nova == 1 or (base and grp in ('ver', 'fru', 'leg', 'sec', 'pes', 'car', 'uov', 'cei')):
        q += 8
    if nova == 4:
        q -= 8
    return max(1, min(99, round(q)))


# ---------------- gruppi da categorie OFF (porting di offGroup) ----------------
def off_group(cats, name=''):
    c = ' '.join(cats)
    n = name.lower()
    h = lambda t: t in c
    if h('processed-meat') or h('sausage') or h('ham') or h('salami') or h('prepared-meats') or h('cured-meat') or re.search(r'\b(prosciutto|salame|mortadella|wurstel|würstel|speck|bresaola|pancetta|salsicc)', n):
        return 'cpl'
    if h('breaded') or h('french-fries') or h('fried') or re.search(r'\b(frit|impanat|bastoncini)', n):
        return 'fri'
    if h('en:meats') or h('poultr') or h('en:beef') or h('en:pork'):
        return 'car'
    if h('fishes') or h('seafood') or h('tunas') or h('salmons'):
        return 'pes'
    if h('crisps') or h('salty-snacks') or h('chips') or re.search(r'\b(patatine|tarall|salatin)', n):
        return 'sna'
    if h('rusks') or h('crackers') or h('rice-cakes') or h('breadsticks') or re.search(r'\b(fette biscottate|crackers?|gallette|grissin|friselle|pane)\b', n):
        return 'cei' if (h('whole') or 'integral' in n) else 'cer'
    if (h('sweet-snack') or h('biscuit') or h('chocolate') or h('confectioner') or h('cakes') or h('dessert') or h('ice-cream')
            or h('sweet-spread') or h('pastries') or h('viennoiseries') or h('candies') or h('jams') or h('honeys')
            or re.search(r'\b(biscott|merendin|cioccolat|torta|crostat|wafer|caramell|gelato)', n)):
        return 'dol'
    if h('alcoholic') or h('wines') or h('beers') or h('spirits'):
        return 'alc'
    if h('sodas') or h('fruit-juices') or h('nectars') or h('iced-teas') or h('sweetened-beverages'):
        return 'bzu'
    if h('en:waters') or h('coffees') or h('teas') or h('unsweetened-beverages'):
        return 'bev'
    if h('legumes') or h('pulses') or h('chickpeas') or h('lentils') or h('beans') or h('tofu'):
        return 'leg'
    if h('nuts') or h('seeds') or h('nut-butters'):
        return 'sec'
    if h('olive-oils') or h('vegetable-oils') or h('butters') or h('en:fats'):
        return 'gra'
    if h('cheeses') or h('yogurts') or h('milks') or h('dairies') or h('dairy'):
        return 'lat'
    if h('en:eggs'):
        return 'uov'
    if h('sauces') or h('condiments') or h('spices'):
        return 'con'
    if h('pizzas') or h('meals') or h('sandwiches') or h('prepared-salads') or h('soups'):
        return 'pia'
    if (h('vegetables') and not h('vegetable-oils')) or h('fresh-vegetables'):
        return 'ver'
    if h('fruits') and not h('fruit-juices') and not h('jams'):
        return 'fru'
    if h('cereals') or h('breads') or h('pastas') or h('rices') or h('breakfast') or h('crackers') or h('flours') or h('rusks'):
        return 'cei' if (h('whole') or 'integral' in n) else 'cer'
    if h('potatoes'):
        return 'tub'
    return 'ali'


PNNS = {'fruits': 'fru', 'dried fruits': 'fru', 'vegetables': 'ver', 'legumes': 'leg', 'cereals': 'cer', 'bread': 'cer', 'breakfast cereals': 'cer',
        'potatoes': 'tub', 'nuts': 'sec', 'milk and yogurt': 'lat', 'cheese': 'lat', 'plant-based milk substitutes': 'lat', 'dairy desserts': 'dol',
        'ice cream': 'dol', 'biscuits and cakes': 'dol', 'chocolate products': 'dol', 'sweets': 'dol', 'pastries': 'dol', 'appetizers': 'sna',
        'salty and fatty products': 'sna', 'processed meat': 'cpl', 'meat': 'car', 'offals': 'car', 'fish and seafood': 'pes', 'eggs': 'uov',
        'fats': 'gra', 'dressings and sauces': 'con', 'soups': 'pia', 'pizza pies and quiches': 'pia', 'one-dish meals': 'pia', 'sandwiches': 'pia',
        'sweetened beverages': 'bzu', 'fruit juices': 'bzu', 'fruit nectars': 'bzu', 'unsweetened beverages': 'bev', 'artificially sweetened beverages': 'bev',
        'waters and flavored waters': 'bev', 'teas and herbal teas and coffees': 'bev', 'alcoholic beverages': 'alc'}

OFF_AL = {'en:gluten': 'glu', 'en:crustaceans': 'cro', 'en:eggs': 'uov', 'en:fish': 'pes', 'en:peanuts': 'ara', 'en:soybeans': 'soi',
          'en:milk': 'lat', 'en:nuts': 'fgu', 'en:celery': 'sed', 'en:mustard': 'sen', 'en:sesame-seeds': 'ses',
          'en:sulphur-dioxide-and-sulphites': 'sol', 'en:lupin': 'lup', 'en:molluscs': 'mol'}
AL_NAMES = {'gluten': 'glu', 'milk': 'lat', 'eggs': 'uov', 'egg': 'uov', 'nuts': 'fgu', 'peanuts': 'ara', 'soybeans': 'soi', 'soy': 'soi', 'fish': 'pes',
            'crustaceans': 'cro', 'molluscs': 'mol', 'celery': 'sed', 'mustard': 'sen', 'sesame seeds': 'ses', 'sesame-seeds': 'ses',
            'sulphur dioxide and sulphites': 'sol', 'sulphur-dioxide-and-sulphites': 'sol', 'lupin': 'lup'}


def al_codes(*texts):
    out = set()
    for t in texts:
        for part in re.split(r'[,;]', t or ''):
            k = part.strip().lower()
            if k.startswith('en:'):
                k = k[3:]
            k = k.replace('-', ' ') if k not in AL_NAMES else k
            if k in AL_NAMES:
                out.add(AL_NAMES[k])
            elif ('en:' + part.strip().lower()[3:]) in OFF_AL:
                out.add(OFF_AL['en:' + part.strip().lower()[3:]])
    return sorted(out)


OFF_MIC = {'vitA': ('vitamin-a_100g', 1e6), 'vitD': ('vitamin-d_100g', 1e6), 'vitE': ('vitamin-e_100g', 1e3), 'vitK': ('vitamin-k_100g', 1e6),
           'vitC': ('vitamin-c_100g', 1e3), 'b1': ('vitamin-b1_100g', 1e3), 'b2': ('vitamin-b2_100g', 1e3), 'b3': ('vitamin-pp_100g', 1e3),
           'b6': ('vitamin-b6_100g', 1e3), 'b9': ('vitamin-b9_100g', 1e6), 'b12': ('vitamin-b12_100g', 1e6), 'ca': ('calcium_100g', 1e3),
           'fe': ('iron_100g', 1e3), 'mg': ('magnesium_100g', 1e3), 'k': ('potassium_100g', 1e3), 'zn': ('zinc_100g', 1e3),
           'ph': ('phosphorus_100g', 1e3), 'se': ('selenium_100g', 1e6)}
# allergeni ricavati dagli ingredienti (solo se Open Food Facts non ha i tag) – italiano e inglese
ING_EXCL = re.compile(r"latte (di|d') ?(cocco|mandorl|soia|riso|avena)|burro di (cacao|karit)|noce (moscata|di cocco)|cocco|coconut|cocoa butter|grano saraceno|buckwheat")
ING_AL = {
    'glu': r'frumento|grano|orzo|segale|farro|kamut|avena|glutine|semola|wheat|barley|\brye\b|\boats?\b|spelt|gluten',
    'cro': r'crostace|gamber|scamp|aragost|granchi|shrimp|\bcrab|lobster|prawn',
    'uov': r'\buov[oa]|albume|tuorl|\beggs?\b',
    'pes': r'\bpesce|tonno|salmone|merluzz|acciug|\balici|sardin|sgombr|\bfish|\btuna|salmon|anchov',
    'ara': r'arachid|peanut',
    'soi': r'\bsoia|\bsoy',
    'lat': r'\blatte|lattosio|siero di latte|\bburro|\bpanna|formagg|yogurt|caseina|\bmilk|lactose|whey|\bbutter|\bcheese',
    'fgu': r'nocciol|mandorl|\bnoci\b|\bnoce\b|pistacch|anacard|macadamia|pecan|hazelnut|almond|walnut|cashew|pistachio',
    'sed': r'\bsedano|celery',
    'sen': r'\bsenape|mustard',
    'ses': r'sesamo|sesame',
    'sol': r'solfit|anidride solforosa|bisolfito|sulphite|sulfite|\be ?22[0-8]\b',
    'lup': r'\blupin',
    'mol': r'mollusc|\bcozz|vongol|calamar|\bpolpo|seppi|squid|mussel|\bclams?\b|octopus',
}
ING_AL = {k: re.compile(v) for k, v in ING_AL.items()}


def allergens_from_ingredients(txt):
    t = ING_EXCL.sub(' ', (txt or '').lower())
    return sorted(k for k, rx in ING_AL.items() if rx.search(t))


# limiti plausibili per 100 g (unità dell'app) per scartare errori di inserimento
MIC_MAX = {'vitA': 30000, 'vitD': 250, 'vitE': 300, 'vitK': 2000, 'vitC': 3000, 'b1': 50, 'b2': 50, 'b3': 200, 'b6': 50, 'b9': 5000,
           'b12': 200, 'ca': 3000, 'fe': 200, 'mg': 1500, 'k': 8000, 'zn': 100, 'ph': 2500, 'se': 500}


# ---------------- alimenti di base + USDA ----------------
def load_base():
    js = os.path.join(ROOT, 'www/js/data/foods_base.js')
    out = subprocess.run(['node', '--input-type=module', '-e',
                          f"import('file://{js}').then(m=>process.stdout.write(JSON.stringify(m.BASE_FOODS)))"],
                         capture_output=True, text=True, check=True)
    return json.loads(out.stdout)


NBR = {'203': 'p', '204': 'f', '205': 'carb', '208': 'kcal', '291': 'fib', '269': 'sug', '606': 'sf', '307': 'na', '221': 'alc',
       '320': 'vitA', '328': 'vitD', '323': 'vitE', '430': 'vitK', '401': 'vitC', '404': 'b1', '405': 'b2', '406': 'b3', '415': 'b6',
       '435': 'b9', '417': 'b9tot', '418': 'b12', '301': 'ca', '303': 'fe', '304': 'mg', '306': 'k', '309': 'zn', '305': 'ph', '317': 'se',
       '629': 'epa', '621': 'dha', '851': 'ala', '619': 'ala18'}
STOP = {'and', 'or', 'with', 'the', 'of', 'in', 'all', 'types', 'includes'}


def load_usda(zpath):
    z = zipfile.ZipFile(zpath)
    names = z.namelist()
    pick = lambda suffix: next(n for n in names if n.endswith('/' + suffix) or n == suffix)
    rd = lambda n: csv.DictReader(io.TextIOWrapper(z.open(pick(n)), encoding='utf-8'))
    nut = {}
    for r in rd('nutrient.csv'):
        nb = str(r.get('nutrient_nbr') or '').split('.')[0]
        if nb in NBR:
            nut[r['id']] = NBR[nb]
    foods = {}
    for r in rd('food.csv'):
        foods[r['fdc_id']] = {'desc': r['description'], 'v': {}}
    for r in rd('food_nutrient.csv'):
        k = nut.get(r['nutrient_id'])
        f = foods.get(r['fdc_id'])
        if k and f is not None:
            a = fnum(r.get('amount'))
            if a is not None:
                f['v'][k] = a
    log('USDA SR Legacy:', len(foods), 'alimenti')
    return foods


def words(s):
    return [w for w in re.split(r'[^a-z0-9]+', s.lower()) if w]


def usda_match(desc, foods, index):
    d = desc.lower().strip()
    if d in index:
        return index[d]
    toks = [w for w in words(desc) if w not in STOP]
    best = None
    for fid, f in foods.items():
        ws = f.get('ws')
        if ws is None:
            ws = f['ws'] = set(words(f['desc']))
        if all(t in ws for t in toks):
            if best is None or len(f['desc']) < len(foods[best]['desc']):
                best = fid
    return best


def usda_values(v):
    fib = v.get('fib') or 0
    carb = v.get('carb')
    n = {
        'p': v.get('p'), 'f': v.get('f'), 'c': None if carb is None else max(0.0, carb - fib), 'fib': fib,
        'sug': v.get('sug'), 'sf': v.get('sf'), 'salt': None if v.get('na') is None else v['na'] * 2.5 / 1000,
    }
    if None not in (n['p'], n['f'], n['c']):
        n['kcal'] = 4 * n['p'] + 4 * n['c'] + 9 * n['f'] + 2 * fib + 7 * (v.get('alc') or 0)
    else:
        n['kcal'] = v.get('kcal')
    mic = {}
    for k in ('vitA', 'vitD', 'vitE', 'vitK', 'vitC', 'b1', 'b2', 'b3', 'b6', 'b12', 'ca', 'fe', 'mg', 'k', 'zn', 'ph', 'se'):
        if v.get(k) is not None:
            mic[k] = r2(v[k], 3)
    b9 = v.get('b9') if v.get('b9') is not None else v.get('b9tot')
    if b9 is not None:
        mic['b9'] = r2(b9, 1)
    om = (v.get('epa') or 0) + (v.get('dha') or 0)
    if om > 0:
        mic['om'] = r2(om * 1000, 0)
    ala = v.get('ala') if v.get('ala') is not None else v.get('ala18')
    if ala:
        mic['ala'] = r2(ala, 2)
    return n, mic


def build_generic(usda_zip, out_path, report):
    base = load_base()
    foods = load_usda(usda_zip) if usda_zip else {}
    index = {f['desc'].lower(): fid for fid, f in foods.items()}
    out, ok, ko, nomatch = [], 0, [], []
    for row in base:
        rid, e, name, grp, kcal, p, c, f, fib, sug, sf, salt, alg, por, usda = row[:15]
        ex = row[15] if len(row) > 15 else {}
        n = {'kcal': kcal, 'p': p, 'c': c, 'f': f, 'fib': fib, 'sug': sug, 'sf': sf, 'salt': salt}
        for k in ('om', 'ala', 'alc'):
            if ex.get(k):
                n[k] = ex[k]
        food = {'id': 'g:' + rid, 'e': e, 'name': name, 'grp': grp, 'src': 'base', 'n': n,
                'al': [a for a in alg.split(' ') if a], 'alKnown': True, 'por': por, 'usda': usda.lstrip('!')}
        for k in ('hg', 'd', 'nolat'):
            if ex.get(k) is not None:
                food[k] = ex[k]
        if usda and foods:
            fid = usda_match(usda.lstrip('!'), foods, index)
            if fid:
                un, mic = usda_values(foods[fid]['v'])
                uk = un.get('kcal')
                agree = uk is not None and (abs(uk - kcal) <= 15 or (kcal > 0 and 0.8 <= uk / kcal <= 1.25))
                if agree:
                    ok += 1
                    if usda.startswith('!'):
                        for k in ('kcal', 'p', 'c', 'f', 'fib', 'sug', 'sf', 'salt'):
                            if un.get(k) is not None:
                                n[k] = r2(un[k], 2)
                    for k, val in mic.items():
                        if k in ('om', 'ala') and n.get(k):
                            continue
                        n[k] = val
                    food['ver'] = {'usda': True, 'usdaDesc': foods[fid]['desc'], 'fdc': fid,
                                   'usdaN': {k: r2(un.get(k), 1) for k in ('kcal', 'p', 'c', 'f', 'fib')}}
                else:
                    ko.append(f'{name}: base {kcal} kcal vs USDA {round(uk or -1)} ("{foods[fid]["desc"]}")')
            else:
                nomatch.append(f'{name} <- "{usda}"')
        food['score'] = food_score(n, grp, name, None, True)
        out.append(food)
    os.makedirs(os.path.dirname(out_path), exist_ok=True)
    with open(out_path, 'w', encoding='utf-8') as fh:
        json.dump(out, fh, ensure_ascii=False, separators=(',', ':'))
    report['generic'] = {'n': len(out), 'usda_ok': ok, 'usda_disaccordo': ko, 'usda_non_trovati': nomatch}
    log(f'alimenti di base: {len(out)} · verificati USDA: {ok} · disaccordi: {len(ko)} · non trovati: {len(nomatch)}')
    for x in ko:
        log('  ≠', x)
    for x in nomatch:
        log('  ?', x)


# ---------------- Open Food Facts ----------------
def off_lines(path):
    """Restituisce le righe (header + prodotti con Italia) usando gzip/grep di sistema per velocità."""
    if shutil.which('gzip') and shutil.which('grep'):
        env = dict(os.environ, LC_ALL='C')
        hdr = subprocess.run(f"gzip -dc '{path}' | head -1", shell=True, capture_output=True, text=True, env=env).stdout
        yield hdr
        # -a: tratta tutto come testo (altrimenti grep si ferma al primo byte "binario")
        p = subprocess.Popen(f"gzip -dc '{path}' | grep -a -F 'en:italy'", shell=True, stdout=subprocess.PIPE, env=env)
        for raw in p.stdout:
            yield raw.decode('utf-8', 'replace')
        p.wait()
    else:
        with gzip.open(path, 'rt', encoding='utf-8', errors='replace') as fh:
            for i, line in enumerate(fh):
                if i == 0 or 'en:italy' in line:
                    yield line


def clean_name(s):
    s = re.sub(r'\s+', ' ', (s or '').strip())
    return s[:110]


def parse_row(r, g):
    """Riga CSV OFF -> (code, popolarità, record compatto) oppure None."""
    code = re.sub(r'\D', '', g(r, 'code'))
    if not (6 <= len(code) <= 14):
        return None
    name = clean_name(g(r, 'product_name_it') or g(r, 'product_name') or g(r, 'generic_name'))
    if not name:
        return None
    kcal = fnum(g(r, 'energy-kcal_100g'))
    if kcal is None:
        kj = fnum(g(r, 'energy_100g')) or fnum(g(r, 'energy-kj_100g'))
        kcal = kj / 4.184 if kj is not None else None
    if kcal is None or kcal > 950:
        return None
    n = {k: fnum(g(r, c)) for k, c in (('p', 'proteins_100g'), ('c', 'carbohydrates_100g'), ('f', 'fat_100g'), ('fib', 'fiber_100g'),
                                     ('sug', 'sugars_100g'), ('sf', 'saturated-fat_100g'), ('salt', 'salt_100g'))}
    if n['salt'] is None and fnum(g(r, 'sodium_100g')) is not None:
        n['salt'] = fnum(g(r, 'sodium_100g')) * 2.5
    if any(v is not None and v > 100 for v in n.values()):
        return None
    if sum(v or 0 for v in (n['p'], n['c'], n['f'])) > 105:
        return None
    if n['p'] is None and n['c'] is None and n['f'] is None and kcal > 5:
        return None
    n['kcal'] = kcal
    cats = [x for x in g(r, 'categories_tags').split(',') if x]
    grp = off_group(cats, name)
    if grp == 'ali':
        pn = (g(r, 'pnns_groups_2') or '').strip().lower()
        grp = PNNS.get(pn, 'ali')
        if grp == 'cer' and 'integral' in name.lower():
            grp = 'cei'
    if grp == 'bzu' and kcal < 5 and (n['sug'] or 0) < 1:
        grp = 'bev'
    al = al_codes(g(r, 'allergens_tags'), g(r, 'allergens'), g(r, 'allergens_en'))
    tr = al_codes(g(r, 'traces_tags'), g(r, 'traces'), g(r, 'traces_en'))
    ingr = g(r, 'ingredients_text_it') or g(r, 'ingredients_text')
    if not al and ingr:
        al = allergens_from_ingredients(ingr)
    al_known = bool(al) or bool(ingr or g(r, 'ingredients_tags'))
    nova = fnum(g(r, 'nova_group'))
    nova = int(nova) if nova in (1, 2, 3, 4) else None
    ns = (g(r, 'nutriscore_grade') or '').strip().lower()
    ns = ns if ns in ('a', 'b', 'c', 'd', 'e') else None
    serving = fnum(g(r, 'serving_quantity'))
    serving = round(serving) if serving and 1 <= serving <= 1000 else None
    qty = fnum(g(r, 'product_quantity'))
    qty = round(qty) if qty and 1 <= qty <= 20000 else None
    ana = g(r, 'ingredients_analysis_tags')
    d = 'v' if 'en:vegan' in ana and 'en:non-vegan' not in ana else ('l' if 'en:vegetarian' in ana and 'en:non-vegetarian' not in ana else None)
    mic = {}
    for k, (c, mul) in OFF_MIC.items():
        v = fnum(g(r, c))
        if v is not None and 0 <= v * mul <= MIC_MAX[k]:
            mic[k] = r2(v * mul, 3)
    om = (fnum(g(r, 'eicosapentaenoic-acid_100g')) or 0) + (fnum(g(r, 'docosahexaenoic-acid_100g')) or 0)
    if 0 < om < 10:
        mic['om'] = r2(om * 1000, 0)
    ala = fnum(g(r, 'alpha-linolenic-acid_100g'))
    if ala and ala < 60:
        mic['ala'] = r2(ala, 2)
    pop = fnum(g(r, 'unique_scans_n')) or 0
    pop += (fnum(g(r, 'completeness')) or 0) * 0.5
    score = food_score(n, grp, name, nova)
    brand = clean_name((g(r, 'brands') or '').split(',')[0])[:40]
    rec = [name, brand, r2(kcal, 1), r2(n['p'], 2), r2(n['c'], 2), r2(n['f'], 2), r2(n['fib'], 2), r2(n['sug'], 2), r2(n['sf'], 2),
           r2(n['salt'], 3), grp, ' '.join(al) if al_known else None, ' '.join(tr) if tr else None, nova, ns, score, serving, qty, d,
           mic or None]
    while rec and rec[-1] is None:
        rec.pop()
    return code, pop, rec


def build_off(csv_gz, out_dir, max_rows, search_n, report):
    it = off_lines(csv_gz)
    header = next(it).rstrip('\n').split('\t')
    col = {h: i for i, h in enumerate(header)}
    need = ['code', 'product_name', 'countries_tags']
    if any(k not in col for k in need):
        raise RuntimeError('Formato CSV inatteso: mancano ' + ','.join(k for k in need if k not in col))
    g = lambda r, k: r[col[k]] if k in col and col[k] < len(r) else ''
    interest = [h for h in header if re.search(r'ingredient|allergen|trace|categor|pnns|food_group', h)]
    log('colonne utili nel CSV:', ', '.join(interest))
    filled = {h: 0 for h in interest}
    rows = {}
    seen = bad = 0
    for line in it:
        r = line.rstrip('\n').split('\t')
        if len(r) < len(header) - 5:
            bad += 1
            continue
        if 'en:italy' not in g(r, 'countries_tags'):
            continue
        seen += 1
        for h in interest:
            if g(r, h).strip():
                filled[h] += 1
        res = parse_row(r, g)
        if res is None:
            continue
        code, pop, rec = res
        old = rows.get(code)
        if old is None or pop > old[0]:
            rows[code] = (pop, rec)
    log(f'righe Italia lette: {seen} · prodotti validi: {len(rows)} · righe malformate: {bad}')
    log('righe con dati:', ', '.join(f'{h}={v}' for h, v in filled.items()))
    grp_count = {}
    for _, rec in rows.values():
        grp_count[rec[10]] = grp_count.get(rec[10], 0) + 1
    log('gruppi:', sorted(grp_count.items(), key=lambda x: -x[1]))
    items = sorted(rows.items(), key=lambda kv: -kv[1][0])[:max_rows]
    bdir = os.path.join(out_dir, 'b')
    if os.path.isdir(out_dir):
        shutil.rmtree(out_dir)
    os.makedirs(bdir)
    shards = {}
    for code, (_, rec) in items:
        shards.setdefault(code[-2:].zfill(2), {})[code] = rec
    for k in (f'{i:02d}' for i in range(100)):
        with open(os.path.join(bdir, k + '.json'), 'w', encoding='utf-8') as fh:
            json.dump(shards.get(k, {}), fh, ensure_ascii=False, separators=(',', ':'))
    search = []
    for code, (_, rec) in items[:search_n]:
        search.append([code, rec[0], rec[1], rec[2], rec[3], rec[4], rec[5], rec[15] if len(rec) > 15 else None, rec[10], rec[11] if len(rec) > 11 else None, rec[16] if len(rec) > 16 else None])
    with open(os.path.join(out_dir, 'search.json'), 'w', encoding='utf-8') as fh:
        json.dump(search, fh, ensure_ascii=False, separators=(',', ':'))
    meta = {'n': len(items), 'search': len(search), 'date': datetime.date.today().isoformat(), 'source': 'Open Food Facts', 'license': 'ODbL'}
    with open(os.path.join(out_dir, 'meta.json'), 'w') as fh:
        json.dump(meta, fh)
    report['off'] = meta
    known = sum(1 for _, (_, rec) in items if len(rec) > 11 and rec[11] is not None)
    log(f"Open Food Facts offline: {meta['n']} prodotti, {meta['search']} nell'indice di ricerca, allergeni noti per {known}")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--out', default=os.path.join(ROOT, 'www/db'))
    ap.add_argument('--cache', default=os.path.join(ROOT, '.cache-fooddb'))
    ap.add_argument('--usda-zip')
    ap.add_argument('--off-csv')
    ap.add_argument('--max-rows', type=int, default=int(os.environ.get('SALEM_OFF_MAX', '450000')))
    ap.add_argument('--search-n', type=int, default=int(os.environ.get('SALEM_OFF_SEARCH', '70000')))
    ap.add_argument('--skip-off', action='store_true')
    ap.add_argument('--refresh', action='store_true')
    a = ap.parse_args()
    os.makedirs(a.out, exist_ok=True)
    report = {'built': datetime.datetime.now(datetime.timezone.utc).isoformat()}

    usda = a.usda_zip or download(USDA_URL, os.path.join(a.cache, 'usda_sr_legacy.zip'))
    try:
        build_generic(usda, os.path.join(a.out, 'generic.json'), report)
    except Exception as e:
        log('ERRORE alimenti di base/USDA:', repr(e))
        try:
            build_generic(None, os.path.join(a.out, 'generic.json'), report)
        except Exception as e2:
            log('ERRORE anche senza USDA:', repr(e2))

    if not a.skip_off:
        cached = os.path.join(a.cache, 'off-out')
        fresh = os.path.exists(os.path.join(cached, 'meta.json')) and time.time() - os.path.getmtime(os.path.join(cached, 'meta.json')) < 35 * 86400
        try:
            if fresh and not a.refresh and not a.off_csv:
                log('uso il database Open Food Facts già elaborato (cache)')
            else:
                src = a.off_csv or download(OFF_URL, os.path.join(a.cache, 'off.csv.gz'))
                if not src:
                    raise RuntimeError('download Open Food Facts non riuscito')
                build_off(src, cached, a.max_rows, a.search_n, report)
                if not a.off_csv:
                    try:
                        os.remove(os.path.join(a.cache, 'off.csv.gz'))
                    except OSError:
                        pass
            dst = os.path.join(a.out, 'off')
            if os.path.isdir(dst):
                shutil.rmtree(dst)
            shutil.copytree(cached, dst)
            report.setdefault('off', json.load(open(os.path.join(dst, 'meta.json'))))
        except Exception as e:
            log('ERRORE Open Food Facts (l\'app userà la ricerca online):', repr(e))
    with open(os.path.join(a.out, 'report.json'), 'w', encoding='utf-8') as fh:
        json.dump(report, fh, ensure_ascii=False, indent=1)
    log('fatto')


if __name__ == '__main__':
    main()
