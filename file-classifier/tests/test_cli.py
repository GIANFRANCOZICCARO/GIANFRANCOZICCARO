from pathlib import Path

from file_classifier import cli, opener
from file_classifier.db import FileDatabase
from file_classifier.paths import path_key


def _seed(db_path: Path, source: Path) -> int:
    with FileDatabase(db_path) as db:
        target = source / "fattura_gennaio.txt"
        target.write_text("fattura iva pagamento", encoding="utf-8")
        fid = db.upsert_file(
            filename=target.name, original_path=str(target), current_path=str(target),
            extension=".txt", size_bytes=target.stat().st_size, modified_at="t",
            content_hash="h1", content="fattura iva pagamento", extraction_error=None,
        )
        db.set_theme(fid, "fattura-iva", ["fattura", "iva"])
        return fid


def test_drives_command_runs(capsys, monkeypatch):
    from collections import namedtuple
    Partition = namedtuple("sdiskpart", ["device", "mountpoint", "fstype", "opts"])
    monkeypatch.setattr(
        "file_classifier.drives.psutil.disk_partitions",
        lambda all=False: [Partition("/dev/sda1", "/", "ext4", "rw")],
    )
    assert cli.main(["drives"]) == 0
    assert capsys.readouterr().out.strip() == "/"


def test_keywords_command(tmp_path, capsys):
    source = tmp_path / "source"
    source.mkdir()
    db_path = tmp_path / "db.sqlite"
    _seed(db_path, source)

    assert cli.main(["--db", str(db_path), "keywords"]) == 0
    out = capsys.readouterr().out
    assert "fattura: 1 file" in out
    assert "iva: 1 file" in out


def test_keywords_command_empty_db(tmp_path, capsys):
    db_path = tmp_path / "db.sqlite"
    FileDatabase(db_path).close()
    assert cli.main(["--db", str(db_path), "keywords"]) == 1


def test_find_command(tmp_path, capsys):
    source = tmp_path / "source"
    source.mkdir()
    db_path = tmp_path / "db.sqlite"
    _seed(db_path, source)

    assert cli.main(["--db", str(db_path), "find", "fattura"]) == 0
    out = capsys.readouterr().out
    assert "fattura_gennaio.txt" in out
    assert "tipo: .txt" in out
    assert "parole chiave: fattura, iva" in out
    assert "scritto il: t" in out


def test_find_command_no_match(tmp_path, capsys):
    source = tmp_path / "source"
    source.mkdir()
    db_path = tmp_path / "db.sqlite"
    _seed(db_path, source)

    assert cli.main(["--db", str(db_path), "find", "inesistente"]) == 0
    assert "Nessun file trovato" in capsys.readouterr().out


def test_open_command_default_app(tmp_path, capsys, monkeypatch):
    source = tmp_path / "source"
    source.mkdir()
    db_path = tmp_path / "db.sqlite"
    fid = _seed(db_path, source)

    calls = []
    monkeypatch.setattr(opener, "open_file", lambda path, program=None: calls.append((path, program)))

    assert cli.main(["--db", str(db_path), "open", str(fid)]) == 0
    assert calls == [(source / "fattura_gennaio.txt", None)]
    assert "Apertura di:" in capsys.readouterr().out


def test_open_command_with_program(tmp_path, monkeypatch):
    source = tmp_path / "source"
    source.mkdir()
    db_path = tmp_path / "db.sqlite"
    fid = _seed(db_path, source)

    calls = []
    monkeypatch.setattr(opener, "open_file", lambda path, program=None: calls.append((path, program)))

    assert cli.main(["--db", str(db_path), "open", str(fid), "--with", "notepad.exe"]) == 0
    assert calls == [(source / "fattura_gennaio.txt", "notepad.exe")]


def test_open_command_reveal(tmp_path, monkeypatch):
    source = tmp_path / "source"
    source.mkdir()
    db_path = tmp_path / "db.sqlite"
    fid = _seed(db_path, source)

    calls = []
    monkeypatch.setattr(opener, "reveal_in_file_manager", lambda path: calls.append(path))

    assert cli.main(["--db", str(db_path), "open", str(fid), "--reveal"]) == 0
    assert calls == [source / "fattura_gennaio.txt"]


def test_open_command_unknown_id(tmp_path, capsys):
    db_path = tmp_path / "db.sqlite"
    FileDatabase(db_path).close()

    assert cli.main(["--db", str(db_path), "open", "999"]) == 1
    assert "nessun file con id 999" in capsys.readouterr().err


def test_open_command_reports_open_error(tmp_path, capsys, monkeypatch):
    source = tmp_path / "source"
    source.mkdir()
    db_path = tmp_path / "db.sqlite"
    fid = _seed(db_path, source)

    def boom(path, program=None):
        raise opener.OpenError("programma non trovato")

    monkeypatch.setattr(opener, "open_file", boom)

    assert cli.main(["--db", str(db_path), "open", str(fid)]) == 1
    assert "programma non trovato" in capsys.readouterr().err


def test_cerca_interactive_opens_selected_file(tmp_path, monkeypatch, capsys):
    source = tmp_path / "source"
    source.mkdir()
    db_path = tmp_path / "db.sqlite"
    _seed(db_path, source)

    answers = iter(["fattura", "", "1", "a", ""])
    monkeypatch.setattr("builtins.input", lambda prompt="": next(answers))

    calls = []
    monkeypatch.setattr(opener, "open_file", lambda path, program=None: calls.append((path, program)))

    assert cli.main(["--db", str(db_path), "cerca"]) == 0
    assert calls == [(source / "fattura_gennaio.txt", None)]


def test_cerca_interactive_opens_with_program(tmp_path, monkeypatch):
    source = tmp_path / "source"
    source.mkdir()
    db_path = tmp_path / "db.sqlite"
    _seed(db_path, source)

    answers = iter(["fattura", "", "1", "c", "notepad.exe", ""])
    monkeypatch.setattr("builtins.input", lambda prompt="": next(answers))

    calls = []
    monkeypatch.setattr(opener, "open_file", lambda path, program=None: calls.append((path, program)))

    assert cli.main(["--db", str(db_path), "cerca"]) == 0
    assert calls == [(source / "fattura_gennaio.txt", "notepad.exe")]


def test_cerca_interactive_reveals_folder(tmp_path, monkeypatch):
    source = tmp_path / "source"
    source.mkdir()
    db_path = tmp_path / "db.sqlite"
    _seed(db_path, source)

    answers = iter(["fattura", "", "1", "d", ""])
    monkeypatch.setattr("builtins.input", lambda prompt="": next(answers))

    calls = []
    monkeypatch.setattr(opener, "reveal_in_file_manager", lambda path: calls.append(path))

    assert cli.main(["--db", str(db_path), "cerca"]) == 0
    assert calls == [source / "fattura_gennaio.txt"]


def test_cerca_interactive_no_results_then_quit(tmp_path, monkeypatch, capsys):
    source = tmp_path / "source"
    source.mkdir()
    db_path = tmp_path / "db.sqlite"
    _seed(db_path, source)

    answers = iter(["inesistente", "", ""])
    monkeypatch.setattr("builtins.input", lambda prompt="": next(answers))

    assert cli.main(["--db", str(db_path), "cerca"]) == 0
    assert "Nessun file trovato" in capsys.readouterr().out


def _seed_multi(db_path: Path, source: Path) -> None:
    with FileDatabase(db_path) as db:
        specs = [
            ("fattura_gennaio.txt", ["fattura", "iva"]),
            ("fattura_bozza.txt", ["fattura", "bozza"]),
            ("ricetta.txt", ["ricetta"]),
        ]
        for i, (name, keywords) in enumerate(specs):
            target = source / name
            target.write_text(" ".join(keywords), encoding="utf-8")
            fid = db.upsert_file(
                filename=target.name, original_path=str(target), current_path=str(target),
                extension=".txt", size_bytes=target.stat().st_size, modified_at="t",
                content_hash=f"h{i}", content=" ".join(keywords), extraction_error=None,
            )
            db.set_theme(fid, "tema", keywords)


def test_cerca_shows_available_keywords(tmp_path, monkeypatch, capsys):
    source = tmp_path / "source"
    source.mkdir()
    db_path = tmp_path / "db.sqlite"
    _seed_multi(db_path, source)

    answers = iter(["", ""])
    monkeypatch.setattr("builtins.input", lambda prompt="": next(answers))

    assert cli.main(["--db", str(db_path), "cerca"]) == 0
    out = capsys.readouterr().out
    assert "Parole chiave disponibili" in out
    assert "fattura: 2 file" in out
    assert "ricetta: 1 file" in out


def test_cerca_and_combination(tmp_path, monkeypatch, capsys):
    source = tmp_path / "source"
    source.mkdir()
    db_path = tmp_path / "db.sqlite"
    _seed_multi(db_path, source)

    # parola chiave 1 = fattura, operatore = a(nd), parola chiave 2 = bozza,
    # poi vuoto per cercare, vuoto per non scegliere file, vuoto per uscire.
    answers = iter(["fattura", "a", "bozza", "", "", ""])
    monkeypatch.setattr("builtins.input", lambda prompt="": next(answers))

    assert cli.main(["--db", str(db_path), "cerca"]) == 0
    out = capsys.readouterr().out
    assert "fattura_bozza.txt" in out
    assert "fattura_gennaio.txt" not in out
    assert "ricetta.txt" not in out


def test_cerca_not_combination(tmp_path, monkeypatch, capsys):
    source = tmp_path / "source"
    source.mkdir()
    db_path = tmp_path / "db.sqlite"
    _seed_multi(db_path, source)

    answers = iter(["fattura", "n", "bozza", "", "", ""])
    monkeypatch.setattr("builtins.input", lambda prompt="": next(answers))

    assert cli.main(["--db", str(db_path), "cerca"]) == 0
    out = capsys.readouterr().out
    assert "fattura_gennaio.txt" in out
    assert "fattura_bozza.txt" not in out


def test_cerca_or_combination(tmp_path, monkeypatch, capsys):
    source = tmp_path / "source"
    source.mkdir()
    db_path = tmp_path / "db.sqlite"
    _seed_multi(db_path, source)

    answers = iter(["iva", "o", "ricetta", "", "", ""])
    monkeypatch.setattr("builtins.input", lambda prompt="": next(answers))

    assert cli.main(["--db", str(db_path), "cerca"]) == 0
    out = capsys.readouterr().out
    assert "fattura_gennaio.txt" in out
    assert "ricetta.txt" in out
    assert "fattura_bozza.txt" not in out


def test_cerca_stops_at_four_terms(tmp_path, monkeypatch, capsys):
    source = tmp_path / "source"
    source.mkdir()
    db_path = tmp_path / "db.sqlite"
    _seed_multi(db_path, source)

    # 4 parole chiave (il massimo): dopo la quarta non deve chiedere un
    # altro operatore, deve passare direttamente alla ricerca.
    answers = iter(["fattura", "a", "iva", "o", "bozza", "n", "ricetta", "", ""])
    monkeypatch.setattr("builtins.input", lambda prompt="": next(answers))

    assert cli.main(["--db", str(db_path), "cerca"]) == 0


def test_cerca_rejects_invalid_operator_then_accepts(tmp_path, monkeypatch, capsys):
    source = tmp_path / "source"
    source.mkdir()
    db_path = tmp_path / "db.sqlite"
    _seed_multi(db_path, source)

    answers = iter(["fattura", "xor", "a", "bozza", "", "", ""])
    monkeypatch.setattr("builtins.input", lambda prompt="": next(answers))

    assert cli.main(["--db", str(db_path), "cerca"]) == 0
    out = capsys.readouterr().out
    assert "Operatore non valido" in out
    assert "fattura_bozza.txt" in out


def test_index_all_drives(tmp_path, monkeypatch, capsys):
    drive = tmp_path / "disco"
    drive.mkdir()
    (drive / "nota.txt").write_text("appunti", encoding="utf-8")
    db_path = tmp_path / "db.sqlite"

    monkeypatch.setattr("file_classifier.cli.list_drives", lambda: [str(drive)])

    assert cli.main(["--db", str(db_path), "index", "--all-drives"]) == 0
    with FileDatabase(db_path) as db:
        assert len(db.all_files()) == 1


def test_index_requires_directory_or_all_drives(capsys):
    assert cli.main(["--db", "x.db", "index"]) == 1
    assert "specificare una cartella" in capsys.readouterr().err


def test_index_solo_immagini_skips_non_image_files(tmp_path):
    source = tmp_path / "source"
    source.mkdir()
    (source / "nota.txt").write_text("appunti", encoding="utf-8")
    from PIL import Image
    Image.new("RGB", (4, 4)).save(source / "foto.png")
    db_path = tmp_path / "db.sqlite"

    assert cli.main(["--db", str(db_path), "index", str(source), "--solo-immagini"]) == 0
    with FileDatabase(db_path) as db:
        files = db.all_files()
        assert len(files) == 1
        assert files[0].filename == "foto.png"


def test_reindex_skips_unchanged_files(tmp_path, capsys):
    source = tmp_path / "source"
    source.mkdir()
    (source / "nota.txt").write_text("appunti", encoding="utf-8")
    db_path = tmp_path / "db.sqlite"

    assert cli.main(["--db", str(db_path), "index", str(source)]) == 0
    with FileDatabase(db_path) as db:
        first_indexed_at = db.all_files()[0].indexed_at

    capsys.readouterr()
    assert cli.main(["--db", str(db_path), "index", str(source)]) == 0
    out = capsys.readouterr().out
    assert "1 invariati" in out

    with FileDatabase(db_path) as db:
        record = db.all_files()[0]
        assert record.indexed_at == first_indexed_at


def test_reindex_reprocesses_modified_files(tmp_path, capsys):
    source = tmp_path / "source"
    source.mkdir()
    target = source / "nota.txt"
    target.write_text("appunti", encoding="utf-8")
    db_path = tmp_path / "db.sqlite"

    assert cli.main(["--db", str(db_path), "index", str(source)]) == 0
    with FileDatabase(db_path) as db:
        first_indexed_at = db.all_files()[0].indexed_at

    target.write_text("appunti modificati, più lunghi di prima", encoding="utf-8")
    capsys.readouterr()
    assert cli.main(["--db", str(db_path), "index", str(source)]) == 0
    out = capsys.readouterr().out
    assert "0 invariati" in out

    with FileDatabase(db_path) as db:
        record = db.all_files()[0]
        assert record.indexed_at != first_indexed_at
        assert record.content == "appunti modificati, più lunghi di prima"


def test_reindex_with_immagini_retries_previously_unanalyzed_image(tmp_path, capsys):
    source = tmp_path / "source"
    source.mkdir()
    from PIL import Image
    Image.new("RGB", (4, 4)).save(source / "foto.png")
    db_path = tmp_path / "db.sqlite"

    # Prima indicizzazione senza --immagini: l'immagine resta non analizzata.
    assert cli.main(["--db", str(db_path), "index", str(source)]) == 0
    with FileDatabase(db_path) as db:
        record = db.all_files()[0]
        assert record.content is None
        assert "tipo di file non supportato" in record.extraction_error
        first_indexed_at = record.indexed_at

    # Il file è invariato, ma ora si chiede l'analisi delle immagini: va
    # ritentato, non saltato come "invariato".
    capsys.readouterr()
    assert cli.main(["--db", str(db_path), "index", str(source), "--immagini"]) == 0
    out = capsys.readouterr().out
    assert "0 invariati" in out

    with FileDatabase(db_path) as db:
        record = db.all_files()[0]
        assert record.indexed_at != first_indexed_at
        # Nessuna libreria di OCR/riconoscimento installata in questo
        # ambiente: a conferma che è stato davvero ritentato (non
        # semplicemente saltato), il contenuto ora riflette almeno EXIF,
        # che non dipende da quelle librerie facoltative.
        assert record.extraction_error is None
        assert "[exif:" in record.content


def test_reindex_skips_unchanged_image_without_immagini_flag(tmp_path, capsys):
    source = tmp_path / "source"
    source.mkdir()
    from PIL import Image
    Image.new("RGB", (4, 4)).save(source / "foto.png")
    db_path = tmp_path / "db.sqlite"

    assert cli.main(["--db", str(db_path), "index", str(source)]) == 0
    with FileDatabase(db_path) as db:
        first_indexed_at = db.all_files()[0].indexed_at

    capsys.readouterr()
    assert cli.main(["--db", str(db_path), "index", str(source)]) == 0
    out = capsys.readouterr().out
    assert "1 invariati" in out

    with FileDatabase(db_path) as db:
        assert db.all_files()[0].indexed_at == first_indexed_at


def test_sync_requires_registered_roots(tmp_path, capsys):
    db_path = tmp_path / "db.sqlite"
    FileDatabase(db_path).close()

    assert cli.main(["--db", str(db_path), "sync"]) == 1
    assert "nessuna cartella" in capsys.readouterr().err.lower()


def test_sync_indexes_and_classifies_new_file(tmp_path, capsys):
    source = tmp_path / "source"
    source.mkdir()
    db_path = tmp_path / "db.sqlite"
    assert cli.main(["--db", str(db_path), "index", str(source)]) == 0

    (source / "ricetta.txt").write_text("ricetta torta cioccolato forno", encoding="utf-8")

    assert cli.main(["--db", str(db_path), "sync"]) == 0
    out = capsys.readouterr().out
    assert "nuovi/aggiornati: 1" in out
    assert "classificati: 1" in out

    with FileDatabase(db_path) as db:
        files = db.all_files()
        assert len(files) == 1
        assert files[0].theme


def test_sync_relocates_trashed_file(tmp_path, monkeypatch, capsys):
    source = tmp_path / "source"
    source.mkdir()
    db_path = tmp_path / "db.sqlite"
    target = source / "nota.txt"
    target.write_text("appunti importanti", encoding="utf-8")
    assert cli.main(["--db", str(db_path), "index", str(source)]) == 0
    with FileDatabase(db_path) as db:
        fid = db.all_files()[0].id
        db.set_theme(fid, "appunti", ["appunti"])

    trash_dir = tmp_path / "cestino"
    trash_dir.mkdir()
    renamed = trash_dir / "$R1.txt"
    renamed.write_text("appunti importanti", encoding="utf-8")
    target.unlink()

    monkeypatch.setattr("file_classifier.cli.trash_candidate_dirs", lambda roots: [trash_dir])

    assert cli.main(["--db", str(db_path), "sync"]) == 0
    assert "cestinati: 1" in capsys.readouterr().out

    with FileDatabase(db_path) as db:
        record = db.get_file(fid)
        assert record.status == "trashed"
        assert path_key(record.current_path) == path_key(renamed)
        assert record.theme == "appunti"


def test_sync_deletes_file_not_found_anywhere(tmp_path, monkeypatch, capsys):
    source = tmp_path / "source"
    source.mkdir()
    db_path = tmp_path / "db.sqlite"
    target = source / "nota.txt"
    target.write_text("appunti da cancellare", encoding="utf-8")
    assert cli.main(["--db", str(db_path), "index", str(source)]) == 0
    with FileDatabase(db_path) as db:
        fid = db.all_files()[0].id

    target.unlink()
    monkeypatch.setattr("file_classifier.cli.trash_candidate_dirs", lambda roots: [])

    assert cli.main(["--db", str(db_path), "sync"]) == 0
    assert "cancellati: 1" in capsys.readouterr().out

    with FileDatabase(db_path) as db:
        assert db.get_file(fid) is None


def test_sync_loop_runs_once_then_stops_on_interrupt(tmp_path, monkeypatch, capsys):
    source = tmp_path / "source"
    source.mkdir()
    db_path = tmp_path / "db.sqlite"
    assert cli.main(["--db", str(db_path), "index", str(source)]) == 0

    sleep_calls = []

    def fake_sleep(seconds):
        sleep_calls.append(seconds)
        raise KeyboardInterrupt

    monkeypatch.setattr("file_classifier.cli.time.sleep", fake_sleep)

    assert cli.main(["--db", str(db_path), "sync", "--loop", "--interval", "2"]) == 0
    assert sleep_calls == [2 * 3600]
    assert "interrotta" in capsys.readouterr().out.lower()


def test_sync_shutdown_when_done_incompatible_with_loop(tmp_path, capsys):
    db_path = tmp_path / "db.sqlite"
    FileDatabase(db_path).close()

    assert cli.main(["--db", str(db_path), "sync", "--loop", "--shutdown-when-done"]) == 1
    assert "non è compatibile" in capsys.readouterr().err.lower()


def test_sync_block_shutdown_wraps_run_in_guard(tmp_path, monkeypatch, capsys):
    source = tmp_path / "source"
    source.mkdir()
    db_path = tmp_path / "db.sqlite"
    assert cli.main(["--db", str(db_path), "index", str(source)]) == 0

    from file_classifier import shutdown_guard
    calls = []

    class FakeGuard:
        def __enter__(self):
            calls.append("enter")
            return self

        def __exit__(self, *exc_info):
            calls.append("exit")
            return False

    monkeypatch.setattr(shutdown_guard, "ShutdownGuard", lambda reason: FakeGuard())
    monkeypatch.setattr(shutdown_guard, "IS_WINDOWS", True)

    assert cli.main(["--db", str(db_path), "sync", "--block-shutdown"]) == 0
    assert calls == ["enter", "exit"]
    assert "bloccato" in capsys.readouterr().out.lower()


def test_sync_shutdown_when_done_requests_shutdown_after_completion(tmp_path, monkeypatch, capsys):
    source = tmp_path / "source"
    source.mkdir()
    db_path = tmp_path / "db.sqlite"
    assert cli.main(["--db", str(db_path), "index", str(source)]) == 0

    from file_classifier import shutdown_guard

    class FakeGuard:
        def __enter__(self):
            return self

        def __exit__(self, *exc_info):
            return False

    monkeypatch.setattr(shutdown_guard, "ShutdownGuard", lambda reason: FakeGuard())
    monkeypatch.setattr(shutdown_guard, "IS_WINDOWS", True)
    shutdown_calls = []
    monkeypatch.setattr(shutdown_guard, "request_shutdown", lambda delay_seconds: shutdown_calls.append(delay_seconds))

    assert cli.main(["--db", str(db_path), "sync", "--shutdown-when-done", "--shutdown-delay", "45"]) == 0
    assert shutdown_calls == [45]
    out = capsys.readouterr().out.lower()
    assert "verrà spento automaticamente" in out
    assert "si spegnerà tra 45 secondi" in out


def test_sync_without_shutdown_flags_does_not_touch_guard_or_shutdown(tmp_path, monkeypatch):
    source = tmp_path / "source"
    source.mkdir()
    db_path = tmp_path / "db.sqlite"
    assert cli.main(["--db", str(db_path), "index", str(source)]) == 0

    from file_classifier import shutdown_guard

    def fail(*args, **kwargs):
        raise AssertionError("non doveva essere chiamato")

    monkeypatch.setattr(shutdown_guard, "ShutdownGuard", fail)
    monkeypatch.setattr(shutdown_guard, "request_shutdown", fail)

    assert cli.main(["--db", str(db_path), "sync"]) == 0


def test_index_roots_progress_callback_reports_index_phase(tmp_path):
    source = tmp_path / "source"
    source.mkdir()
    (source / "a.txt").write_text("a", encoding="utf-8")
    (source / "b.txt").write_text("b", encoding="utf-8")
    db_path = tmp_path / "db.sqlite"

    calls = []
    with FileDatabase(db_path) as db:
        cli._index_roots(db, [source], str(db_path), progress_callback=lambda phase, info: calls.append((phase, info)))

    assert calls, "il callback deve essere richiamato almeno una volta"
    assert all(phase == "index" for phase, _ in calls)
    events = [info["event"] for _, info in calls]
    assert events[0] == "start"
    assert events[-1] == "complete"
    assert events.count("indexed") == 2


def test_sync_once_progress_callback_reports_missing_phase(tmp_path):
    source = tmp_path / "source"
    source.mkdir()
    db_path = tmp_path / "db.sqlite"
    _seed(db_path, source)
    # il file creato da _seed esiste ancora: lo cancelliamo per farlo
    # risultare "non più presente" e scattare la fase 'missing'.
    (source / "fattura_gennaio.txt").unlink()

    calls = []
    with FileDatabase(db_path) as db:
        cli._sync_once(db, [source], str(db_path), None,
                        progress_callback=lambda phase, info: calls.append((phase, info)))

    missing_calls = [info for phase, info in calls if phase == "missing"]
    assert missing_calls == [{"current": 1, "total": 1}]


def test_index_roots_progress_callback_reports_is_new_and_file_id(tmp_path):
    source = tmp_path / "source"
    source.mkdir()
    (source / "a.txt").write_text("a", encoding="utf-8")
    db_path = tmp_path / "db.sqlite"

    calls = []
    with FileDatabase(db_path) as db:
        cli._index_roots(db, [source], str(db_path), progress_callback=lambda phase, info: calls.append(info))
        all_ids = [r.id for r in db.all_files()]

    indexed = [info for info in calls if info["event"] == "indexed"]
    assert len(indexed) == 1
    assert indexed[0]["is_new"] is True
    assert indexed[0]["file_id"] == all_ids[0]

    # riaggiornando lo stesso file dopo averlo cambiato, non e' piu' "nuovo"
    (source / "a.txt").write_text("a cambiato", encoding="utf-8")
    calls.clear()
    with FileDatabase(db_path) as db:
        cli._index_roots(db, [source], str(db_path), progress_callback=lambda phase, info: calls.append(info))

    indexed = [info for info in calls if info["event"] == "indexed"]
    assert len(indexed) == 1
    assert indexed[0]["is_new"] is False


def test_index_roots_should_stop_halts_early_and_keeps_progress(tmp_path):
    source = tmp_path / "source"
    source.mkdir()
    (source / "a.txt").write_text("a", encoding="utf-8")
    (source / "b.txt").write_text("b", encoding="utf-8")
    (source / "c.txt").write_text("c", encoding="utf-8")
    db_path = tmp_path / "db.sqlite"

    processed = []

    def should_stop():
        return len(processed) >= 1

    def callback(phase, info):
        if info["event"] == "indexed":
            processed.append(info["path"])

    with FileDatabase(db_path) as db:
        count, _, _, _ = cli._index_roots(db, [source], str(db_path),
                                            progress_callback=callback, should_stop=should_stop)
        assert count == 1
        assert len(db.all_files()) == 1

    # rilanciando senza fermarsi, completa gli altri due senza rifare il primo
    with FileDatabase(db_path) as db:
        count, _, _, unchanged = cli._index_roots(db, [source], str(db_path))
        assert count == 2
        assert unchanged == 1
        assert len(db.all_files()) == 3


def test_sync_once_should_stop_skips_classification_and_missing_check(tmp_path):
    source = tmp_path / "source"
    source.mkdir()
    (source / "a.txt").write_text("a", encoding="utf-8")
    db_path = tmp_path / "db.sqlite"

    with FileDatabase(db_path) as db:
        cli._sync_once(db, [source], str(db_path), None, should_stop=lambda: True)
        # should_stop e' sempre vero: _index_roots si ferma all'istante,
        # quindi nessun file viene classificato ne' indicizzato.
        assert db.all_files() == []


def _make_image_with_fake_ocr(monkeypatch, source: Path, *, labels=None) -> None:
    """Crea un'immagine di test e azzera OCR/riconoscimento soggetto (librerie
    non installate in questo ambiente di test), così l'estrazione prosegue
    fino a EXIF/IA locale invece di fallire subito per libreria mancante."""
    from file_classifier import extractor
    from PIL import Image

    Image.new("RGB", (4, 4)).save(source / "foto.png")

    class FakeReader:
        def readtext(self, path, detail=0):
            return []

    monkeypatch.setattr(extractor, "_get_ocr_reader", lambda: FakeReader())
    monkeypatch.setattr(extractor, "_get_image_classifier", lambda: lambda path, top_k=3: labels or [])


def test_index_descrivi_immagini_without_server_falls_back_gracefully(tmp_path, capsys, monkeypatch):
    from file_classifier import llm_vision

    source = tmp_path / "source"
    source.mkdir()
    _make_image_with_fake_ocr(monkeypatch, source)
    monkeypatch.setattr(llm_vision, "is_available", lambda: False)
    db_path = tmp_path / "db.sqlite"

    assert cli.main(["--db", str(db_path), "index", str(source), "--descrivi-immagini"]) == 0
    err = capsys.readouterr().err
    assert "nessun server IA locale raggiungibile" in err

    with FileDatabase(db_path) as db:
        record = db.all_files()[0]
        # --descrivi-immagini implica comunque --immagini: l'EXIF resta indicizzato.
        assert record.content is not None
        assert "[exif:" in record.content
        assert "categoria IA:" not in record.content


def test_index_descrivi_immagini_adds_llm_description_to_content(tmp_path, monkeypatch):
    from file_classifier import llm_vision

    source = tmp_path / "source"
    source.mkdir()
    _make_image_with_fake_ocr(monkeypatch, source)
    monkeypatch.setattr(llm_vision, "is_available", lambda: True)
    monkeypatch.setattr(llm_vision, "classify_image", lambda path, model=None: {
        "categoria": "NATURA_PAESAGGI", "sottocategoria": "", "descrizione": "Un paesaggio verde",
        "parole_chiave": ["natura", "verde"], "confidenza": 60, "errore": "",
    })
    db_path = tmp_path / "db.sqlite"

    assert cli.main(["--db", str(db_path), "index", str(source), "--descrivi-immagini"]) == 0

    with FileDatabase(db_path) as db:
        record = db.all_files()[0]
        assert "Un paesaggio verde" in record.content
        assert "categoria IA: NATURA_PAESAGGI" in record.content


def test_index_modello_ia_is_passed_through_to_classify_image(tmp_path, monkeypatch):
    from file_classifier import llm_vision

    source = tmp_path / "source"
    source.mkdir()
    _make_image_with_fake_ocr(monkeypatch, source)
    monkeypatch.setattr(llm_vision, "find_server_for_model", lambda model: "ollama")

    modelli_usati = []

    def fake_classify(path, model=None):
        modelli_usati.append(model)
        return {"categoria": "MARE", "sottocategoria": "", "descrizione": "Mare", "parole_chiave": [], "confidenza": 50, "errore": ""}

    monkeypatch.setattr(llm_vision, "classify_image", fake_classify)
    db_path = tmp_path / "db.sqlite"

    assert cli.main(["--db", str(db_path), "index", str(source),
                      "--descrivi-immagini", "--modello-ia", "llava:7b-v1.6-mistral-q4_K_M"]) == 0

    assert modelli_usati == ["llava:7b-v1.6-mistral-q4_K_M"]


def test_index_modello_ia_not_found_skips_description(tmp_path, capsys, monkeypatch):
    from file_classifier import llm_vision

    source = tmp_path / "source"
    source.mkdir()
    _make_image_with_fake_ocr(monkeypatch, source)
    monkeypatch.setattr(llm_vision, "find_server_for_model", lambda model: None)
    db_path = tmp_path / "db.sqlite"

    assert cli.main(["--db", str(db_path), "index", str(source),
                      "--descrivi-immagini", "--modello-ia", "modello-fantasma"]) == 0
    err = capsys.readouterr().err
    assert "modello-fantasma" in err
    assert "non risulta tra i modelli disponibili" in err

    with FileDatabase(db_path) as db:
        record = db.all_files()[0]
        assert "categoria IA:" not in (record.content or "")


def test_resolve_describe_images_false_when_not_requested():
    assert cli._resolve_describe_images(False) == (False, None)


def test_resolve_describe_images_with_model_found(monkeypatch):
    from file_classifier import llm_vision
    monkeypatch.setattr(llm_vision, "find_server_for_model", lambda model: "ollama")

    assert cli._resolve_describe_images(True, "llava:13b") == (True, None)


def test_resolve_describe_images_with_model_not_found(monkeypatch):
    from file_classifier import llm_vision
    monkeypatch.setattr(llm_vision, "find_server_for_model", lambda model: None)

    attivo, avviso = cli._resolve_describe_images(True, "modello-inesistente")
    assert attivo is False
    assert "modello-inesistente" in avviso
    assert "verifica-ia" in avviso


def test_index_descrivi_documenti_adds_llm_classification_to_content(tmp_path, monkeypatch):
    from file_classifier import llm_vision

    source = tmp_path / "source"
    source.mkdir()
    (source / "bolletta.txt").write_text("Bolletta luce, importo 80 euro", encoding="utf-8")
    monkeypatch.setattr(llm_vision, "is_available", lambda: True)
    monkeypatch.setattr(llm_vision, "classify_document_text", lambda text, model=None: {
        "categoria": "RICEVUTE_FATTURE", "sottocategoria": "", "descrizione": "Bolletta della luce",
        "parole_chiave": ["bolletta", "luce"], "confidenza": 80, "errore": "",
    })
    db_path = tmp_path / "db.sqlite"

    assert cli.main(["--db", str(db_path), "index", str(source), "--descrivi-documenti"]) == 0

    with FileDatabase(db_path) as db:
        record = db.all_files()[0]
        assert "Bolletta della luce" in record.content
        assert "categoria IA: RICEVUTE_FATTURE" in record.content


def test_index_modello_ia_documenti_is_passed_through(tmp_path, monkeypatch):
    from file_classifier import llm_vision

    source = tmp_path / "source"
    source.mkdir()
    (source / "nota.txt").write_text("una nota qualsiasi", encoding="utf-8")
    monkeypatch.setattr(llm_vision, "find_server_for_model", lambda model: "ollama")

    modelli_usati = []

    def fake_classify(text, model=None):
        modelli_usati.append(model)
        return {"categoria": "ALTRO", "sottocategoria": "", "descrizione": "", "parole_chiave": [], "confidenza": 0, "errore": ""}

    monkeypatch.setattr(llm_vision, "classify_document_text", fake_classify)
    db_path = tmp_path / "db.sqlite"

    assert cli.main(["--db", str(db_path), "index", str(source),
                      "--descrivi-documenti", "--modello-ia-documenti", "qwen3:4b"]) == 0

    assert modelli_usati == ["qwen3:4b"]


def test_index_modello_ia_documenti_not_found_skips_classification(tmp_path, capsys, monkeypatch):
    from file_classifier import llm_vision

    source = tmp_path / "source"
    source.mkdir()
    (source / "nota.txt").write_text("una nota qualsiasi", encoding="utf-8")
    monkeypatch.setattr(llm_vision, "find_server_for_model", lambda model: None)
    db_path = tmp_path / "db.sqlite"

    assert cli.main(["--db", str(db_path), "index", str(source),
                      "--descrivi-documenti", "--modello-ia-documenti", "modello-fantasma"]) == 0
    err = capsys.readouterr().err
    assert "modello-fantasma" in err
    assert "non risulta tra i modelli disponibili" in err

    with FileDatabase(db_path) as db:
        record = db.all_files()[0]
        assert "categoria IA:" not in (record.content or "")


def test_reindex_with_descrivi_documenti_retries_previously_unclassified_document(tmp_path, monkeypatch):
    from file_classifier import llm_vision

    source = tmp_path / "source"
    source.mkdir()
    (source / "nota.txt").write_text("una nota qualsiasi", encoding="utf-8")
    db_path = tmp_path / "db.sqlite"

    assert cli.main(["--db", str(db_path), "index", str(source)]) == 0
    with FileDatabase(db_path) as db:
        record = db.all_files()[0]
        assert "categoria IA:" not in (record.content or "")

    monkeypatch.setattr(llm_vision, "is_available", lambda: True)
    monkeypatch.setattr(llm_vision, "classify_document_text", lambda text, model=None: {
        "categoria": "ALTRO", "sottocategoria": "", "descrizione": "Una nota", "parole_chiave": [],
        "confidenza": 30, "errore": "",
    })
    assert cli.main(["--db", str(db_path), "index", str(source), "--descrivi-documenti"]) == 0

    with FileDatabase(db_path) as db:
        record = db.all_files()[0]
        assert "categoria IA: ALTRO" in record.content


def test_resolve_describe_documents_false_when_not_requested():
    assert cli._resolve_describe_documents(False) == (False, None)


def test_resolve_describe_documents_with_model_found(monkeypatch):
    from file_classifier import llm_vision
    monkeypatch.setattr(llm_vision, "find_server_for_model", lambda model: "ollama")

    assert cli._resolve_describe_documents(True, "qwen3:4b") == (True, None)


def test_resolve_describe_documents_with_model_not_found(monkeypatch):
    from file_classifier import llm_vision
    monkeypatch.setattr(llm_vision, "find_server_for_model", lambda model: None)

    attivo, avviso = cli._resolve_describe_documents(True, "modello-inesistente")
    assert attivo is False
    assert "modello-inesistente" in avviso
    assert "verifica-ia" in avviso


def test_verifica_ia_prints_report(capsys, monkeypatch):
    from file_classifier import llm_vision

    monkeypatch.setattr(llm_vision, "list_available_models", lambda: [
        {"server": "ollama", "modello": "llava:13b", "vision": True, "fonte": "server"},
    ])

    assert cli.main(["verifica-ia"]) == 0
    out = capsys.readouterr().out
    assert "llava:13b" in out
    assert "SÌ, legge le immagini" in out


def test_index_warns_once_when_ocr_libraries_missing(tmp_path, capsys, monkeypatch):
    from file_classifier import extractor
    from PIL import Image

    source = tmp_path / "source"
    source.mkdir()
    Image.new("RGB", (4, 4)).save(source / "a.png")
    Image.new("RGB", (4, 4)).save(source / "b.png")
    db_path = tmp_path / "db.sqlite"

    monkeypatch.setattr(extractor, "ocr_support_available", lambda: False)
    monkeypatch.setattr(extractor, "subject_recognition_available", lambda: False)

    assert cli.main(["--db", str(db_path), "index", str(source), "--immagini"]) == 0
    err = capsys.readouterr().err
    # Un solo avviso per l'intera scansione, non uno per ciascuna delle due immagini.
    assert err.count("OCR e riconoscimento soggetto non disponibili") == 1


def test_index_no_ocr_warning_when_libraries_present(tmp_path, capsys, monkeypatch):
    from file_classifier import extractor
    from PIL import Image

    source = tmp_path / "source"
    source.mkdir()
    Image.new("RGB", (4, 4)).save(source / "a.png")
    db_path = tmp_path / "db.sqlite"

    monkeypatch.setattr(extractor, "ocr_support_available", lambda: True)
    monkeypatch.setattr(extractor, "subject_recognition_available", lambda: True)

    assert cli.main(["--db", str(db_path), "index", str(source), "--immagini"]) == 0
    err = capsys.readouterr().err
    assert "non disponibili" not in err
