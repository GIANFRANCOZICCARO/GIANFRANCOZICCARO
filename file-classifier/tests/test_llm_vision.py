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
