from pathlib import Path

from PIL import Image

from file_classifier import exif_info


def _make_jpeg(path: Path, *, make="", model="", software="", datetime_original="",
                gps=False, size=(10, 10)) -> None:
    img = Image.new("RGB", size, color=(1, 2, 3))
    exif = Image.Exif()
    if make:
        exif[271] = make
    if model:
        exif[272] = model
    if software:
        exif[305] = software
    if datetime_original:
        exif[36867] = datetime_original  # DateTimeOriginal
    if gps:
        exif[34853] = {1: "N", 2: (45, 0, 0), 3: "E", 4: (9, 0, 0)}  # GPSInfo
    img.save(path, format="JPEG", exif=exif.tobytes())


def test_read_exif_with_full_metadata(tmp_path: Path):
    f = tmp_path / "foto.jpg"
    _make_jpeg(f, make="Canon", model="EOS R5", software="Lightroom",
               datetime_original="2024:05:18 12:30:22", gps=True, size=(20, 15))

    info = exif_info.read_exif(f)
    assert info["ha_exif"] is True
    assert info["data_scatto"] == "2024:05:18 12:30:22"
    assert info["anno"] == "2024"
    assert info["marca"] == "Canon"
    assert info["modello"] == "EOS R5"
    assert info["software"] == "Lightroom"
    assert info["gps_presente"] is True
    assert info["larghezza"] == 20
    assert info["altezza"] == 15
    assert info["errore"] == ""


def test_read_exif_without_any_exif(tmp_path: Path):
    f = tmp_path / "senza_exif.jpg"
    Image.new("RGB", (5, 5)).save(f, format="JPEG")

    info = exif_info.read_exif(f)
    assert info["ha_exif"] is False
    assert info["data_scatto"] == ""
    assert info["gps_presente"] is False


def test_read_exif_on_missing_file_reports_error(tmp_path: Path):
    info = exif_info.read_exif(tmp_path / "non_esiste.jpg")
    assert info["errore"] != ""
    assert info["ha_exif"] is False


def test_classify_flags_without_exif_or_gps(tmp_path: Path):
    f = tmp_path / "foto.jpg"
    info = exif_info.read_exif(f)  # file inesistente: comunque senza exif/gps
    flags = exif_info.classify_flags(f, info)
    assert "senza-exif" in flags
    assert "senza-data-scatto" in flags
    assert "senza-gps" in flags
    assert "probabile-screenshot" not in flags


def test_classify_flags_detects_screenshot_by_name(tmp_path: Path):
    f = tmp_path / "Screenshot_2024.png"
    info = {"ha_exif": False, "data_scatto": "", "software": "", "gps_presente": False}
    flags = exif_info.classify_flags(f, info)
    assert "probabile-screenshot" in flags
    assert "possibile-screenshot-o-immagine-web" not in flags  # già intercettato dal nome


def test_classify_flags_detects_png_without_exif_as_possible_screenshot(tmp_path: Path):
    f = tmp_path / "immagine.png"
    info = {"ha_exif": False, "data_scatto": "", "software": "", "gps_presente": False}
    flags = exif_info.classify_flags(f, info)
    assert "possibile-screenshot-o-immagine-web" in flags


def test_classify_flags_detects_social_software(tmp_path: Path):
    f = tmp_path / "foto.jpg"
    info = {"ha_exif": True, "data_scatto": "2024:01:01", "software": "WhatsApp", "gps_presente": False}
    flags = exif_info.classify_flags(f, info)
    assert "probabile-social" in flags


def test_format_tag_includes_year_camera_and_flags():
    info = {"anno": "2024", "marca": "Canon", "modello": "EOS R5"}
    tag = exif_info.format_tag(info, ["senza-gps"])
    assert tag == "[exif: anno-2024, fotocamera: Canon EOS R5, senza-gps]"


def test_format_tag_empty_when_nothing_significant():
    info = {"anno": "", "marca": "", "modello": ""}
    assert exif_info.format_tag(info, []) == ""
