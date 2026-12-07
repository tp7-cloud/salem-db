# salem-db

Pacchetto prodotti completo per l'app **Salem** (diario alimentare personale).

Ogni mese una GitHub Action scarica l'export di [Open Food Facts](https://world.openfoodfacts.org),
tiene tutti i prodotti con nome e valori nutrizionali credibili e pubblica una release con:

- `manifest.json` – indice del pacchetto
- `c00.bin` … `c49.bin` – 1000 blocchi gzip per codice a barre
- `search.json.gz` – indice di ricerca per nome dei prodotti più diffusi

L'app scarica `releases/latest/download/manifest.json` e poi i blocchi, tutto in locale sul telefono.
Nessun dato dell'utente viene mai inviato qui.

Dati: © Open Food Facts contributors, licenza [ODbL 1.0](https://opendatacommons.org/licenses/odbl/1-0/).
