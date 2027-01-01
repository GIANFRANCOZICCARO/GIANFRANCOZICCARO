import json
import urllib.error
from pathlib import Path

from PIL import Image

from file_classifier import llm_vision


def _make_jpeg(path: Path) -> None:
    Image.new("RGB", (8, 8), color=(10, 20, 30)).save(path, format="JPEG")


class _FakeResponse:
    def __init__(self, payload: dict):
        self._body = json.dumps(payload).encode("utf-8")

    def read(self):
        return self._body

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def test_detect_server_prefers_lmstudio(monkeypatch):
    def fake_urlopen(url_or_req, timeout=None):
        url = url_or_req if isinstance(url_or_req, str) else url_or_req.full_url
        if url == llm_vision.LMSTUDIO_MODELS_URL:
            return _FakeResponse({"data": [{"id": "llava-1.5"}]})
        raise urllib.error.URLError("non raggiungibile")

    monkeypatch.setattr(llm_vision.urllib.request, "urlopen", fake_urlopen)
    assert llm_vision.detect_server() == ("lmstudio", "llava-1.5")
    assert llm_vision.is_available() is True


def test_detect_server_falls_back_to_ollama(monkeypatch):
    def fake_urlopen(url_or_req, timeout=None):
        url = url_or_req if isinstance(url_or_req, str) else url_or_req.full_url
        if url == llm_vision.OLLAMA_TAGS_URL:
            return _FakeResponse({"models": [{"name": "llava:latest"}]})
        raise urllib.error.URLError("non raggiungibile")

    monkeypatch.setattr(llm_vision.urllib.request, "urlopen", fake_urlopen)
    assert llm_vision.detect_server() == ("ollama", "llava:latest")


def test_detect_server_returns_none_when_nothing_reachable(monkeypatch):
    def fake_urlopen(url_or_req, timeout=None):
        raise urllib.error.URLError("non raggiungibile")

    monkeypatch.setattr(llm_vision.urllib.request, "urlopen", fake_urlopen)
    assert llm_vision.detect_server() is None
    assert llm_vision.is_available() is False


def test_find_server_for_model(monkeypatch):
    monkeypatch.setattr(llm_vision, "_lmstudio_models", lambda: ["llava-1.5"])
    monkeypatch.setattr(llm_vision, "_ollama_models", lambda: ["mistral:7b", "llava:13b"])

    assert llm_vision.find_server_for_model("llava-1.5") == "lmstudio"
    assert llm_vision.find_server_for_model("llava:13b") == "ollama"
    assert llm_vision.find_server_for_model("modello-inesistente") is None


def test_all_model_names(monkeypatch):
    monkeypatch.setattr(llm_vision, "_lmstudio_models", lambda: ["llava-1.5"])
    monkeypatch.setattr(llm_vision, "_ollama_models", lambda: ["mistral:7b"])
    assert llm_vision.all_model_names() == ["llava-1.5", "mistral:7b"]


def test_classify_image_with_explicit_model_resolves_server(tmp_path, monkeypatch):
    f = tmp_path / "foto.jpg"
    _make_jpeg(f)

    monkeypatch.setattr(llm_vision, "find_server_for_model", lambda model: "ollama")
    monkeypatch.setattr(llm_vision, "_http_post_json",
                         lambda url, payload, timeout: {"response": '{"categoria": "MARE"}'})

    result = llm_vision.classify_image(f, model="llava:13b")
    assert result["categoria"] == "MARE"
    assert result["errore"] == ""


def test_classify_image_with_unknown_explicit_model_reports_error(tmp_path, monkeypatch):
    f = tmp_path / "foto.jpg"
    _make_jpeg(f)

    monkeypatch.setattr(llm_vision, "find_server_for_model", lambda model: None)

    result = llm_vision.classify_image(f, model="modello-inesistente")
    assert "modello-inesistente" in result["errore"]
    assert "non trovato" in result["errore"]


def test_classify_image_returns_error_when_no_server(tmp_path, monkeypatch):
    f = tmp_path / "foto.jpg"
    _make_jpeg(f)
    monkeypatch.setattr(llm_vision, "detect_server", lambda: None)

    result = llm_vision.classify_image(f)
    assert result["categoria"] == "DA_CONTROLLARE"
    assert "raggiungibile" in result["errore"]
    assert llm_vision.format_tag(result) == ""


def test_classify_image_parses_valid_lmstudio_response(tmp_path, monkeypatch):
    f = tmp_path / "foto.jpg"
    _make_jpeg(f)

    risposta_modello = json.dumps({
        "categoria": "mare", "sottocategoria": "spiaggia", "descrizione": "Foto al mare",
        "parole_chiave": ["mare", "spiaggia", "estate"], "confidenza": 90,
    })

    def fake_post(url, payload, timeout):
        assert url == llm_vision.LMSTUDIO_CHAT_URL
        assert payload["model"] == "llava-1.5"
        return {"choices": [{"message": {"content": risposta_modello}}]}

    monkeypatch.setattr(llm_vision, "_http_post_json", fake_post)

    result = llm_vision.classify_image(f, server="lmstudio", model="llava-1.5")
    assert result["categoria"] == "MARE"
    assert result["sottocategoria"] == "spiaggia"
    assert result["descrizione"] == "Foto al mare"
    assert result["parole_chiave"] == ["mare", "spiaggia", "estate"]
    assert result["confidenza"] == 90
    assert result["errore"] == ""

    tag = llm_vision.format_tag(result)
    assert "Foto al mare" in tag
    assert "categoria IA: MARE" in tag
    assert "parole chiave IA: mare, spiaggia, estate" in tag


def test_classify_image_handles_extra_text_around_json(tmp_path, monkeypatch):
    f = tmp_path / "foto.jpg"
    _make_jpeg(f)

    risposta_modello = 'Ecco il risultato:\n{"categoria": "CIBO", "confidenza": 70}\nFine.'

    monkeypatch.setattr(llm_vision, "_http_post_json",
                         lambda url, payload, timeout: {"response": risposta_modello})

    result = llm_vision.classify_image(f, server="ollama", model="llava")
    assert result["categoria"] == "CIBO"
    assert result["confidenza"] == 70


def test_classify_image_falls_back_to_da_controllare_for_unknown_category(tmp_path, monkeypatch):
    f = tmp_path / "foto.jpg"
    _make_jpeg(f)

    monkeypatch.setattr(llm_vision, "_http_post_json",
                         lambda url, payload, timeout: {"response": '{"categoria": "QUALCOSA_DI_STRANO"}'})

    result = llm_vision.classify_image(f, server="ollama", model="llava")
    assert result["categoria"] == "DA_CONTROLLARE"


def test_classify_image_reports_error_on_non_json_response(tmp_path, monkeypatch):
    f = tmp_path / "foto.jpg"
    _make_jpeg(f)

    monkeypatch.setattr(llm_vision, "_http_post_json",
                         lambda url, payload, timeout: {"response": "non è affatto un json"})

    result = llm_vision.classify_image(f, server="ollama", model="llava")
    assert result["errore"] != ""
    # Anche se non era JSON, il testo grezzo del modello viene comunque
    # tenuto come descrizione di ripiego, invece di perdere tutto.
    assert result["descrizione"] == "non è affatto un json"
    assert "non è affatto un json" in llm_vision.format_tag(result)


def test_classify_image_reports_error_on_network_failure(tmp_path, monkeypatch):
    f = tmp_path / "foto.jpg"
    _make_jpeg(f)

    def fake_post(url, payload, timeout):
        raise OSError("connessione rifiutata")

    monkeypatch.setattr(llm_vision, "_http_post_json", fake_post)

    result = llm_vision.classify_image(f, server="ollama", model="llava")
    assert "connessione rifiutata" in result["errore"]
    assert result["categoria"] == "DA_CONTROLLARE"


def test_name_suggests_vision_recognizes_known_families():
    assert llm_vision._name_suggests_vision("llava:13b") is True
    assert llm_vision._name_suggests_vision("qwen2-vl-7b") is True
    assert llm_vision._name_suggests_vision("llama3.2-vision:11b") is True
    assert llm_vision._name_suggests_vision("mistral:7b") is False
    assert llm_vision._name_suggests_vision("deepseek-coder") is False


def test_model_vision_status_uses_ollama_capabilities(monkeypatch):
    monkeypatch.setattr(llm_vision, "_http_post_json_safe",
                         lambda url, payload, timeout: {"capabilities": ["completion", "vision"]})

    vision, fonte = llm_vision.model_vision_status("ollama", "modello-qualsiasi")
    assert vision is True
    assert fonte == "server"


def test_model_vision_status_ollama_text_only(monkeypatch):
    monkeypatch.setattr(llm_vision, "_http_post_json_safe",
                         lambda url, payload, timeout: {"capabilities": ["completion"]})

    vision, fonte = llm_vision.model_vision_status("ollama", "mistral")
    assert vision is False
    assert fonte == "server"


def test_model_vision_status_falls_back_to_name_when_ollama_unreachable(monkeypatch):
    monkeypatch.setattr(llm_vision, "_http_post_json_safe", lambda url, payload, timeout: None)

    vision, fonte = llm_vision.model_vision_status("ollama", "llava:13b")
    assert vision is True
    assert fonte == "nome"


def test_model_vision_status_unknown_when_nothing_available(monkeypatch):
    monkeypatch.setattr(llm_vision, "_http_post_json_safe", lambda url, payload, timeout: None)

    vision, fonte = llm_vision.model_vision_status("ollama", "modello-sconosciuto")
    assert vision is None
    assert fonte == "sconosciuto"


def test_model_vision_status_uses_lmstudio_native_api(monkeypatch):
    monkeypatch.setattr(llm_vision, "_http_get_json", lambda url, timeout: {
        "data": [{"id": "llava-1.5", "type": "vlm"}, {"id": "phi-3-mini", "type": "llm"}],
    })

    assert llm_vision.model_vision_status("lmstudio", "llava-1.5") == (True, "server")
    assert llm_vision.model_vision_status("lmstudio", "phi-3-mini") == (False, "server")


def test_list_available_models_combines_both_servers(monkeypatch):
    monkeypatch.setattr(llm_vision, "_lmstudio_models", lambda: ["llava-1.5"])
    monkeypatch.setattr(llm_vision, "_ollama_models", lambda: ["mistral:7b"])
    monkeypatch.setattr(llm_vision, "model_vision_status", lambda server, model: (
        (True, "server") if model == "llava-1.5" else (False, "server")
    ))

    risultati = llm_vision.list_available_models()
    assert {"server": "lmstudio", "modello": "llava-1.5", "vision": True, "fonte": "server"} in risultati
    assert {"server": "ollama", "modello": "mistral:7b", "vision": False, "fonte": "server"} in risultati


def test_format_availability_report_no_server():
    report = llm_vision.format_availability_report([])
    assert "Nessun server IA locale raggiungibile" in report


def test_format_availability_report_lists_models_and_warns_if_none_see_images():
    models = [
        {"server": "ollama", "modello": "mistral:7b", "vision": False, "fonte": "server"},
    ]
    report = llm_vision.format_availability_report(models)
    assert "mistral:7b" in report
    assert "NO, solo testo" in report
    assert "Nessuno dei modelli trovati sembra leggere le immagini" in report


def test_format_availability_report_mentions_vision_model_without_warning():
    models = [
        {"server": "ollama", "modello": "llava:13b", "vision": True, "fonte": "server"},
    ]
    report = llm_vision.format_availability_report(models)
    assert "SÌ, legge le immagini" in report
    assert "Nessuno dei modelli trovati" not in report


def test_classify_document_text_returns_error_when_no_server(monkeypatch):
    monkeypatch.setattr(llm_vision, "detect_server", lambda: None)

    result = llm_vision.classify_document_text("un testo qualsiasi")
    assert result["categoria"] == "DA_CONTROLLARE"
    assert "raggiungibile" in result["errore"]


def test_classify_document_text_returns_error_for_empty_text(monkeypatch):
    monkeypatch.setattr(llm_vision, "detect_server", lambda: ("ollama", "qwen3:4b"))

    result = llm_vision.classify_document_text("   ")
    assert result["categoria"] == "DA_CONTROLLARE"
    assert "nessun testo" in result["errore"]


def test_classify_document_text_parses_valid_ollama_response(monkeypatch):
    risposta_modello = json.dumps({
        "categoria": "bancari", "sottocategoria": "estratto conto", "descrizione": "Estratto conto bancario",
        "parole_chiave": ["banca", "conto", "saldo"], "confidenza": 85,
    })

    def fake_post(url, payload, timeout):
        assert url == llm_vision.OLLAMA_GENERATE_URL
        assert payload["model"] == "qwen3:4b"
        assert "images" not in payload
        return {"response": risposta_modello}

    monkeypatch.setattr(llm_vision, "_http_post_json", fake_post)

    result = llm_vision.classify_document_text("estratto conto gennaio", server="ollama", model="qwen3:4b")
    assert result["categoria"] == "BANCARI"
    assert result["sottocategoria"] == "estratto conto"
    assert result["parole_chiave"] == ["banca", "conto", "saldo"]
    assert result["errore"] == ""


def test_classify_document_text_invalid_category_falls_back(monkeypatch):
    risposta_modello = json.dumps({"categoria": "NON_ESISTE", "confidenza": 10})
    monkeypatch.setattr(llm_vision, "_http_post_json",
                         lambda url, payload, timeout: {"response": risposta_modello})

    result = llm_vision.classify_document_text("testo", server="ollama", model="qwen3:4b")
    assert result["categoria"] == "DA_CONTROLLARE"


def test_classify_document_text_with_explicit_model_resolves_server(monkeypatch):
    monkeypatch.setattr(llm_vision, "find_server_for_model", lambda model: "lmstudio")
    monkeypatch.setattr(llm_vision, "_http_post_json",
                         lambda url, payload, timeout: {"choices": [{"message": {"content": '{"categoria": "LAVORO"}'}}]})

    result = llm_vision.classify_document_text("busta paga di dicembre", model="qwen-text")
    assert result["categoria"] == "LAVORO"


def test_classify_document_text_with_unknown_explicit_model_reports_error(monkeypatch):
    monkeypatch.setattr(llm_vision, "find_server_for_model", lambda model: None)

    result = llm_vision.classify_document_text("testo", model="modello-fantasma")
    assert "modello-fantasma" in result["errore"]
    assert "non trovato" in result["errore"]


def test_classify_document_text_truncates_long_text(monkeypatch):
    testo_lungo = "parola " * 5000
    catturato = {}

    def fake_post(url, payload, timeout):
        catturato["prompt"] = payload["prompt"]
        return {"response": '{"categoria": "ALTRO"}'}

    monkeypatch.setattr(llm_vision, "_http_post_json", fake_post)

    llm_vision.classify_document_text(testo_lungo, server="ollama", model="qwen3:4b")
    assert len(catturato["prompt"]) < len(testo_lungo)
