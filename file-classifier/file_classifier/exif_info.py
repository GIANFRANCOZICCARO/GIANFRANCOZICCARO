"""Metadati EXIF delle immagini (data dello scatto, fotocamera, GPS) e
alcune regole semplici per segnalare probabili screenshot/immagini
provenienti da social: stessa logica di un classico script di controllo
archivio fotografico, qui integrata nell'indicizzazione principale invece
di restare un passaggio separato."""

from __future__ import annotations

from pathlib import Path

_SOCIAL_SOFTWARE_HINTS = ("whatsapp", "instagram", "facebook")


def read_exif(path: Path) -> dict:
    """Ritorna le informazioni EXIF rilevanti. Non solleva mai eccezioni:
    se mancano EXIF, o Pillow non è installato, o il file non è leggibile,
    ritorna i valori di default (con 'ha_exif': False e, se pertinente,
    'errore' valorizzato)."""
    info = {
        "ha_exif": False, "data_scatto": "", "anno": "", "marca": "",
        "modello": "", "software": "", "gps_presente": False,
        "larghezza": None, "altezza": None, "errore": "",
    }
    try:
        from PIL import ExifTags, Image
    except ImportError:
        return info

    try:
        with Image.open(path) as img:
            info["larghezza"], info["altezza"] = img.width, img.height
            exif_raw = img.getexif()
            if not exif_raw:
                return info

            info["ha_exif"] = True
            exif = {ExifTags.TAGS.get(tag_id, tag_id): valore for tag_id, valore in exif_raw.items()}

            data_scatto = exif.get("DateTimeOriginal") or exif.get("DateTimeDigitized") or exif.get("DateTime") or ""
            info["data_scatto"] = _pulisci(data_scatto)
            anno = info["data_scatto"][:4]
            info["anno"] = anno if anno.isdigit() else ""
            info["marca"] = _pulisci(exif.get("Make", ""))
            info["modello"] = _pulisci(exif.get("Model", ""))
            info["software"] = _pulisci(exif.get("Software", ""))
            info["gps_presente"] = bool(exif.get("GPSInfo"))
    except Exception as exc:  # noqa: BLE001 - un EXIF malformato non deve far fallire l'indicizzazione
        info["errore"] = str(exc)
    return info


def _pulisci(valore) -> str:
    try:
        return str(valore).replace("\x00", "").strip()
    except Exception:
        return ""


def classify_flags(path: Path, info: dict) -> list[str]:
    """Etichette derivate dai metadati EXIF e dal nome/tipo di file, per
    riconoscere a colpo d'occhio screenshot e immagini da social anche
    senza aprirle."""
    nome = path.name.lower()
    flags = []

    if not info["ha_exif"]:
        flags.append("senza-exif")
    if not info["data_scatto"]:
        flags.append("senza-data-scatto")
    flags.append("con-gps" if info["gps_presente"] else "senza-gps")

    if "screenshot" in nome or "screen" in nome:
        flags.append("probabile-screenshot")
    elif path.suffix.lower() == ".png" and not info["ha_exif"]:
        flags.append("possibile-screenshot-o-immagine-web")

    if any(hint in info["software"].lower() for hint in _SOCIAL_SOFTWARE_HINTS):
        flags.append("probabile-social")

    return flags


def format_tag(info: dict, flags: list[str]) -> str:
    """Una riga riassuntiva EXIF/flag da aggiungere al contenuto indicizzato
    di un'immagine: la rende cercabile con 'cerca'/'query' (es. per anno o
    per fotocamera) e contribuisce ai temi/parole chiave. Stringa vuota se
    non c'è nulla di significativo da segnalare (non dovrebbe mai capitare,
    dato che almeno un flag gps/exif è sempre presente)."""
    parts = []
    if info["anno"]:
        parts.append(f"anno-{info['anno']}")
    fotocamera = " ".join(p for p in (info["marca"], info["modello"]) if p)
    if fotocamera:
        parts.append(f"fotocamera: {fotocamera}")
    parts.extend(flags)
    return "[exif: " + ", ".join(parts) + "]" if parts else ""
