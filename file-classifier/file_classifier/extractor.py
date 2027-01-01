"""Estrazione del contenuto testuale dai file, per tipi diversi."""

from __future__ import annotations

import hashlib
import json
import os
import sys
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from .imagenet_labels_it import translate_label

MAX_CONTENT_CHARS = 200_000

# Cartelle di sistema/dell'ambiente, inutili da indicizzare e, nel caso di
# "System Volume Information"/"$Recycle.Bin", spesso non leggibili senza
# permessi di amministratore (il che farebbe fallire la scansione se non
# venissero saltate prima di provare a entrarci).
_EXCLUDED_DIR_NAMES = {
    # Windows
    "windows", "program files", "program files (x86)", "programdata",
    "$recycle.bin", "system volume information", "recovery", "perflogs",
    "msocache", "$windows.~bt", "$windows.~ws",
    # ambienti di sviluppo/dipendenze, non file personali
    "__pycache__", "node_modules", ".venv", ".venv312",
}

_FILE_ATTRIBUTE_HIDDEN = 0x2
_FILE_ATTRIBUTE_SYSTEM = 0x4


def _is_excluded_dir_name(name: str) -> bool:
    return name.lower() in _EXCLUDED_DIR_NAMES


def _has_windows_system_attribute(path: Path) -> bool:
    """Vero se Windows marca questo file/cartella come nascosto o di
    sistema (lo stesso criterio che Esplora File usa per nasconderlo di
    default, es. desktop.ini, Thumbs.db, hiberfil.sys)."""
    if sys.platform != "win32":
        return False
    try:
        attrs = path.stat().st_file_attributes
    except (AttributeError, OSError):
        return False
    return bool(attrs & (_FILE_ATTRIBUTE_HIDDEN | _FILE_ATTRIBUTE_SYSTEM))

TEXT_EXTENSIONS = {
    ".txt", ".md", ".rst", ".csv", ".tsv", ".log", ".ini", ".cfg", ".yaml", ".yml",
    ".py", ".js", ".ts", ".jsx", ".tsx", ".java", ".c", ".h", ".cpp", ".hpp", ".cs",
    ".go", ".rb", ".php", ".sh", ".sql", ".html", ".htm", ".xml", ".css", ".json",
}

IMAGE_EXTENSIONS = {".jpg", ".jpeg", ".png", ".bmp", ".gif", ".webp", ".tiff", ".tif"}

# Tipi di file su cui ha senso la classificazione del contenuto tramite IA
# locale (documenti testuali "da archivio personale"): esclude di proposito
# codice sorgente e altri TEXT_EXTENSIONS non pertinenti.
DOCUMENT_EXTENSIONS_FOR_IA = {
    ".pdf", ".docx", ".pptx", ".odt", ".ods", ".odp", ".txt", ".md", ".rst", ".csv",
}

ODF_EXTENSIONS = {".odt", ".ods", ".odp"}

# Caricati una sola volta (modelli pesanti): si popolano al primo utilizzo.
_ocr_reader = None
_image_classifier = None


@dataclass
class ExtractedFile:
    path: Path
    filename: str
    extension: str
    size_bytes: int
    modified_at: str
    content_hash: str
    content: str | None
    extraction_error: str | None = None


def sha256_of_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _read_text_file(path: Path) -> str:
    raw = path.read_bytes()
    return raw.decode("utf-8", errors="replace").replace("\r\n", "\n").replace("\r", "\n")


def _read_json_file(path: Path) -> str:
    try:
        data = json.loads(path.read_text(encoding="utf-8", errors="replace"))
        return json.dumps(data, ensure_ascii=False, indent=None)
    except json.JSONDecodeError:
        return _read_text_file(path)


def _read_pdf_file(path: Path) -> str:
    try:
        from pypdf import PdfReader
    except ImportError as exc:
        raise RuntimeError(
            "supporto PDF non disponibile: installare il pacchetto 'pypdf'"
        ) from exc

    reader = PdfReader(str(path))
    pages_text = []
    for page in reader.pages:
        try:
            pages_text.append(page.extract_text() or "")
        except Exception:
            continue
    return "\n".join(pages_text)


def _read_docx_file(path: Path) -> str:
    try:
        import docx
    except ImportError as exc:
        raise RuntimeError(
            "supporto DOCX non disponibile: installare il pacchetto 'python-docx'"
        ) from exc

    document = docx.Document(str(path))
    return "\n".join(paragraph.text for paragraph in document.paragraphs)


_ODF_TEXT_NS = "{urn:oasis:names:tc:opendocument:xmlns:text:1.0}"


def _read_odf_file(path: Path) -> str:
    """Testo di un documento OpenDocument (LibreOffice/OpenOffice: .odt
    Writer, .ods Calc, .odp Impress). Sono file ZIP con un 'content.xml'
    interno: usa solo le librerie standard (zipfile/xml), senza bisogno di
    una libreria esterna apposita (odfpy non installa in modo affidabile
    con i toolchain Python più recenti)."""
    import zipfile
    import xml.etree.ElementTree as ET

    try:
        with zipfile.ZipFile(path) as archive:
            with archive.open("content.xml") as fh:
                root = ET.parse(fh).getroot()
    except (zipfile.BadZipFile, KeyError, ET.ParseError) as exc:
        raise RuntimeError(f"file OpenDocument non valido o danneggiato: {exc}") from exc

    parts = []
    for elem in root.iter():
        if elem.tag in (f"{_ODF_TEXT_NS}p", f"{_ODF_TEXT_NS}h"):
            text = "".join(elem.itertext())
            if text.strip():
                parts.append(text)
    return "\n".join(parts)


def _read_pptx_file(path: Path) -> str:
    try:
        from pptx import Presentation
    except ImportError as exc:
        raise RuntimeError(
            "supporto PPTX non disponibile: installare il pacchetto 'python-pptx'"
        ) from exc

    presentation = Presentation(str(path))
    parts = []
    for slide in presentation.slides:
        for shape in slide.shapes:
            if shape.has_text_frame and shape.text_frame.text.strip():
                parts.append(shape.text_frame.text)
            if shape.has_table:
                for row in shape.table.rows:
                    for cell in row.cells:
                        if cell.text.strip():
                            parts.append(cell.text)
        if slide.has_notes_slide and slide.notes_slide.notes_text_frame.text.strip():
            parts.append(slide.notes_slide.notes_text_frame.text)
    return "\n".join(parts)


_IMMAGINI_HINT = "installare gli extra 'immagini' (pip install -e \".[immagini]\")"


def ocr_support_available() -> bool:
    """Vero se la libreria per l'OCR è installata (senza caricarla: solo
    un controllo economico, utile per un avviso mostrato una volta sola
    invece che ripetuto per ogni immagine)."""
    import importlib.util
    return importlib.util.find_spec("easyocr") is not None


def subject_recognition_available() -> bool:
    """Come ocr_support_available, per il riconoscimento del soggetto."""
    import importlib.util
    return importlib.util.find_spec("torchvision") is not None


def _get_ocr_reader():
    global _ocr_reader
    if _ocr_reader is None:
        import easyocr

        _ocr_reader = easyocr.Reader(["it", "en"], gpu=False, verbose=False)
    return _ocr_reader


def _get_image_classifier():
    """Ritorna predict(path, top_k) -> list[str], le etichette più probabili
    per il soggetto dell'immagine; carica il modello una sola volta."""
    global _image_classifier
    if _image_classifier is None:
        from PIL import Image
        import torch
        from torchvision.models import ResNet18_Weights, resnet18

        weights = ResNet18_Weights.DEFAULT
        model = resnet18(weights=weights)
        model.eval()
        categories = weights.meta["categories"]
        transform = weights.transforms()

        def predict(path: Path, top_k: int = 3) -> list[str]:
            with Image.open(path) as img:
                tensor = transform(img.convert("RGB")).unsqueeze(0)
            with torch.no_grad():
                probabilities = torch.nn.functional.softmax(model(tensor)[0], dim=0)
            top_indices = torch.topk(probabilities, k=min(top_k, len(categories))).indices.tolist()
            return [categories[i] for i in top_indices]

        _image_classifier = predict
    return _image_classifier


def _ocr_text(path: Path) -> str:
    """Testo letto nell'immagine (OCR). Stringa vuota se non ce n'è/non è
    leggibile; solleva RuntimeError solo se manca la libreria."""
    try:
        reader = _get_ocr_reader()
    except ImportError as exc:
        raise RuntimeError(f"supporto OCR non disponibile: {_IMMAGINI_HINT}") from exc

    try:
        results = reader.readtext(str(path), detail=0)
    except Exception:
        return ""
    return " ".join(results)


def _image_subject_labels(path: Path, top_k: int = 3) -> list[str]:
    """Le top_k etichette più probabili per il soggetto dell'immagine
    (classificazione visiva generica su ImageNet), tradotte in italiano.
    Lista vuota se non determinabile; solleva RuntimeError solo se manca
    la libreria."""
    try:
        predict = _get_image_classifier()
    except ImportError as exc:
        raise RuntimeError(f"supporto riconoscimento immagini non disponibile: {_IMMAGINI_HINT}") from exc

    try:
        labels = predict(path, top_k=top_k)
    except Exception:
        return []
    return [translate_label(label) for label in labels]


def _exif_tag(path: Path) -> str:
    """Riga con anno/fotocamera/GPS/probabile-screenshot-o-social, da
    aggiungere al contenuto indicizzato. Non solleva mai eccezioni: è
    un'informazione aggiuntiva, un EXIF illeggibile non deve far fallire
    l'indicizzazione dell'immagine."""
    from . import exif_info

    try:
        info = exif_info.read_exif(path)
        flags = exif_info.classify_flags(path, info)
        return exif_info.format_tag(info, flags)
    except Exception:  # noqa: BLE001
        return ""


def _llm_description_tag(path: Path, model: str | None = None) -> str:
    """Descrizione dettagliata del contenuto via IA locale (LM Studio/
    Ollama), se raggiungibile. 'model', se indicato, forza l'uso di quel
    modello specifico invece di quello scelto automaticamente. Non solleva
    mai eccezioni: un singolo file non descrivibile (server caduto a metà
    indicizzazione, immagine illeggibile, timeout) non deve far fallire
    l'indicizzazione, che deve comunque salvare OCR/soggetto/EXIF già
    raccolti per quel file."""
    from . import llm_vision

    try:
        result = llm_vision.classify_image(path, model=model)
        return llm_vision.format_tag(result)
    except Exception:  # noqa: BLE001
        return ""


def _document_description_tag(text: str, model: str | None = None) -> str:
    """Categoria/descrizione/parole chiave del contenuto di un documento
    (PDF/DOCX/testo) via IA locale (LM Studio/Ollama), se raggiungibile.
    'model', se indicato, forza l'uso di quel modello specifico. Non
    solleva mai eccezioni: un documento non classificabile non deve far
    fallire l'indicizzazione, che salva comunque il testo estratto."""
    from . import llm_vision

    try:
        result = llm_vision.classify_document_text(text, model=model)
        return llm_vision.format_tag(result)
    except Exception:  # noqa: BLE001
        return ""


def _read_image_file(path: Path, describe_images: bool = False, ia_model: str | None = None) -> str:
    try:
        from PIL import Image  # noqa: F401 - verifica solo che Pillow sia installato
    except ImportError as exc:
        raise RuntimeError(f"supporto immagini non disponibile: {_IMMAGINI_HINT}") from exc

    parts = []
    # OCR e riconoscimento soggetto richiedono librerie facoltative in più
    # (easyocr/torchvision) rispetto a EXIF/IA locale (che usano solo
    # Pillow): se mancano, non devono impedire di salvare comunque EXIF e
    # la descrizione IA, utili anche da sole. Il mancato OCR/soggetto viene
    # segnalato una volta sola a monte (vedi ocr_support_available/
    # subject_recognition_available), non qui file per file.
    try:
        text = _ocr_text(path)
        if text.strip():
            parts.append(text)
    except RuntimeError:
        pass

    try:
        labels = _image_subject_labels(path)
        if labels:
            parts.append("[soggetto: " + ", ".join(labels) + "]")
    except RuntimeError:
        pass

    exif_tag = _exif_tag(path)
    if exif_tag:
        parts.append(exif_tag)

    if describe_images:
        llm_tag = _llm_description_tag(path, model=ia_model)
        if llm_tag:
            parts.append(llm_tag)

    return "\n".join(parts)


def extract_content(path: Path, analyze_images: bool = False, describe_images: bool = False,
                     ia_model: str | None = None, describe_documents: bool = False,
                     ia_model_documenti: str | None = None) -> tuple[str | None, str | None]:
    """Ritorna (contenuto, errore). Uno dei due è sempre None."""
    ext = path.suffix.lower()
    try:
        if ext == ".json":
            content = _read_json_file(path)
        elif ext in TEXT_EXTENSIONS:
            content = _read_text_file(path)
        elif ext == ".pdf":
            content = _read_pdf_file(path)
        elif ext == ".docx":
            content = _read_docx_file(path)
        elif ext == ".pptx":
            content = _read_pptx_file(path)
        elif ext in ODF_EXTENSIONS:
            content = _read_odf_file(path)
        elif ext in IMAGE_EXTENSIONS and analyze_images:
            content = _read_image_file(path, describe_images=describe_images, ia_model=ia_model)
        else:
            return None, f"tipo di file non supportato: {ext or '(nessuna estensione)'}"
    except Exception as exc:  # noqa: BLE001 - vogliamo comunque indicizzare i metadati
        return None, str(exc)

    if describe_documents and ext in DOCUMENT_EXTENSIONS_FOR_IA and content and content.strip():
        tag = _document_description_tag(content, model=ia_model_documenti)
        if tag:
            content = content + "\n" + tag

    if content is not None and len(content) > MAX_CONTENT_CHARS:
        content = content[:MAX_CONTENT_CHARS]
    return content, None


def extract_file(path: Path, analyze_images: bool = False, describe_images: bool = False,
                  ia_model: str | None = None, describe_documents: bool = False,
                  ia_model_documenti: str | None = None) -> ExtractedFile:
    stat = path.stat()
    content, error = extract_content(path, analyze_images=analyze_images, describe_images=describe_images,
                                      ia_model=ia_model, describe_documents=describe_documents,
                                      ia_model_documenti=ia_model_documenti)
    return ExtractedFile(
        path=path,
        filename=path.name,
        extension=path.suffix.lower(),
        size_bytes=stat.st_size,
        modified_at=datetime.fromtimestamp(stat.st_mtime).isoformat(),
        content_hash=sha256_of_file(path),
        content=content,
        extraction_error=error,
    )


def iter_files(root: Path, skip_hidden: bool = True, skip_system: bool = True):
    root = Path(root)
    for dirpath, dirnames, filenames in os.walk(root, onerror=lambda _err: None):
        current = Path(dirpath)
        dirnames[:] = [
            d for d in dirnames
            if not (skip_hidden and d.startswith("."))
            and not (skip_system and (_is_excluded_dir_name(d) or _has_windows_system_attribute(current / d)))
        ]
        for filename in filenames:
            if skip_hidden and filename.startswith("."):
                continue
            path = current / filename
            if skip_system and _has_windows_system_attribute(path):
                continue
            if path.is_file():
                yield path
