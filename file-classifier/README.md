# file-classifier

Software per **classificare automaticamente i file di un disco per argomento**,
**riorganizzarli in cartelle per tema** e costruire un **database SQLite
interrogabile** con nome file, posizione e contenuto estratto.

Funziona interamente in locale: nessun file o contenuto viene inviato a
servizi esterni.

## Come funziona

1. **`index`** — scansiona una cartella (o, con `--all-drives`, tutti i
   dischi/unità individuati sul sistema) ricorsivamente, estrae il testo dai
   file (txt, md, csv, json, sorgenti di codice, PDF, DOCX, PPTX, ODT/ODS/ODP di
   LibreOffice, ecc.) e salva
   nel database: nome file, percorso, dimensione, data di modifica, hash del
   contenuto e testo estratto. **Rilanciandolo sullo stesso disco/cartella**,
   i file già indicizzati e non cambiati (stessa data di modifica e
   dimensione) vengono saltati invece di essere riletti e ri-analizzati da
   capo: si cercano solo le differenze (file nuovi o modificati). Unica
   eccezione: un'immagine non ancora analizzata nel contenuto (indicizzata
   prima senza `--immagini`, o quando la libreria non era disponibile)
   viene comunque ritentata se ora si chiede l'analisi delle immagini,
   anche se il file non è cambiato.
2. **`classify`** — analizza i contenuti indicizzati con **TF-IDF +
   clustering (KMeans)** e assegna a ogni file un **tema** e un insieme di
   **parole chiave** (ricavate dai termini più rilevanti del gruppo), senza
   bisogno di categorie predefinite. Le parole chiave derivano sia dal nome
   del file che dal contenuto (il nome pesa di più, utile quando il
   contenuto è vuoto o breve) e vengono salvate anche in una tabella
   dedicata (`file_keywords`), così da poterle interrogare singolarmente.

   **Limiti dell'estrazione del contenuto**: solo i tipi di file elencati
   sopra (testo semplice, PDF, DOCX, PPTX, ODT/ODS/ODP) vengono letti per default. Le
   **immagini** (JPG, PNG, ecc.) sono classificate solo in base al nome del
   file, a meno di attivare l'analisi opzionale del contenuto (OCR +
   riconoscimento del soggetto — vedi la sezione dedicata più sotto). I
   **file compilati** (`.exe`, `.dll`, `.pyc`, ecc.) non vengono letti in
   nessun caso, non essendo testo: restano sempre indicizzati solo per nome.
3. **`organize`** — genera un piano per copiare (o spostare) i file in
   cartelle `<destinazione>/<nome disco>/<tema>/nomefile` (il nome del
   disco è l'etichetta/volume di provenienza, se nota — vedi "Riconoscimento
   per identità del disco" più sotto — così file con lo stesso nome
   provenienti da dischi diversi non si sovrappongono mai). Di default è una
   simulazione (**dry-run**): stampa le operazioni senza toccare i file
   finché non si passa `--execute`.
4. **`query`** — ricerca full-text (SQLite FTS5) su nome file, tema e
   contenuto, con estratto testuale del punto in cui compare il termine.
5. **`keywords` / `find` / `open` / `cerca`** — interrogano la tabella delle
   parole chiave e permettono di aprire direttamente la cartella o il file
   trovato (eventualmente con un programma specifico). Vedi la sezione
   dedicata più sotto.
6. **`sync`** — verifica le cartelle/dischi già registrati: indicizza i file
   nuovi, classifica quelli non ancora classificati, e aggiorna lo stato dei
   file non più al loro posto (cestinati o cancellati fisicamente). Con
   `--loop` resta in esecuzione e ripete il controllo a intervalli (un'ora
   di default). Vedi la sezione dedicata più sotto.
7. **`agente`** — con più dischi, elenca quelli collegati distinguendo i
   **nuovi** dai **già conosciuti** (riconosciuti dall'identità del disco,
   non dalla lettera C:/D:/..., che può cambiare) e sottopone quello scelto
   ad acquisizione o revisione. Vedi la sezione dedicata più sotto.

Il database (`file_classifier.db` di default) è un normale file SQLite:
può essere interrogato anche direttamente con `sqlite3` o qualunque client
compatibile.

## Installazione

```bash
cd file-classifier
python3 -m venv .venv && source .venv/bin/activate
pip install -e .
```

Dipendenze: `scikit-learn`, `numpy` (classificazione), `pypdf` (PDF),
`python-docx` (DOCX), `python-pptx` (PPTX), `psutil` (individuazione dei
dischi). I tipi di testo semplice (txt, md, csv, codice, ecc.) e i
documenti OpenDocument di LibreOffice (ODT/ODS/ODP) non richiedono
librerie aggiuntive (lette con zipfile/xml della libreria standard).

Per analizzare anche il **contenuto delle immagini** (opzionale, pesante —
vedi la sezione dedicata più sotto):

```bash
pip install -e ".[immagini]"
```

## Uso

```bash
# 1. indicizza una cartella (o un intero disco/partizione)
file-classifier --db archivio.db index /percorso/del/disco

# 2. classifica i file per argomento (numero di temi automatico, oppure --num-themes N)
file-classifier --db archivio.db classify

# 3. elenca i temi individuati
file-classifier --db archivio.db themes

# 4. anteprima (dry-run) della riorganizzazione
file-classifier --db archivio.db organize /percorso/archivio_organizzato

# 5. esegue davvero la riorganizzazione (copia, non tocca gli originali)
file-classifier --db archivio.db organize /percorso/archivio_organizzato --execute

# in alternativa, per spostare invece di copiare:
file-classifier --db archivio.db organize /percorso/archivio_organizzato --execute --mode move

# 6. interroga il database
file-classifier --db archivio.db query "fattura IVA"
```

Interrogazione diretta via SQL (facoltativa):

```bash
sqlite3 archivio.db "SELECT filename, current_path, theme FROM files WHERE theme = 'fattura-gennaio-febbraio';"
```

## Scansionare tutti i dischi

```bash
# elenca i dischi/unità individuati sul sistema (es. C:\, D:\ su Windows; /, /mnt/dati su Linux/macOS)
file-classifier drives

# indicizza tutti i dischi individuati, invece di una singola cartella
file-classifier --db archivio.db index --all-drives
```

I filesystem virtuali o di sistema (proc, tmpfs, cgroup, ecc.) vengono
esclusi automaticamente: restano solo i dischi/unità su cui l'utente può
avere documenti.

Anche **dentro** ai dischi, le cartelle di sistema vengono saltate in
automatico (niente da configurare): su Windows `Windows`, `Program Files`,
`Program Files (x86)`, `ProgramData`, `$Recycle.Bin`,
`System Volume Information`, `Recovery`, oltre a qualunque file o cartella
che Windows stesso marca come nascosto/di sistema (es. `desktop.ini`,
`Thumbs.db`, `hiberfil.sys`); e ovunque le cartelle nascoste (che iniziano
con un punto) e quelle di sviluppo/dipendenze (`__pycache__`,
`node_modules`, `.venv`). Questo evita sia di riempire l'archivio di file
irrilevanti, sia di bloccarsi su cartelle come `System Volume Information`,
che normalmente non sono leggibili senza permessi di amministratore.

## Analizzare anche il contenuto delle immagini (opzionale)

Per default le immagini vengono classificate solo dal nome del file (vedi
sopra). Con l'estra `immagini` installato (`pip install -e ".[immagini]"`)
e il flag `--immagini` su `index`, `sync` o `agente`, il contenuto delle
immagini viene analizzato in due modi, combinati insieme come "contenuto"
del file (quindi usati anche per temi e parole chiave, come per gli altri
file):

- **OCR**: il testo eventualmente scritto nell'immagine (scansioni, foto
  di documenti, screenshot) viene letto e trattato come testo normale.
- **Riconoscimento del soggetto**: un modello generico (addestrato su
  ImageNet) indovina 2-3 etichette per quello che si vede nella foto (es.
  "cane", "spiaggia", "fattura"), anche senza testo scritto, tradotte in
  italiano (il modello le produce in inglese: sono etichette generiche,
  non una descrizione accurata — utili per raggruppare, non per un
  catalogo fotografico dettagliato. Se una singola etichetta non ha una
  traduzione nota resta in inglese, invece di sparire).
- **Metadati EXIF**: se la foto li contiene, vengono estratti anno dello
  scatto, marca/modello della fotocamera e presenza di GPS, oltre ad
  alcune etichette utili a colpo d'occhio (`senza-exif`, `senza-gps`,
  `probabile-screenshot`, `probabile-social` se il software è
  WhatsApp/Instagram/Facebook). Cercabili come il resto del contenuto
  (es. `file-classifier query "anno-2019"` o `"probabile-screenshot"`).

## Descrizione dettagliata delle immagini con un'IA locale (opzionale)

Oltre a OCR/soggetto/EXIF (sempre gratuiti e automatici con `--immagini`),
c'è un quarto livello, ancora più dettagliato ma molto più lento: il flag
`--descrivi-immagini` su `index`, `sync` o `agente` fa descrivere ogni
immagine a un'IA "con visione" che gira **in locale sul computer**
(nessuna foto esce da qui), tramite **LM Studio** o **Ollama** già
installati e avviati con un modello che legge le immagini (es. un modello
della famiglia "vision" o "llava").

```bash
file-classifier --db archivio.db index /percorso/foto --descrivi-immagini
```

Per ogni immagine, l'IA restituisce una descrizione in italiano, una
categoria (es. `FAMIGLIA`, `MARE`, `DOCUMENTI`, `SCREENSHOT`...) e alcune
parole chiave, che vengono aggiunte al contenuto indicizzato (quindi
cercabili, e usate anche per i temi). `--descrivi-immagini` analizza
comunque le immagini anche senza specificare `--immagini`.

**Avvertenze importanti**:
- **Molto più lento di OCR/soggetto**: può richiedere anche qualche
  minuto per immagine, a seconda del modello e del computer; pensato per
  collezioni piccole o per un secondo passaggio mirato, non per
  indicizzare in un colpo solo migliaia di foto.
- **Richiede LM Studio o Ollama già avviati**: se nessuno dei due
  risponde (controllato su `http://localhost:1234` per LM Studio e
  `http://localhost:11434` per Ollama), viene mostrato un avviso e
  l'indicizzazione prosegue normalmente, senza la descrizione IA (OCR,
  soggetto ed EXIF restano comunque salvati).
- **Il modello deve leggere le immagini**: non tutti i modelli lo fanno
  (un modello solo testo restituirebbe una risposta senza senso). Per
  controllare prima quali modelli hai e se leggono le immagini:

  ```bash
  file-classifier verifica-ia
  ```

  Nella GUI, lo stesso controllo è disponibile dal pulsante "Verifica IA
  locale" nella scheda **Dischi**.
- **Scegliere un modello specifico**: se ne hai più di uno (es. diversi
  per qualità/velocità), `--modello-ia` forza quello indicato invece di
  usare automaticamente il primo disponibile:

  ```bash
  file-classifier --db archivio.db index /percorso/foto --descrivi-immagini --modello-ia llava:7b-v1.6-mistral-q4_K_M
  ```

  Il nome va scritto esattamente come mostrato da `verifica-ia` (o da
  `ollama list`/LM Studio). Nella GUI è il campo "Modello IA" accanto alla
  casella "Descrizione dettagliata con IA locale" (vuoto = automatico).

```bash
file-classifier --db archivio.db index /percorso/foto --immagini
file-classifier --db archivio.db sync --immagini
file-classifier --db archivio.db agente --immagini
```

C'è anche un terzo modo, `--solo-immagini`: analizza **solo** i file
immagine (con OCR e riconoscimento del soggetto), saltando completamente
tutti gli altri tipi di file — utile per passare in rassegna le foto di un
disco senza toccare/rileggere il resto:

```bash
file-classifier --db archivio.db index /percorso/foto --solo-immagini
```

### Classificazione dei documenti con IA locale (opzionale)

Come per le immagini, anche il contenuto testuale dei documenti (PDF,
Word, file di testo) può essere classificato da un'IA locale, con
`--descrivi-documenti`:

```bash
file-classifier --db archivio.db index /percorso/documenti --descrivi-documenti
```

A differenza delle immagini, qui **non serve un modello "con visione"**:
basta un modello solo testo già avviato su LM Studio/Ollama (es. `qwen3:4b`,
`llama3.1`, `mistral`). Per ogni documento (estensioni `.pdf`, `.docx`,
`.pptx`, `.odt`, `.ods`, `.odp`, `.txt`, `.md`, `.rst`, `.csv`), l'IA
restituisce una categoria (es.
`BANCARI`, `CONTRATTI`, `RICEVUTE_FATTURE`, `LAVORO`, `UNIVERSITA_STUDIO`,
`CORRISPONDENZA_PERSONALE`, `MODULI_BUROCRAZIA`, `SALUTE`), una breve
descrizione e alcune parole chiave, aggiunte al contenuto indicizzato
(quindi cercabili, e usate anche per i temi).

Le stesse avvertenze di `--descrivi-immagini` valgono anche qui (più lento
del semplice testo estratto, richiede LM Studio/Ollama già avviati, avvisa
e prosegue senza se non raggiungibili) — con `--modello-ia-documenti` per
forzare un modello specifico, esattamente come `--modello-ia`:

```bash
file-classifier --db archivio.db index /percorso/documenti --descrivi-documenti --modello-ia-documenti qwen3:4b
file-classifier --db archivio.db sync --descrivi-documenti
file-classifier --db archivio.db agente --descrivi-documenti
```

Nella GUI è la casella "+ Classifica documenti (PDF/DOCX/testo) con IA
locale" (con il relativo campo "Modello IA documenti"), presente nelle
schede Dischi, Indicizza e Sincronizza.

Con `agente`, se non si specifica né `--immagini` né `--solo-immagini`
sulla riga di comando, dopo aver scelto il disco (o 'tutti') viene chiesto
interattivamente come procedere:

```
Come trattare le immagini? [n] normale, solo per nome (default) - [c] normale + immagini (OCR e soggetto, più lento) - [s] solo immagini (analizza solo i file immagine, salta il resto):
```

**Avvertenze importanti**:
- **Molto più lento**: OCR e riconoscimento visivo girano su ogni singola
  immagine (anche qualche secondo ciascuna, su CPU); indicizzare una
  cartella con migliaia di foto con `--immagini` può richiedere ore. Senza
  questo flag, le immagini vengono comunque indicizzate (solo per nome),
  velocemente come tutto il resto.
- **Download al primo utilizzo**: i modelli (qualche centinaio di MB in
  totale) vengono scaricati automaticamente alla prima immagine analizzata
  e restano poi in cache; serve una connessione internet la prima volta.
- Se l'estra non è installato affatto (manca anche Pillow), `--immagini`
  non blocca l'indicizzazione: le immagini restano semplicemente
  classificate per nome, con un avviso (non un errore bloccante) salvato
  per ciascuna.
- Se Pillow è installato ma mancano solo le librerie di OCR/riconoscimento
  soggetto (`easyocr`/`torchvision`), EXIF e la descrizione con IA locale
  vengono comunque salvati (non dipendono da quelle librerie): viene
  mostrato un avviso una sola volta a inizio scansione, non uno per ogni
  immagine.

## Scegliere quale disco sottoporre: `agente`

Quando ci sono più dischi (es. più hard disk esterni), `agente` elenca
quelli **attualmente collegati** e per ciascuno dice se è **nuovo** o
**già conosciuto** — e poi sottopone quello scelto all'azione giusta:

```bash
# elenca i dischi collegati (conosciuti/nuovi) e chiede quale sottoporre
# (alla domanda si può rispondere con un numero, oppure 'tutti' per sottoporli tutti)
file-classifier --db archivio.db agente

# sottopone direttamente un disco specifico, senza scelta interattiva
file-classifier --db archivio.db agente --drive E:

# sottopone tutti i dischi collegati, ciascuno secondo il proprio stato
file-classifier --db archivio.db agente --all
```

- Se il disco è **nuovo** (mai visto prima), lo sottopone ad
  **acquisizione**: lo indicizza da zero e classifica i file.
- Se è **già conosciuto** (già indicizzato in precedenza), lo sottopone a
  **revisione**: lo stesso controllo di `sync` — nuovi file, cestino,
  cancellazioni — ma limitato a quel disco.

### Riconoscimento per identità del disco, non per lettera

Un disco esterno può ricevere una **lettera diversa** (`D:`, `E:`, ...) a
seconda di quando e dove viene collegato: la stessa lettera non garantisce
che sia lo stesso disco, e lo stesso disco può comparire con lettere
diverse. Per questo `agente` (e `sync`) non si basano sulla lettera per
riconoscere un disco già noto, ma sull'**identità specifica del disco**:
il numero di serie del volume su Windows (lo stesso usato da Windows per
riconoscere un'unità, indipendente da dove viene montata), l'UUID del
filesystem su Linux. La lettera resta solo l'etichetta con cui il disco
viene presentato all'utente.

Se un disco già conosciuto viene ritrovato con una lettera diversa da
quella registrata l'ultima volta, il programma lo riconosce dalla sua
identità e **aggiorna da sé** tutti i percorsi registrati (compresi quelli
dei singoli file già indicizzati) sulla nuova lettera — senza bisogno di
reindicizzare da capo, e senza scambiarlo per cancellato. Lo stesso
controllo avviene automaticamente anche prima di `find`, `query`, `open` e
`cerca`, così la ricerca e l'apertura dei file usano sempre la lettera
attuale del disco.

Un disco registrato ma **non collegato** in questo momento (es. un HD
esterno scollegato) viene semplicemente saltato da `sync`/`agente`: i suoi
file restano nel database così come sono, senza essere considerati
cancellati solo perché il disco non è al momento raggiungibile.

Per aiutare a riconoscere un disco a colpo d'occhio (invece di affidarsi
all'id volume, poco leggibile), `agente` mostra accanto a ogni disco anche
il suo **nome/etichetta**, se gliene è stato assegnato uno (es. "DATI
ESTERNI"): nella GUI compare in una colonna dedicata nella scheda Dischi.
Lo stesso nome viene riusato da `organize` come prima sottocartella della
destinazione, in modo che file provenienti da dischi diversi non si
sovrappongano mai, anche se hanno lo stesso nome e lo stesso tema.

Su piattaforme dove l'identità del disco non è determinabile, il
comportamento ricade su quello precedente a questa funzionalità (confronto
per percorso esatto).

## Cercare per parola chiave e aprire il file trovato

Dopo `classify`, ogni parola chiave individuata è salvata in una tabella
dedicata e interrogabile. **Anche il tipo di file (l'estensione) conta come
parola chiave** — cercare `pdf` trova tutti i PDF, indipendentemente dal
tema o dal contenuto, e compare anche nell'elenco di `keywords`:

```bash
# tabella delle parole chiave individuate, con il numero di file per ciascuna
# (compaiono anche i tipi di file, es. "pdf: 12 file", "txt: 40 file")
file-classifier --db archivio.db keywords

# cerca i file associati a una parola chiave (anche parziale)
file-classifier --db archivio.db find fattura

# il tipo di file funziona come qualunque altra parola chiave
file-classifier --db archivio.db find pdf
```

Per ogni file trovato, `find` (e anche `query`) mostrano: le parole chiave
associate, il tipo di file (estensione), dove si trova (percorso) e quando
è stato scritto (data di ultima modifica):

```
[3] fattura_gennaio.txt
    tipo: .txt
    percorso: D:\Documenti\fattura_gennaio.txt
    scritto il: 2026-01-15T10:30:00
    parole chiave: fattura, iva, pagamento
```

```bash
# apre il file con id 3 (mostrato da 'find' o da 'query') con l'applicazione predefinita
file-classifier --db archivio.db open 3

# apre il file con un programma specifico
file-classifier --db archivio.db open 3 --with "notepad.exe"

# apre la cartella che contiene il file, invece del file stesso
file-classifier --db archivio.db open 3 --reveal
```

Per un uso più immediato, il comando `cerca` fa da **agente interattivo**:
mostra subito le parole chiave disponibili (non serve ricordarle o
indovinarle), chiede fino a **4 parole chiave combinabili con AND/OR/NOT**,
mostra i file trovati e permette di scegliere se aprire il file, la sua
cartella, o aprirlo con un programma specifico — tutto in un unico ciclo,
senza dover ricopiare ogni volta l'id del file.

```bash
file-classifier --db archivio.db cerca
```

```
Parole chiave disponibili:
  fattura: 12 file
  iva: 8 file
  bozza: 3 file
  ricetta: 5 file

Parola chiave 1 (vuoto per uscire): fattura
Operatore per la parola chiave 2 - [a]nd, [o]r, [n]ot, vuoto per cercare subito: n
Parola chiave 2: bozza
Operatore per la parola chiave 3 - [a]nd, [o]r, [n]ot, vuoto per cercare subito:
```

In questo esempio la ricerca è "fattura, ma non bozza" (`fattura AND NOT
bozza`, cioè "fattura" meno i file che hanno anche la parola chiave
"bozza"). Gli operatori si applicano nell'ordine in cui vengono inseriti,
da sinistra a destra:
- **and** → restringe ai file che hanno anche l'altra parola chiave;
- **or** → aggiunge ai risultati anche i file con l'altra parola chiave;
- **not** → togli dai risultati i file con l'altra parola chiave.

Si può lasciare vuoto l'operatore in qualsiasi momento (anche dopo la
prima parola chiave) per cercare subito con quello che si è inserito finora.

Visto che il tipo di file è anch'esso una parola chiave, si può combinare
nella stessa ricerca: ad esempio `fattura AND pdf` trova solo le fatture
che sono anche file PDF.

Questi comandi vanno eseguiti sul computer dove si trovano i file (aprono
realmente il file manager o un programma): usano `explorer` su Windows,
`open` su macOS e `xdg-open` su Linux.

## Sincronizzazione periodica (nuovi file, cestino, cancellazioni)

Il comando `sync` controlla le cartelle/dischi già registrati con `index`
(anche con `--all-drives`) e si occupa di tre cose in un solo passaggio:

1. **File nuovi (o modificati)**: li indicizza (come farebbe `index`) e, se
   ce ne sono, classifica quelli ancora senza tema. I file già indicizzati e
   invariati vengono saltati (vedi sopra): ogni `sync` successivo cerca solo
   le differenze da quando è stato lanciato l'ultima volta, non riparte da
   zero sull'intero disco.
2. **File spostati nel cestino**: se un file indicizzato non si trova più al
   suo percorso, `sync` controlla il cestino del sistema (`$Recycle.Bin` su
   Windows, `~/.Trash` su macOS, `~/.local/share/Trash` e `.Trash-<uid>`
   sui dischi esterni su Linux) confrontando il **contenuto** (hash), non il
   nome — il cestino spesso rinomina i file. Se lo trova, il file **resta
   classificato**: si aggiorna solo la posizione (e lo stato diventa
   "cestinato").
3. **File cancellati fisicamente**: se un file manca sia dal percorso
   originale sia da ogni cestino conosciuto, viene **rimosso dalla
   tabella** (e dall'indice di ricerca).

```bash
# un singolo controllo (es. da pianificare con lo scheduler del sistema)
file-classifier --db archivio.db sync

# resta in esecuzione e ripete il controllo ogni ora (valore di default)
file-classifier --db archivio.db sync --loop

# controllo ogni N ore
file-classifier --db archivio.db sync --loop --interval 2
```

**`sync` è un comando come un altro**: si può lanciare in qualsiasi momento,
quante volte si vuole, indipendentemente dall'orario — l'esecuzione ogni ora
è solo un modo *automatico* di richiamarlo, non l'unico. Per farlo girare
automaticamente ogni ora senza tenere un terminale aperto, l'opzione più
robusta (sopravvive ai riavvii) è usare lo scheduler del sistema invece di
`--loop`:

```powershell
# Windows: Pianificazione attività, ogni ora
schtasks /create /tn "FileClassifierSync" /tr "C:\percorso\.venv312\Scripts\file-classifier.exe --db C:\Archivio\indice.db sync" /sc hourly
```

```bash
# Linux/macOS: crontab -e
0 * * * * /percorso/.venv/bin/file-classifier --db /percorso/archivio.db sync
```

### Sapere che è in esecuzione (e non spegnere il PC per sbaglio)

Mentre `sync` lavora, mostra a video una riga di avanzamento che si aggiorna
in tempo reale (es. `in corso... file elaborati: 42`), così è sempre chiaro
che l'operazione è ancora attiva e non va interrotta spegnendo il computer.

Per una protezione più robusta, su **Windows** sono disponibili due opzioni:

```bash
# blocca lo spegnimento di Windows finché 'sync' non ha finito
file-classifier --db archivio.db sync --block-shutdown

# come sopra, e in più spegne il computer al termine (non si usa con --loop)
file-classifier --db archivio.db sync --shutdown-when-done

# con un ritardo diverso dai 30 secondi di default prima dello spegnimento
file-classifier --db archivio.db sync --shutdown-when-done --shutdown-delay 60
```

Con `--block-shutdown` (incluso automaticamente in `--shutdown-when-done`),
se durante l'esecuzione si prova a spegnere o riavviare Windows dal menu
Start, Windows mostra la schermata "queste app stanno impedendo
l'arresto" con il motivo indicato da file-classifier, invece di spegnersi
subito; lo spegnimento riparte da solo non appena `sync` termina. Con
`--shutdown-when-done`, il programma lo dichiara a video fin dall'inizio
("il computer verrà spento automaticamente al termine") e, finita la
sincronizzazione, spegne davvero il computer.

**Importante**: è una misura di cortesia, non una garanzia assoluta — dalla
stessa schermata di Windows l'utente può sempre scegliere "Arresta
comunque" per forzare lo spegnimento, bypassando il blocco (succede con
qualsiasi programma che usa questa funzione di Windows, non solo con
file-classifier). Su Linux/macOS il blocco non è disponibile (manca
un'API equivalente): `--block-shutdown` mostra solo un avviso, mentre
`--shutdown-when-done` continua comunque a spegnere il computer al
termine (su Linux; su macOS lo spegnimento automatico non è supportato).

## Lanciare i comandi con un'icona (desktop/barra delle applicazioni)

Nella cartella `scripts/windows/` ci sono cinque script pronti per lanciare
i comandi più usati con un doppio clic, senza aprire un terminale:

| Script | Comando | A cosa serve |
|---|---|---|
| `cerca.bat` | `cerca` | agente interattivo: cerca per parola chiave e apre il file/cartella trovato |
| `agente.bat` | `agente` | analizza i dischi collegati (nuovi/già conosciuti) e li sottopone ad acquisizione o revisione |
| `query.bat` | `query` | chiede dei termini e cerca nel contenuto dei file (full-text) |
| `sync.bat` | `sync` | controlla nuovi file, cestino e cancellazioni sulle cartelle già registrate |
| `interfaccia.bat` | interfaccia grafica | finestra unica con tutte le funzioni sopra, a pulsanti (vedi sotto) |

(equivalenti per Linux/macOS in `scripts/unix/`: `cerca.sh`, `sync.sh`.)

### Interfaccia grafica (tutte le funzioni in un'unica finestra)

Per chi preferisce non usare il terminale, `interfaccia.bat` apre una
finestra con una scheda per ogni funzione: **Dischi** (lo stesso elenco e le
stesse scelte di `agente`), **Indicizza**, **Classifica**, **Sincronizza**
(con le opzioni di spegnimento), **Organizza** (con anteprima/esecuzione),
**Cerca** (fino a 4 parole chiave con AND/OR/NOT, elenco delle parole chiave
disponibili con doppio clic per usarle, apri file/cartella/apri con...),
**Contenuto (full-text)** e **Temi**. Le operazioni lunghe girano sullo
sfondo senza bloccare la finestra, e un pannello in basso mostra quello che
succede in tempo reale.

Non introduce nulla di nuovo "sotto il cofano": richiama esattamente le
stesse funzioni usate dai comandi da riga di comando descritti in questo
file, quindi il comportamento (compreso il salto dei file invariati, il
riconoscimento dei dischi per identità, ecc.) è identico.

Passando il mouse sul titolo di ogni scheda, o su un singolo campo/pulsante,
appare un riquadro con la spiegazione di cosa fa.

Durante Dischi, Indicizza o Sincronizza (le operazioni più lunghe) sono
disponibili tre pulsanti in alto:

- **Interrompi**: ferma subito l'operazione, appena finito il file su cui si
  trova; tutto quello già fatto resta nel database.
- **Riprendi**: continua l'ultima operazione da dove era stata interrotta,
  saltando i file già fatti.
- **Cancella**: annulla l'ultima operazione (in corso o già finita): rimuove
  dal database i file che erano stati aggiunti per la prima volta durante
  quell'operazione (non tocca temi/parole chiave già esistenti né i file
  segnalati come cestinati/cancellati durante una sincronizzazione).

Non c'è nessun percorso da modificare: l'ambiente virtuale e il database
vivono sempre dentro la cartella del progetto stessa (`.venv312\` e
`file_classifier.db`, calcolati in base alla posizione dello script, non
alla cartella da cui viene lanciato). Questo significa che **copiando
l'intera cartella `file-classifier` su un altro disco o un altro
computer**, tutto continua a funzionare — database compreso — senza
dover riconfigurare nulla.

### Si preparano da soli, alla prima esecuzione

Ogni script, prima di lanciare il comando, chiama in automatico
`_setup.bat` (nella stessa cartella), che verifica che tutto il necessario
sia a posto e, se manca, lo prepara da sé:

- rimuove da solo il blocco di sicurezza di Windows dai file del progetto
  (lo stesso visto con l'errore "pericoloso"), così non serve più lanciare
  `Unblock-File` a mano;
- se l'ambiente virtuale (`.venv312`) non esiste o non funziona più (es.
  cartella appena copiata su un altro PC, o su un disco dove non c'era
  ancora), lo crea da zero con il Python disponibile sul sistema;
- se il programma o le sue dipendenze non risultano installati, esegue da
  sé `pip install -e .`.

La prima volta (o dopo aver spostato la cartella su un PC nuovo) questi
passaggi possono richiedere qualche minuto in più; dalle volte successive
vengono saltati perché tutto è già pronto. Se sul sistema non è installato
alcun Python, lo script lo dice chiaramente e si ferma (è il solo passaggio
che resta manuale, perché installare un programma di terze parti senza
chiederlo non è una buona idea).

### Quattro pulsanti sul desktop, creati in automatico

Lo script `scripts/windows/crea_collegamenti_desktop.ps1` crea da solo sul
Desktop i collegamenti a `cerca.bat`, `agente.bat`, `query.bat` e
`interfaccia.bat` (le quattro icone per cercare, analizzare i dischi,
interrogare i contenuti e aprire l'interfaccia grafica con tutte le
funzioni). Va eseguito una sola volta, da PowerShell:

```powershell
cd "C:\...\file-classifier\scripts\windows"
.\crea_collegamenti_desktop.ps1
```

Se PowerShell si lamenta dei permessi di esecuzione:

```powershell
powershell -ExecutionPolicy Bypass -File .\crea_collegamenti_desktop.ps1
```

Compaiono quattro icone sul Desktop: **Cerca file**, **Analizza dischi**,
**Interroga contenuti**, **Interfaccia grafica**. Da lì, per metterne una
anche sulla barra delle applicazioni:

1. Clic destro sull'icona sul Desktop → **Aggiungi a Start** (se non
   compare "Aggiungi alla barra delle applicazioni" direttamente).
2. Dal menu Start, clic destro sul riquadro appena creato → **Aggiungi alla
   barra delle applicazioni** (oppure trascina il riquadro dal menu Start
   alla barra delle applicazioni).

(`sync.bat` non ha un'icona creata dallo script, perché normalmente gira da
sola pianificata o in `--loop`; se la vuoi anche sul desktop, clic destro su
`sync.bat` → **Invia a → Desktop (crea collegamento)**, stessa procedura.)

Su Linux/macOS l'equivalente è creare un launcher (un file `.desktop` su
Linux, un'app Automator o un collegamento nel Dock su macOS) che esegua lo
script `.sh` desiderato.

## Note di sicurezza

- `organize` di default è **dry-run**: nessun file viene toccato finché non
  si aggiunge `--execute`.
- Con `--mode copy` (default) i file originali restano intatti; con
  `--mode move` vengono spostati fisicamente — usarlo solo dopo aver
  verificato il piano in dry-run.
- In caso di nomi duplicati nella stessa cartella tema, ai file successivi
  viene aggiunto un suffisso numerico (`_1`, `_2`, ...) per evitare
  sovrascritture.

## Sviluppo e test

```bash
pip install -e . pytest
pytest
```

## Struttura del progetto

```
file_classifier/
  extractor.py   # estrazione del testo dai file (txt, pdf, docx, immagini opzionali, ...)
  drives.py      # individuazione dei dischi/unità presenti sul sistema
  volume_id.py   # identità stabile di un disco (seriale/UUID), non la lettera
  trash.py       # individuazione dei file nel cestino (per 'sync')
  shutdown_guard.py  # blocco/spegnimento di Windows per 'sync --block-shutdown'
  db.py          # schema SQLite + indice full-text (FTS5) + tabella parole chiave
  classifier.py  # classificazione per argomento (TF-IDF + KMeans)
  organizer.py   # pianificazione ed esecuzione della riorganizzazione
  opener.py      # apertura di file/cartelle nel file manager del sistema
  cli.py         # comandi: index, drives, agente, classify, organize, sync,
                 # query, themes, keywords, find, open, cerca
  gui.py         # interfaccia grafica (Tkinter): richiama le stesse funzioni di cli.py
tests/           # test automatici per ciascun modulo
scripts/
  windows/       # cerca.bat, agente.bat, query.bat, sync.bat, interfaccia.bat
                 # + _setup.bat (verifica/prepara l'ambiente, uso interno)
                 # + crea_collegamenti_desktop.ps1 (icone sul Desktop)
  unix/          # sync.sh, cerca.sh (equivalenti per Linux/macOS)
```

## Percorsi e progresso

Su Windows, installare nell'ambiente virtuale con `py -m venv .venv`,
attivarlo con `.venv\Scripts\Activate.ps1`, poi usare `python -m pip install -e . pytest`.
Esempio: `file-classifier --db C:\Archivio\indice.db index D:\Documenti`.

`index` scrive eventi JSON Lines su stderr: `start`, `processing`, `indexed`,
`skipped`, `complete`, con percorso e contatori `indexed`, `skipped`,
`metadata_only`. Il numero totale non è noto durante la scansione.
Il database attivo e i suoi file SQLite ausiliari sono esclusi dall'indice.

La destinazione deve essere esterna alle origini registrate da `index`.
Per vecchi database privi delle radici di scansione, il controllo usa le
cartelle dei file originali: reindicizzare prima dell'organizzazione per
registrare la radice completa. I file già nella destinazione vengono saltati.
Le collisioni presenti durante la pianificazione ricevono suffissi numerici;
una collisione successiva interrompe l'esecuzione senza sovrascrivere il file.

Dopo `copy` e `move`, `original_path` conserva la provenienza e `current_path`
indica la destinazione; la copia lascia anche l'originale sul disco.
La reindicizzazione dell'originale ancora presente o della destinazione aggiorna
lo stesso record senza perdere il percorso organizzato.
Il piano non è una transazione globale: un errore può lasciare già completate
le operazioni precedenti. Non modificare contemporaneamente origini e destinazioni.

## Configurazione verificata su Windows

Verifica eseguita dall'utente il 9 ottobre 2026: Windows, Python 3.12.10,
scikit-learn 1.8.0, **33 test passati**. Con scikit-learn 1.9.1,
Smart App Control bloccava `sparsefuncs_fast` sia su Python 3.14 sia su 3.12.
La versione 1.8.0 ha funzionato senza modificare le protezioni di Windows;
le dipendenze del progetto la fissano per riprodurre questa configurazione.
Non è una garanzia di accettazione su ogni sistema Windows.

Da PowerShell, nella cartella del progetto:

```powershell
py install 3.12
py -3.12 -m venv .venv312
.\.venv312\Scripts\python.exe -m pip install -e . pytest
.\.venv312\Scripts\python.exe -m pytest -v tests
.\.venv312\Scripts\python.exe -m file_classifier --help
```
