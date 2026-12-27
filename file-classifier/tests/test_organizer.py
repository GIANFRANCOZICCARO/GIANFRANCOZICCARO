from pathlib import Path

from file_classifier import organizer
from file_classifier.db import FileDatabase
from file_classifier.paths import path_key
from file_classifier.organizer import build_plan, execute_plan


def _setup_db(tmp_path: Path, source_dir: Path) -> FileDatabase:
    db = FileDatabase(tmp_path / "test.db")
    for name, theme, content in [
        ("a.txt", "cucina", "ricetta"),
        ("b.txt", "cucina", "altra ricetta"),
        ("c.txt", "finanza", "fattura"),
    ]:
        path = source_dir / name
        path.write_text(content, encoding="utf-8")
        fid = db.upsert_file(
            filename=name, original_path=str(path), current_path=str(path),
            extension=".txt", size_bytes=path.stat().st_size, modified_at="t",
            content_hash="h", content=content, extraction_error=None,
        )
        db.set_theme(fid, theme, [theme])
    return db


def test_dry_run_does_not_touch_filesystem(tmp_path: Path):
    source_dir = tmp_path / "source"
    source_dir.mkdir()
    dest_dir = tmp_path / "dest"

    with _setup_db(tmp_path, source_dir) as db:
        plan = build_plan(db, dest_dir)
        assert len(plan) == 3
        execute_plan(db, plan, mode="copy", dry_run=True)
        assert not dest_dir.exists()


def test_copy_organizes_by_theme(tmp_path: Path):
    source_dir = tmp_path / "source"
    source_dir.mkdir()
    dest_dir = tmp_path / "dest"

    with _setup_db(tmp_path, source_dir) as db:
        plan = build_plan(db, dest_dir)
        execute_plan(db, plan, mode="copy", dry_run=False)

        assert (dest_dir / "cucina" / "a.txt").exists()
        assert (dest_dir / "cucina" / "b.txt").exists()
        assert (dest_dir / "finanza" / "c.txt").exists()
        # I file originali restano al loro posto con mode=copy.
        assert (source_dir / "a.txt").exists()


def test_move_updates_current_path_in_db(tmp_path: Path):
    source_dir = tmp_path / "source"
    source_dir.mkdir()
    dest_dir = tmp_path / "dest"

    with _setup_db(tmp_path, source_dir) as db:
        plan = build_plan(db, dest_dir)
        executed = execute_plan(db, plan, mode="move", dry_run=False)

        assert not (source_dir / "a.txt").exists()
        assert (dest_dir / "cucina" / "a.txt").exists()

        for item in executed:
            record = db.get_file(item.file_id)
            assert path_key(record.current_path) == path_key(item.destination)


def test_dedupe_on_name_collision(tmp_path: Path):
    source_dir = tmp_path / "source"
    source_dir.mkdir()
    dest_dir = tmp_path / "dest"

    with FileDatabase(tmp_path / "test.db") as db:
        for i in range(2):
            sub = source_dir / str(i)
            sub.mkdir()
            path = sub / "same.txt"
            path.write_text(f"contenuto {i}", encoding="utf-8")
            fid = db.upsert_file(
                filename="same.txt", original_path=str(path), current_path=str(path),
                extension=".txt", size_bytes=path.stat().st_size, modified_at="t",
                content_hash=f"h{i}", content=f"contenuto {i}", extraction_error=None,
            )
            db.set_theme(fid, "tema", ["tema"])

        plan = build_plan(db, dest_dir)
        destinations = {str(item.destination) for item in plan}
        assert len(destinations) == 2


def test_organize_separates_files_by_disk_label(tmp_path: Path):
    disk_a = tmp_path / "disco_a"
    disk_b = tmp_path / "disco_b"
    disk_a.mkdir()
    disk_b.mkdir()
    dest_dir = tmp_path / "dest"

    with FileDatabase(tmp_path / "test.db") as db:
        db.add_scan_root(disk_a, volume_id="VOL-A", volume_label="DATI ESTERNI")
        db.add_scan_root(disk_b, volume_id="VOL-B", volume_label="BACKUP 2024")

        for disk, label in ((disk_a, "DATI ESTERNI"), (disk_b, "BACKUP 2024")):
            path = disk / "fattura.txt"
            path.write_text(f"fattura di {label}", encoding="utf-8")
            fid = db.upsert_file(
                filename="fattura.txt", original_path=str(path), current_path=str(path),
                extension=".txt", size_bytes=path.stat().st_size, modified_at="t",
                content_hash=f"h-{label}", content="fattura", extraction_error=None,
            )
            db.set_theme(fid, "finanza", ["finanza"])

        plan = build_plan(db, dest_dir)
        execute_plan(db, plan, mode="copy", dry_run=False)

        # Stesso tema, stesso nome file, dischi diversi: nessuna sovrapposizione
        # né rinomina _1/_2, perché ciascun disco ha la propria sottocartella.
        assert (dest_dir / "DATI ESTERNI" / "finanza" / "fattura.txt").read_text(encoding="utf-8") \
            == "fattura di DATI ESTERNI"
        assert (dest_dir / "BACKUP 2024" / "finanza" / "fattura.txt").read_text(encoding="utf-8") \
            == "fattura di BACKUP 2024"


def test_organize_falls_back_to_volume_root_when_no_label(tmp_path: Path):
    disk = tmp_path / "disco_senza_nome"
    disk.mkdir()
    dest_dir = tmp_path / "dest"

    with FileDatabase(tmp_path / "test.db") as db:
        db.add_scan_root(disk, volume_id="VOL-X", volume_root=str(disk), volume_label=None)
        path = disk / "nota.txt"
        path.write_text("appunti", encoding="utf-8")
        fid = db.upsert_file(
            filename="nota.txt", original_path=str(path), current_path=str(path),
            extension=".txt", size_bytes=path.stat().st_size, modified_at="t",
            content_hash="h", content="appunti", extraction_error=None,
        )
        db.set_theme(fid, "note", ["note"])

        plan = build_plan(db, dest_dir)
        assert plan[0].destination == dest_dir / disk.name / "note" / "nota.txt"


def test_disk_folder_name_falls_back_to_drive_letter_when_windows_root_unnamed():
    # Percorsi "grezzi", come verrebbero registrati davvero su Windows da
    # add_scan_root (path_key li lascia intatti lì, a differenza di Linux
    # dove un percorso nello stile "D:\\" verrebbe risolto rispetto alla
    # cartella corrente: per questo il caso va isolato, senza passare dal
    # database, invece di affidarsi al comportamento di Path.resolve()).
    entry = {"path": "D:\\", "volume_root": "D:\\", "volume_label": None}
    assert organizer._disk_folder_name(entry) == "Disco D"


def test_disk_folder_name_falls_back_to_last_path_segment_without_label():
    entry = {"path": "/mnt/dati/documenti", "volume_root": "/mnt/dati", "volume_label": None}
    assert organizer._disk_folder_name(entry) == "dati"


def test_organize_without_scan_roots_keeps_flat_structure(tmp_path: Path):
    """Compatibilità: senza alcuna radice registrata (database creati prima
    di questa funzionalità, o test/usi che passano direttamente da
    upsert_file), 'organizza' continua a produrre la struttura piatta
    dest/tema/file, senza alcuna sottocartella per disco."""
    source_dir = tmp_path / "source"
    source_dir.mkdir()
    dest_dir = tmp_path / "dest"

    with _setup_db(tmp_path, source_dir) as db:
        plan = build_plan(db, dest_dir)
        for item in plan:
            assert item.destination.parent.parent == dest_dir
