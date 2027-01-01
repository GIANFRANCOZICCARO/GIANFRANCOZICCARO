"""Descrizione dettagliata del contenuto di immagini e documenti tramite un
modello IA che gira in locale via LM Studio o Ollama: nessun dato esce dal
computer, ma a differenza di OCR/riconoscimento soggetto (extractor.py,
sempre disponibili una volta installati gli extra 'immagini') questa
funzione richiede che LM Studio o Ollama siano già installati e avviati sul
computer. Per le immagini (classify_image) serve un modello che le legge
(es. llava, qualunque Gemma/Llama "vision"); per i documenti
(classify_document_text) basta un modello solo testo già caricato/scaricato.

Usa solo la libreria standard (urllib) apposta per non aggiungere una
nuova dipendenza esterna per una funzione opzionale."""

from __future__ import annotations

import base64
import io
import json
import urllib.error
import urllib.request
from pathlib import Path

LMSTUDIO_MODELS_URL = "http://localhost:1234/v1/models"
LMSTUDIO_NATIVE_MODELS_URL = "http://localhost:1234/api/v0/models"
LMSTUDIO_CHAT_URL = "http://localhost:1234/v1/chat/completions"
OLLAMA_TAGS_URL = "http://localhost:11434/api/tags"
OLLAMA_SHOW_URL = "http://localhost:11434/api/show"
OLLAMA_GENERATE_URL = "http://localhost:11434/api/generate"

CHECK_TIMEOUT = 3
DEFAULT_TIMEOUT = 600
IMAGE_MAX_SIDE = 512

# Sottostringhe tipiche dei nomi dei modelli "con visione" (usate solo come
# indizio di ripiego quando il server non dice esplicitamente se un modello
# legge le immagini): non è una lista esaustiva, ma copre le famiglie più
# diffuse su Ollama/LM Studio.
_VISION_NAME_HINTS = (
    "vision", "vl", "llava", "bakllava", "moondream", "minicpm-v", "cogvlm",
    "qwen2-vl", "qwen2.5-vl", "qwen-vl", "pixtral", "internvl", "idefics",
    "phi-3-vision", "phi3.5-vision", "gemma3", "llama3.2-vision", "fuyu",
)

CATEGORIE = [
    "PERSONE", "FAMIGLIA", "CANE_ANIMALI", "DOCUMENTI", "LIBRI_UNIVERSITA",
    "CASA_INTERNI", "VIAGGI_LUOGHI", "MARE", "MONTAGNA", "CIBO", "OGGETTI",
    "AUTO_MEZZI", "NATURA_PAESAGGI", "SCREENSHOT", "IMMAGINE_WEB_SOCIAL",
    "ALTRO", "DA_CONTROLLARE",
]

_PROMPT = f"""Classifica questa immagine per un archivio fotografico personale.

Rispondi SOLO con JSON valido.

Scegli UNA categoria tra:
{", ".join(CATEGORIE)}

Regole:
PERSONE = persone non familiari.
FAMIGLIA = parenti, bambini, feste familiari.
CANE_ANIMALI = cani, gatti, animali.
DOCUMENTI = fogli, ricevute, bollette, moduli, lettere.
LIBRI_UNIVERSITA = libri, appunti, studio, pagine di testo.
CASA_INTERNI = stanze, mobili, cucina, salone, bagno.
MARE = spiaggia, mare, costa, porto, barche, scogli.
MONTAGNA = montagne, neve, sentieri, rifugi, paesaggi montani.
CIBO = piatti, tavola, alimenti, ristorante, gelato.
AUTO_MEZZI = auto, moto, bus, treni.
OGGETTI = oggetti isolati, strumenti, scatole, prodotti.
VIAGGI_LUOGHI = città, monumenti, chiese, strade, luoghi.
NATURA_PAESAGGI = campagna, alberi, parchi, fiori.
SCREENSHOT = schermata telefono o computer.
IMMAGINE_WEB_SOCIAL = meme, immagini social, grafiche web.
ALTRO = immagine leggibile ma non classificabile.
DA_CONTROLLARE = se non sei sicuro.

JSON:
{{
  "categoria": "UNA_CATEGORIA",
  "sottocategoria": "breve",
  "descrizione": "breve descrizione in italiano",
  "parole_chiave": ["parola1", "parola2", "parola3"],
  "confidenza": 0
}}
"""


def _http_get_json(url: str, timeout: float) -> dict | list | None:
    try:
        with urllib.request.urlopen(url, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8", errors="replace"))
    except (urllib.error.URLError, OSError, ValueError, TimeoutError):
        return None


def _http_post_json(url: str, payload: dict, timeout: float) -> dict | None:
    data = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(url, data=data, headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8", errors="replace"))


def _http_post_json_safe(url: str, payload: dict, timeout: float) -> dict | None:
    """Come _http_post_json, ma non solleva mai eccezioni: ritorna None in
    caso di qualunque errore (server non raggiungibile, risposta non JSON,
    endpoint inesistente su versioni più vecchie). Usata per i controlli
    diagnostici, dove un singolo probe fallito non deve bloccare gli altri."""
    try:
        return _http_post_json(url, payload, timeout)
    except (urllib.error.URLError, OSError, ValueError, TimeoutError):
        return None


def _lmstudio_models() -> list[str]:
    data = _http_get_json(LMSTUDIO_MODELS_URL, CHECK_TIMEOUT)
    if not data:
        return []
    return [m["id"] for m in data.get("data", []) if "id" in m]


def _ollama_models() -> list[str]:
    data = _http_get_json(OLLAMA_TAGS_URL, CHECK_TIMEOUT)
    if not data:
        return []
    return [m["name"] for m in data.get("models", []) if "name" in m]


def _name_suggests_vision(model: str) -> bool:
    nome = model.lower()
    return any(hint in nome for hint in _VISION_NAME_HINTS)


def _ollama_capabilities(model: str) -> list[str] | None:
    """Elenco delle capacità dichiarate da Ollama per questo modello (es.
    ['completion', 'vision']), o None se Ollama non è raggiungibile o non
    le dichiara (versioni più vecchie)."""
    data = _http_post_json_safe(OLLAMA_SHOW_URL, {"model": model}, CHECK_TIMEOUT)
    if not data:
        return None
    capabilities = data.get("capabilities")
    return capabilities if isinstance(capabilities, list) else None


def _lmstudio_model_type(model: str) -> str | None:
    """Il campo 'type' dell'API nativa di LM Studio per questo modello
    ('vlm' per i modelli con visione, 'llm' per quelli solo testo), o None
    se non determinabile (server non raggiungibile, API non disponibile in
    versioni di LM Studio più vecchie, o modello non trovato)."""
    data = _http_get_json(LMSTUDIO_NATIVE_MODELS_URL, CHECK_TIMEOUT)
    if not data:
        return None
    for m in data.get("data", []):
        if m.get("id") == model:
            return m.get("type")
    return None


def model_vision_status(server: str, model: str) -> tuple[bool | None, str]:
    """Se il modello indicato legge le immagini. Ritorna (esito, fonte):
    esito è True/False se il server lo dichiara esplicitamente, None se non
    determinabile con certezza (in tal caso si ripiega sul nome del
    modello, con fonte 'nome' invece di 'server'); 'sconosciuto' se non si
    può dire nulla nemmeno dal nome."""
    if server == "ollama":
        capabilities = _ollama_capabilities(model)
        if capabilities is not None:
            return ("vision" in capabilities), "server"
    elif server == "lmstudio":
        tipo = _lmstudio_model_type(model)
        if tipo is not None:
            return (tipo == "vlm"), "server"

    if _name_suggests_vision(model):
        return True, "nome"
    return None, "sconosciuto"


def list_available_models() -> list[dict]:
    """Per ogni server IA locale raggiungibile adesso, i modelli disponibili
    con l'esito di model_vision_status per ciascuno. Lista vuota se nessun
    server risponde. Usata per il controllo 'Verifica IA locale'."""
    risultati = []
    for server, models in (("lmstudio", _lmstudio_models()), ("ollama", _ollama_models())):
        for model in models:
            vision, fonte = model_vision_status(server, model)
            risultati.append({"server": server, "modello": model, "vision": vision, "fonte": fonte})
    return risultati


def format_availability_report(models: list[dict]) -> str:
    """Il risultato di list_available_models in un testo leggibile, da
    mostrare all'utente (CLI o GUI)."""
    if not models:
        return ("Nessun server IA locale raggiungibile (LM Studio su http://localhost:1234 "
                "o Ollama su http://localhost:11434). Avvialo con un modello che legge le "
                "immagini e riprova.")

    righe = []
    for m in models:
        etichetta = {"lmstudio": "LM Studio", "ollama": "Ollama"}[m["server"]]
        if m["vision"] is True:
            esito = "SÌ, legge le immagini" + (" (dal nome, non confermato dal server)" if m["fonte"] == "nome" else "")
        elif m["vision"] is False:
            esito = "NO, solo testo"
        else:
            esito = "non determinabile"
        righe.append(f"  - [{etichetta}] {m['modello']}: {esito}")

    nessuno_con_visione = not any(m["vision"] for m in models)
    intestazione = "Modelli trovati:\n"
    piede = ("\n\nNessuno dei modelli trovati sembra leggere le immagini: scaricane uno "
             "(es. llava, qwen2-vl, llama3.2-vision) per usare la descrizione con IA locale."
             if nessuno_con_visione else "")
    return intestazione + "\n".join(righe) + piede


def detect_server() -> tuple[str, str] | None:
    """Rileva quale server IA locale è raggiungibile adesso, e un modello
    da usare. Ritorna (server, modello) con server in ('lmstudio', 'ollama'),
    o None se nessuno dei due risponde. Preferisce LM Studio (come nello
    script originale, con ripiego su Ollama)."""
    models = _lmstudio_models()
    if models:
        return "lmstudio", models[0]
    models = _ollama_models()
    if models:
        return "ollama", models[0]
    return None


def is_available() -> bool:
    return detect_server() is not None


def all_model_names() -> list[str]:
    """Tutti i nomi dei modelli disponibili adesso su LM Studio e Ollama
    insieme, utile per controllare se un modello scelto dall'utente esiste
    davvero prima di avviare una lunga scansione."""
    return _lmstudio_models() + _ollama_models()


def find_server_for_model(model: str) -> str | None:
    """In quale dei due server (lmstudio/ollama) si trova adesso il modello
    indicato, o None se non risulta su nessuno dei due."""
    if model in _lmstudio_models():
        return "lmstudio"
    if model in _ollama_models():
        return "ollama"
    return None


CATEGORIE_DOCUMENTI = [
    "IDENTITA", "BANCARI", "CONTRATTI", "RICEVUTE_FATTURE", "LAVORO",
    "UNIVERSITA_STUDIO", "CORRISPONDENZA_PERSONALE", "MODULI_BUROCRAZIA",
    "SALUTE", "ALTRO", "DA_CONTROLLARE",
]

TESTO_DOCUMENTO_MAX_CHARS = 4000


def _prompt_documenti(testo: str) -> str:
    return f"""Classifica questo documento per un archivio personale, in base al testo estratto.

Rispondi SOLO con JSON valido.

Scegli UNA categoria tra:
{", ".join(CATEGORIE_DOCUMENTI)}

Regole:
IDENTITA = carta d'identità, passaporto, patente, codice fiscale.
BANCARI = estratti conto, bonifici, carte di credito, investimenti.
CONTRATTI = contratti di affitto, lavoro, acquisto, assicurazioni.
RICEVUTE_FATTURE = scontrini, ricevute, fatture, bollette.
LAVORO = buste paga, documenti aziendali, curriculum.
UNIVERSITA_STUDIO = appunti, tesi, certificati di studio, pagelle.
CORRISPONDENZA_PERSONALE = lettere, email stampate, messaggi personali.
MODULI_BUROCRAZIA = moduli della pubblica amministrazione, autocertificazioni.
SALUTE = referti medici, ricette, analisi cliniche.
ALTRO = documento leggibile ma non classificabile nelle categorie sopra.
DA_CONTROLLARE = se non sei sicuro.

Testo del documento (estratto, può essere parziale):
\"\"\"
{testo}
\"\"\"

JSON:
{{
  "categoria": "UNA_CATEGORIA",
  "sottocategoria": "breve",
  "descrizione": "breve descrizione in italiano",
  "parole_chiave": ["parola1", "parola2", "parola3"],
  "confidenza": 0
}}
"""


def _prepara_immagine_base64(path: Path, max_side: int = IMAGE_MAX_SIDE) -> str:
    from PIL import Image

    with Image.open(path) as img:
        img = img.convert("RGB")
        img.thumbnail((max_side, max_side))
        buffer = io.BytesIO()
        img.save(buffer, "JPEG", quality=80, optimize=True)
    return base64.b64encode(buffer.getvalue()).decode("utf-8")


def _estrai_json_da_testo(testo: str) -> dict | None:
    """Prova a estrarre un JSON anche se il modello aggiunge testo prima o
    dopo (alcuni modelli non rispettano "rispondi solo con JSON")."""
    testo = testo.strip()
    try:
        return json.loads(testo)
    except ValueError:
        pass
    inizio, fine = testo.find("{"), testo.rfind("}")
    if inizio != -1 and fine != -1 and fine > inizio:
        try:
            return json.loads(testo[inizio:fine + 1])
        except ValueError:
            pass
    return None


_ERRORE_RISULTATO = {
    "categoria": "DA_CONTROLLARE", "sottocategoria": "", "descrizione": "",
    "parole_chiave": [], "confidenza": 0,
}


def _chiedi_lmstudio(model: str, img_b64: str, timeout: float) -> str:
    payload = {
        "model": model,
        "messages": [{
            "role": "user",
            "content": [
                {"type": "text", "text": _PROMPT},
                {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{img_b64}"}},
            ],
        }],
        "temperature": 0.1,
        "max_tokens": 400,
    }
    risposta = _http_post_json(LMSTUDIO_CHAT_URL, payload, timeout)
    return risposta["choices"][0]["message"]["content"]


def _chiedi_ollama(model: str, img_b64: str, timeout: float) -> str:
    payload = {
        "model": model, "prompt": _PROMPT, "images": [img_b64],
        "stream": False, "options": {"temperature": 0.1},
    }
    risposta = _http_post_json(OLLAMA_GENERATE_URL, payload, timeout)
    return risposta["response"]


def _chiedi_lmstudio_testo(model: str, prompt: str, timeout: float) -> str:
    payload = {
        "model": model,
        "messages": [{"role": "user", "content": prompt}],
        "temperature": 0.1,
        "max_tokens": 400,
    }
    risposta = _http_post_json(LMSTUDIO_CHAT_URL, payload, timeout)
    return risposta["choices"][0]["message"]["content"]


def _chiedi_ollama_testo(model: str, prompt: str, timeout: float) -> str:
    payload = {
        "model": model, "prompt": prompt,
        "stream": False, "options": {"temperature": 0.1},
    }
    risposta = _http_post_json(OLLAMA_GENERATE_URL, payload, timeout)
    return risposta["response"]


def classify_document_text(text: str, server: str | None = None, model: str | None = None,
                            timeout: float = DEFAULT_TIMEOUT) -> dict:
    """Come classify_image, ma per il testo di un documento (PDF/DOCX/testo)
    invece che per un'immagine: non serve un modello "con visione", va bene
    anche un modello solo testo già avviato su LM Studio/Ollama. Ritorna
    sempre un dizionario con categoria/sottocategoria/descrizione/
    parole_chiave/confidenza/errore (errore vuoto in caso di successo): non
    solleva mai eccezioni."""
    if model is not None and server is None:
        server = find_server_for_model(model)
        if server is None:
            return {**_ERRORE_RISULTATO, "errore": f"modello '{model}' non trovato né su LM Studio né su Ollama"}
    elif server is None or model is None:
        rilevato = detect_server()
        if rilevato is None:
            return {**_ERRORE_RISULTATO, "errore": "nessun server IA locale raggiungibile (LM Studio/Ollama)"}
        server, model = rilevato

    testo_troncato = text.strip()[:TESTO_DOCUMENTO_MAX_CHARS]
    if not testo_troncato:
        return {**_ERRORE_RISULTATO, "errore": "nessun testo da classificare"}

    prompt = _prompt_documenti(testo_troncato)
    try:
        risposta = _chiedi_lmstudio_testo(model, prompt, timeout) if server == "lmstudio" \
            else _chiedi_ollama_testo(model, prompt, timeout)
    except TimeoutError:
        return {**_ERRORE_RISULTATO, "errore": "timeout: il modello ha impiegato troppo tempo su questo documento"}
    except Exception as exc:  # noqa: BLE001
        return {**_ERRORE_RISULTATO, "errore": str(exc)}

    dati = _estrai_json_da_testo(risposta)
    if dati is None:
        return {**_ERRORE_RISULTATO, "descrizione": risposta[:500], "errore": "risposta del modello non in formato JSON"}

    categoria = str(dati.get("categoria", "DA_CONTROLLARE")).strip().upper()
    if categoria not in CATEGORIE_DOCUMENTI:
        categoria = "DA_CONTROLLARE"

    parole_chiave = dati.get("parole_chiave", [])
    if not isinstance(parole_chiave, list):
        parole_chiave = [str(parole_chiave)] if parole_chiave else []
    parole_chiave = [str(p).strip() for p in parole_chiave if str(p).strip()]

    try:
        confidenza = max(0, min(100, int(dati.get("confidenza", 0))))
    except (TypeError, ValueError):
        confidenza = 0

    return {
        "categoria": categoria,
        "sottocategoria": str(dati.get("sottocategoria", "")).strip(),
        "descrizione": str(dati.get("descrizione", "")).strip(),
        "parole_chiave": parole_chiave,
        "confidenza": confidenza,
        "errore": "",
    }


def classify_image(path: Path, server: str | None = None, model: str | None = None,
                    timeout: float = DEFAULT_TIMEOUT) -> dict:
    """Descrive il contenuto di un'immagine tramite il modello IA "con
    visione" disponibile in locale. Ritorna sempre un dizionario con
    categoria/sottocategoria/descrizione/parole_chiave/confidenza/errore
    (errore vuoto in caso di successo): non solleva mai eccezioni, anche
    in caso di server non raggiungibile, timeout o risposta malformata."""
    if model is not None and server is None:
        server = find_server_for_model(model)
        if server is None:
            return {**_ERRORE_RISULTATO, "errore": f"modello '{model}' non trovato né su LM Studio né su Ollama"}
    elif server is None or model is None:
        rilevato = detect_server()
        if rilevato is None:
            return {**_ERRORE_RISULTATO, "errore": "nessun server IA locale raggiungibile (LM Studio/Ollama)"}
        server, model = rilevato

    try:
        img_b64 = _prepara_immagine_base64(path)
    except Exception as exc:  # noqa: BLE001
        return {**_ERRORE_RISULTATO, "errore": f"errore preparazione immagine: {exc}"}

    try:
        testo = _chiedi_lmstudio(model, img_b64, timeout) if server == "lmstudio" \
            else _chiedi_ollama(model, img_b64, timeout)
    except TimeoutError:
        return {**_ERRORE_RISULTATO, "errore": "timeout: il modello ha impiegato troppo tempo su questa immagine"}
    except Exception as exc:  # noqa: BLE001
        return {**_ERRORE_RISULTATO, "errore": str(exc)}

    dati = _estrai_json_da_testo(testo)
    if dati is None:
        return {**_ERRORE_RISULTATO, "descrizione": testo[:500], "errore": "risposta del modello non in formato JSON"}

    categoria = str(dati.get("categoria", "DA_CONTROLLARE")).strip().upper()
    if categoria not in CATEGORIE:
        categoria = "DA_CONTROLLARE"

    parole_chiave = dati.get("parole_chiave", [])
    if not isinstance(parole_chiave, list):
        parole_chiave = [str(parole_chiave)] if parole_chiave else []
    parole_chiave = [str(p).strip() for p in parole_chiave if str(p).strip()]

    try:
        confidenza = max(0, min(100, int(dati.get("confidenza", 0))))
    except (TypeError, ValueError):
        confidenza = 0

    return {
        "categoria": categoria,
        "sottocategoria": str(dati.get("sottocategoria", "")).strip(),
        "descrizione": str(dati.get("descrizione", "")).strip(),
        "parole_chiave": parole_chiave,
        "confidenza": confidenza,
        "errore": "",
    }


def format_tag(result: dict) -> str:
    """Il risultato di classify_image in forma di testo, da aggiungere al
    contenuto indicizzato: la descrizione diventa testo cercabile, mentre
    categoria/sottocategoria/parole chiave alimentano temi e ricerca per
    parola chiave. Stringa vuota se classify_image non ha ottenuto nulla
    di utilizzabile (es. server non raggiungibile)."""
    if result.get("errore") and not result.get("descrizione"):
        return ""
    parts = []
    if result.get("descrizione"):
        parts.append(result["descrizione"])
    tag_bits = [f"categoria IA: {result['categoria']}"]
    if result.get("sottocategoria"):
        tag_bits.append(f"sottocategoria IA: {result['sottocategoria']}")
    if result.get("parole_chiave"):
        tag_bits.append("parole chiave IA: " + ", ".join(result["parole_chiave"]))
    parts.append("[" + "; ".join(tag_bits) + "]")
    return "\n".join(parts)
