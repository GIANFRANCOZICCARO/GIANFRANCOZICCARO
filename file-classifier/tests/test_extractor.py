import sys
from pathlib import Path

from file_classifier import extractor
from file_classifier.extractor import extract_content, extract_file, iter_files


def _make_png(path: Path) -> None:
    from PIL import Image

    Image.new("RGB", (4, 4), color=(255, 0, 0)).save(path)


def test_extract_text_file(tmp_path: Path):
    f = tmp_path / "note.txt"
    f.write_text("ciao mondo", encoding="utf-8")
    content, error = extract_content(f)
    assert content == "ciao mondo"
    assert error is None


def test_extract_unsupported_extension(tmp_path: Path):
    f = tmp_path / "image.bin"
    f.write_bytes(b"\x00\x01\x02")
    content, error = extract_content(f)
    assert content is None
    assert error is not None


def test_extract_file_metadata(tmp_path: Path):
    f = tmp_path / "doc.md"
    f.write_text("# Titolo\ncontenuto", encoding="utf-8")
    extracted = extract_file(f)
    assert extracted.filename == "doc.md"
    assert extracted.extension == ".md"
    assert extracted.content_hash
    assert extracted.content == "# Titolo\ncontenuto"


def test_iter_files_skips_hidden(tmp_path: Path):
    (tmp_path / "visible.txt").write_text("a", encoding="utf-8")
    hidden_dir = tmp_path / ".hidden"
    hidden_dir.mkdir()
    (hidden_dir / "secret.txt").write_text("b", encoding="utf-8")

    found = list(iter_files(tmp_path))
    assert len(found) == 1
    assert found[0].name == "visible.txt"


def test_iter_files_skips_known_system_folders(tmp_path: Path):
    (tmp_path / "visible.txt").write_text("a", encoding="utf-8")
    for name in ("Program Files", "$Recycle.Bin", "System Volume Information", "__pycache__"):
        d = tmp_path / name
        d.mkdir()
        (d / "junk.txt").write_text("b", encoding="utf-8")

    found = list(iter_files(tmp_path))
    assert len(found) == 1
    assert found[0].name == "visible.txt"


def test_iter_files_can_keep_system_folders_when_disabled(tmp_path: Path):
    (tmp_path / "visible.txt").write_text("a", encoding="utf-8")
    d = tmp_path / "Program Files"
    d.mkdir()
    (d / "junk.txt").write_text("b", encoding="utf-8")

    found = {p.name for p in iter_files(tmp_path, skip_system=False)}
    assert found == {"visible.txt", "junk.txt"}


def test_iter_files_skips_windows_system_attribute(tmp_path: Path, monkeypatch):
    visible = tmp_path / "visible.txt"
    visible.write_text("a", encoding="utf-8")
    hidden = tmp_path / "desktop.ini"
    hidden.write_text("b", encoding="utf-8")

    monkeypatch.setattr(extractor.sys, "platform", "win32")

    original_stat = Path.stat

    def fake_stat(self, *args, **kwargs):
        result = original_stat(self, *args, **kwargs)
        if self.name == "desktop.ini":
            class _Attrs:
                st_file_attributes = extractor._FILE_ATTRIBUTE_SYSTEM
            return _Attrs()
        return result

    monkeypatch.setattr(Path, "stat", fake_stat)

    found = {p.name for p in iter_files(tmp_path)}
    assert found == {"visible.txt"}


def test_windows_line_endings_are_normalized(tmp_path):
    f = tmp_path / "windows.txt"
    f.write_bytes(b"prima\r\nseconda\rterza\n")
    content, error = extract_content(f)
    assert content == "prima\nseconda\nterza\n"
    assert error is None


def test_image_without_analyze_images_is_unsupported(tmp_path):
    f = tmp_path / "foto.png"
    _make_png(f)
    content, error = extract_content(f)
    assert content is None
    assert "non supportato" in error


def test_image_combines_ocr_and_subject_labels(tmp_path, monkeypatch):
    f = tmp_path / "foto.jpg"
    _make_png(f)

    class FakeReader:
        def readtext(self, path, detail=0):
            return ["fattura", "numero", "123"]

    monkeypatch.setattr(extractor, "_get_ocr_reader", lambda: FakeReader())
    monkeypatch.setattr(extractor, "_get_image_classifier", lambda: lambda path, top_k=3: ["cane", "gatto"])

    content, error = extract_content(f, analyze_images=True)
    assert error is None
    assert "fattura numero 123" in content
    assert "[soggetto: cane, gatto]" in content


def test_image_subject_labels_are_translated_to_italian(tmp_path, monkeypatch):
    f = tmp_path / "foto.png"
    _make_png(f)

    class FakeReader:
        def readtext(self, path, detail=0):
            return []

    monkeypatch.setattr(extractor, "_get_ocr_reader", lambda: FakeReader())
    # Etichette come restituite davvero dal modello (inglese, da ImageNet).
    monkeypatch.setattr(extractor, "_get_image_classifier",
                         lambda: lambda path, top_k=3: ["golden retriever", "laptop", "espresso"])

    content, error = extract_content(f, analyze_images=True)
    assert error is None
    assert "[soggetto: golden retriever, computer portatile, caffè espresso]" in content


def test_image_content_includes_exif_tag(tmp_path, monkeypatch):
    from PIL import Image

    f = tmp_path / "foto.jpg"
    exif = Image.Exif()
    exif[271] = "Canon"  # Make
    exif[272] = "EOS R5"  # Model
    exif[36867] = "2024:05:18 12:30:22"  # DateTimeOriginal
    Image.new("RGB", (8, 8)).save(f, format="JPEG", exif=exif.tobytes())

    class FakeReader:
        def readtext(self, path, detail=0):
            return []

    monkeypatch.setattr(extractor, "_get_ocr_reader", lambda: FakeReader())
    monkeypatch.setattr(extractor, "_get_image_classifier", lambda: lambda path, top_k=3: [])

    content, error = extract_content(f, analyze_images=True)
    assert error is None
    assert content == "[exif: anno-2024, fotocamera: Canon EOS R5, senza-gps]"


def test_image_content_includes_llm_description_when_enabled(tmp_path, monkeypatch):
    from file_classifier import llm_vision

    f = tmp_path / "foto.png"
    _make_png(f)

    monkeypatch.setattr(extractor, "_get_ocr_reader", lambda: type("R", (), {"readtext": lambda self, p, detail=0: []})())
    monkeypatch.setattr(extractor, "_get_image_classifier", lambda: lambda path, top_k=3: [])
    monkeypatch.setattr(llm_vision, "classify_image", lambda path, model=None: {
        "categoria": "FAMIGLIA", "sottocategoria": "", "descrizione": "Foto di famiglia al parco",
        "parole_chiave": ["famiglia", "parco"], "confidenza": 80, "errore": "",
    })

    content, error = extract_content(f, analyze_images=True, describe_images=True)
    assert error is None
    assert "Foto di famiglia al parco" in content
    assert "categoria IA: FAMIGLIA" in content


def test_image_content_skips_llm_description_when_disabled(tmp_path, monkeypatch):
    from file_classifier import llm_vision

    f = tmp_path / "foto.png"
    _make_png(f)

    monkeypatch.setattr(extractor, "_get_ocr_reader", lambda: type("R", (), {"readtext": lambda self, p, detail=0: []})())
    monkeypatch.setattr(extractor, "_get_image_classifier", lambda: lambda path, top_k=3: [])

    chiamato = []
    monkeypatch.setattr(llm_vision, "classify_image", lambda path: chiamato.append(path) or {})

    content, error = extract_content(f, analyze_images=True, describe_images=False)
    assert error is None
    assert chiamato == []  # describe_images=False: l'IA locale non va nemmeno interpellata


def test_image_content_survives_llm_failure(tmp_path, monkeypatch):
    from file_classifier import llm_vision

    f = tmp_path / "foto.png"
    _make_png(f)

    monkeypatch.setattr(extractor, "_get_ocr_reader", lambda: type("R", (), {"readtext": lambda self, p, detail=0: ["testo"]})())
    monkeypatch.setattr(extractor, "_get_image_classifier", lambda: lambda path, top_k=3: [])

    def fallisce(path):
        raise OSError("server IA locale non raggiungibile")

    monkeypatch.setattr(llm_vision, "classify_image", fallisce)

    content, error = extract_content(f, analyze_images=True, describe_images=True)
    # Il fallimento della sola IA locale non deve far perdere OCR/EXIF già raccolti.
    assert error is None
    assert content.startswith("testo\n")


def test_image_ocr_only_when_no_labels(tmp_path, monkeypatch):
    f = tmp_path / "foto.png"
    _make_png(f)

    class FakeReader:
        def readtext(self, path, detail=0):
            return ["testo trovato"]

    monkeypatch.setattr(extractor, "_get_ocr_reader", lambda: FakeReader())
    monkeypatch.setattr(extractor, "_get_image_classifier", lambda: lambda path, top_k=3: [])

    content, error = extract_content(f, analyze_images=True)
    assert error is None
    assert content.startswith("testo trovato\n")  # seguito dal tag EXIF, sempre presente


def test_image_labels_only_when_no_ocr_text(tmp_path, monkeypatch):
    f = tmp_path / "foto.png"
    _make_png(f)

    class FakeReader:
        def readtext(self, path, detail=0):
            return []

    monkeypatch.setattr(extractor, "_get_ocr_reader", lambda: FakeReader())
    monkeypatch.setattr(extractor, "_get_image_classifier", lambda: lambda path, top_k=3: ["montagna"])

    content, error = extract_content(f, analyze_images=True)
    assert error is None
    assert content.startswith("[soggetto: montagna]\n")  # seguito dal tag EXIF, sempre presente


def test_image_ocr_runtime_error_is_non_fatal(tmp_path, monkeypatch):
    f = tmp_path / "foto.png"
    _make_png(f)

    class FailingReader:
        def readtext(self, path, detail=0):
            raise RuntimeError("immagine corrotta")

    monkeypatch.setattr(extractor, "_get_ocr_reader", lambda: FailingReader())
    monkeypatch.setattr(extractor, "_get_image_classifier", lambda: lambda path, top_k=3: ["montagna"])

    content, error = extract_content(f, analyze_images=True)
    assert error is None
    assert content.startswith("[soggetto: montagna]\n")  # seguito dal tag EXIF, sempre presente


def test_image_classifier_runtime_error_is_non_fatal(tmp_path, monkeypatch):
    f = tmp_path / "foto.png"
    _make_png(f)

    class FakeReader:
        def readtext(self, path, detail=0):
            return ["testo"]

    def failing_predict(path, top_k=3):
        raise RuntimeError("modello non disponibile")

    monkeypatch.setattr(extractor, "_get_ocr_reader", lambda: FakeReader())
    monkeypatch.setattr(extractor, "_get_image_classifier", lambda: failing_predict)

    content, error = extract_content(f, analyze_images=True)
    assert error is None
    assert content.startswith("testo\n")  # seguito dal tag EXIF, sempre presente


def test_image_missing_ocr_library_does_not_block_exif(tmp_path, monkeypatch):
    f = tmp_path / "foto.png"
    _make_png(f)

    def missing_ocr():
        raise ImportError("no module named easyocr")

    monkeypatch.setattr(extractor, "_get_ocr_reader", missing_ocr)
    monkeypatch.setattr(extractor, "_get_image_classifier", lambda: lambda path, top_k=3: [])

    # Manca l'OCR (libreria facoltativa), ma EXIF non dipende da quella
    # libreria: l'immagine non deve risultare "solo metadati".
    content, error = extract_content(f, analyze_images=True)
    assert error is None
    assert "[exif:" in content


def test_image_missing_classifier_library_does_not_block_exif(tmp_path, monkeypatch):
    f = tmp_path / "foto.png"
    _make_png(f)

    class FakeReader:
        def readtext(self, path, detail=0):
            return []

    def missing_classifier():
        raise ImportError("no module named torchvision")

    monkeypatch.setattr(extractor, "_get_ocr_reader", lambda: FakeReader())
    monkeypatch.setattr(extractor, "_get_image_classifier", missing_classifier)

    content, error = extract_content(f, analyze_images=True)
    assert error is None
    assert "[exif:" in content


def test_image_missing_pillow_surfaces_friendly_error(tmp_path, monkeypatch):
    f = tmp_path / "foto.png"
    _make_png(f)

    monkeypatch.setitem(sys.modules, "PIL", None)

    content, error = extract_content(f, analyze_images=True)
    assert content is None
    assert "immagini" in error


def test_ocr_support_available_false_when_library_missing(monkeypatch):
    import importlib.util
    monkeypatch.setattr(importlib.util, "find_spec", lambda name: None)
    assert extractor.ocr_support_available() is False


def test_subject_recognition_available_true_when_library_present(monkeypatch):
    import importlib.util
    monkeypatch.setattr(importlib.util, "find_spec", lambda name: object())
    assert extractor.subject_recognition_available() is True


def test_document_text_content_includes_llm_classification_when_enabled(tmp_path, monkeypatch):
    from file_classifier import llm_vision

    f = tmp_path / "bolletta.txt"
    f.write_text("Bolletta luce e gas, importo da pagare 120 euro", encoding="utf-8")

    monkeypatch.setattr(llm_vision, "classify_document_text", lambda text, model=None: {
        "categoria": "RICEVUTE_FATTURE", "sottocategoria": "bolletta", "descrizione": "Bolletta luce e gas",
        "parole_chiave": ["bolletta", "luce", "gas"], "confidenza": 90, "errore": "",
    })

    content, error = extract_content(f, describe_documents=True)
    assert error is None
    assert "Bolletta luce e gas" in content
    assert "categoria IA: RICEVUTE_FATTURE" in content


def test_document_text_content_skips_llm_classification_when_disabled(tmp_path, monkeypatch):
    from file_classifier import llm_vision

    f = tmp_path / "bolletta.txt"
    f.write_text("Bolletta luce e gas, importo da pagare 120 euro", encoding="utf-8")

    called = []
    monkeypatch.setattr(llm_vision, "classify_document_text", lambda text, model=None: called.append(1) or {})

    content, error = extract_content(f, describe_documents=False)
    assert error is None
    assert "categoria IA" not in content
    assert not called


def test_document_content_survives_llm_failure(tmp_path, monkeypatch):
    from file_classifier import llm_vision

    f = tmp_path / "nota.txt"
    f.write_text("una nota qualsiasi", encoding="utf-8")

    def boom(text, model=None):
        raise RuntimeError("server non raggiungibile")

    monkeypatch.setattr(llm_vision, "classify_document_text", boom)

    content, error = extract_content(f, describe_documents=True)
    assert error is None
    assert content == "una nota qualsiasi"


def test_document_classification_skipped_for_non_document_extension(tmp_path, monkeypatch):
    from file_classifier import llm_vision

    f = tmp_path / "script.py"
    f.write_text("print('ciao')", encoding="utf-8")

    called = []
    monkeypatch.setattr(llm_vision, "classify_document_text", lambda text, model=None: called.append(1) or {})

    content, error = extract_content(f, describe_documents=True)
    assert error is None
    assert content == "print('ciao')"
    assert not called


def test_document_classification_passes_model_through(tmp_path, monkeypatch):
    from file_classifier import llm_vision

    f = tmp_path / "contratto.txt"
    f.write_text("Contratto di locazione tra le parti", encoding="utf-8")

    ricevuto = {}

    def fake_classify(text, model=None):
        ricevuto["model"] = model
        return {"categoria": "CONTRATTI", "sottocategoria": "", "descrizione": "Contratto",
                "parole_chiave": [], "confidenza": 70, "errore": ""}

    monkeypatch.setattr(llm_vision, "classify_document_text", fake_classify)

    extract_content(f, describe_documents=True, ia_model_documenti="qwen3:4b")
    assert ricevuto["model"] == "qwen3:4b"


def _make_pptx(path: Path) -> None:
    from pptx import Presentation
    from pptx.util import Inches

    presentation = Presentation()
    slide = presentation.slides.add_slide(presentation.slide_layouts[5])
    textbox = slide.shapes.add_textbox(Inches(1), Inches(1), Inches(4), Inches(2))
    textbox.text_frame.text = "Bilancio annuale 2024"
    presentation.save(str(path))


def test_extract_pptx_file(tmp_path: Path):
    f = tmp_path / "bilancio.pptx"
    _make_pptx(f)

    content, error = extract_content(f)
    assert error is None
    assert "Bilancio annuale 2024" in content


def test_pptx_missing_library_surfaces_friendly_error(tmp_path, monkeypatch):
    f = tmp_path / "bilancio.pptx"
    _make_pptx(f)

    monkeypatch.setitem(sys.modules, "pptx", None)

    content, error = extract_content(f)
    assert content is None
    assert "pptx" in error.lower() or "PPTX" in error


def test_document_text_content_includes_llm_classification_for_pptx(tmp_path, monkeypatch):
    from file_classifier import llm_vision

    f = tmp_path / "bilancio.pptx"
    _make_pptx(f)

    monkeypatch.setattr(llm_vision, "classify_document_text", lambda text, model=None: {
        "categoria": "LAVORO", "sottocategoria": "bilancio", "descrizione": "Bilancio annuale",
        "parole_chiave": ["bilancio", "2024"], "confidenza": 75, "errore": "",
    })

    content, error = extract_content(f, describe_documents=True)
    assert error is None
    assert "Bilancio annuale" in content
    assert "categoria IA: LAVORO" in content


def _make_odt(path: Path, text: str = "Bilancio annuale 2024") -> None:
    import zipfile

    content_xml = f"""<?xml version="1.0" encoding="UTF-8"?>
<office:document-content xmlns:office="urn:oasis:names:tc:opendocument:xmlns:office:1.0"
                          xmlns:text="urn:oasis:names:tc:opendocument:xmlns:text:1.0">
  <office:body>
    <office:text>
      <text:p>{text}</text:p>
    </office:text>
  </office:body>
</office:document-content>
"""
    with zipfile.ZipFile(path, "w") as zf:
        zf.writestr("mimetype", "application/vnd.oasis.opendocument.text")
        zf.writestr("content.xml", content_xml)


def test_extract_odt_file(tmp_path: Path):
    f = tmp_path / "bilancio.odt"
    _make_odt(f)

    content, error = extract_content(f)
    assert error is None
    assert "Bilancio annuale 2024" in content


def test_extract_odt_invalid_zip_surfaces_friendly_error(tmp_path: Path):
    f = tmp_path / "rotto.odt"
    f.write_bytes(b"non e' uno zip valido")

    content, error = extract_content(f)
    assert content is None
    assert "OpenDocument" in error


def test_document_text_content_includes_llm_classification_for_odt(tmp_path, monkeypatch):
    from file_classifier import llm_vision

    f = tmp_path / "bilancio.odt"
    _make_odt(f)

    monkeypatch.setattr(llm_vision, "classify_document_text", lambda text, model=None: {
        "categoria": "LAVORO", "sottocategoria": "bilancio", "descrizione": "Bilancio annuale",
        "parole_chiave": ["bilancio", "2024"], "confidenza": 75, "errore": "",
    })

    content, error = extract_content(f, describe_documents=True)
    assert error is None
    assert "Bilancio annuale 2024" in content
    assert "categoria IA: LAVORO" in content
