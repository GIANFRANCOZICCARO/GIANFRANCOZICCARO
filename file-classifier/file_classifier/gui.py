"""Interfaccia grafica (Tkinter) per file-classifier: le stesse funzioni
della riga di comando, in una finestra con pulsanti invece che da terminale.

Non introduce logica propria: richiama le stesse funzioni usate da cli.py,
così il comportamento resta identico (e ogni correzione fatta lì vale
anche qui).
"""

from __future__ import annotations

import queue
import sys
import threading
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, simpledialog, ttk

from . import cli as _cli
from . import opener, shutdown_guard, volume_id
from .classifier import classify_files
from .db import FileDatabase
from .drives import list_drives
from .organizer import build_plan, execute_plan

RESULT_COLUMNS = ("id", "nome", "tipo", "percorso", "scritto_il", "parole_chiave")
QUERY_COLUMNS = ("id", "nome", "tipo", "percorso", "scritto_il", "estratto")


def _terms_from_values(rows: list[tuple[str, str]]) -> list[tuple[str, str]]:
    """Converte le righe (operatore, parola_chiave) della scheda 'Cerca' in
    ingresso per find_by_keyword_query: tiene solo quelle con una parola
    chiave non vuota, nell'ordine dato (l'operatore della prima viene
    comunque ignorato da find_by_keyword_query). Pura: nessuna dipendenza
    da Tkinter, per poterla testare senza un display."""
    return [(operator, keyword.strip()) for operator, keyword in rows if keyword.strip()]


class _QueueWriter:
    """Oggetto file-like: scrive in una coda invece che sul terminale, così
    il testo prodotto da un'operazione in background (che gira in un thread
    separato) può essere mostrato nella finestra principale."""

    def __init__(self, q: "queue.Queue[str]"):
        self._queue = q

    def write(self, text: str) -> None:
        if text:
            self._queue.put(text)

    def flush(self) -> None:
        pass


class FileClassifierApp:
    def __init__(self, root: tk.Tk):
        self.root = root
        root.title("file-classifier")
        root.geometry("1000x720")
        root.minsize(760, 560)

        self._log_queue: "queue.Queue[str]" = queue.Queue()
        self._busy = False
        self._action_widgets: list[tk.Widget] = []

        self._drive_statuses: list[dict] = []
        self._search_rows: list[dict] = []
        self._query_rows: list[dict] = []

        self._build_top_bar()
        self._notebook = ttk.Notebook(root)
        self._notebook.pack(fill="both", expand=True, padx=6, pady=(0, 4))
        self._build_tab_dischi()
        self._build_tab_indicizza()
        self._build_tab_classifica()
        self._build_tab_sincronizza()
        self._build_tab_organizza()
        self._build_tab_cerca()
        self._build_tab_query()
        self._build_tab_temi()
        self._build_log_panel()

        self._poll_log_queue()
        # Rinviate a dopo l'avvio di mainloop(): un'operazione in background
        # che chiama root.after() prima che il ciclo eventi sia partito
        # davvero causerebbe un errore ("main thread is not in main loop").
        # Incatenate (non in parallelo) per non far scattare per sbaglio
        # l'avviso "operazione in corso" l'una sull'altra all'avvio.
        self.root.after(50, lambda: self.refresh_drives(then=self.refresh_keywords))

    # ------------------------------------------------------------------
    # Struttura comune
    # ------------------------------------------------------------------
    def _build_top_bar(self) -> None:
        frame = ttk.Frame(self.root, padding=6)
        frame.pack(fill="x")

        ttk.Label(frame, text="Database:").pack(side="left")
        self.db_var = tk.StringVar(value=_cli.DEFAULT_DB)
        ttk.Entry(frame, textvariable=self.db_var, width=55).pack(side="left", padx=4, fill="x", expand=True)
        ttk.Button(frame, text="Sfoglia...", command=self._choose_db).pack(side="left")

        ttk.Label(frame, text="  Numero di temi (vuoto = automatico):").pack(side="left")
        self.num_themes_var = tk.StringVar(value="")
        ttk.Entry(frame, textvariable=self.num_themes_var, width=5).pack(side="left")

        status_frame = ttk.Frame(self.root, padding=(6, 2))
        status_frame.pack(fill="x")
        self.status_var = tk.StringVar(value="Pronto.")
        ttk.Label(status_frame, textvariable=self.status_var, width=28, anchor="w").pack(side="left")
        self.progress_bar = ttk.Progressbar(status_frame, mode="indeterminate")
        self.progress_bar.pack(side="left", fill="x", expand=True, padx=6)
        self.progress_count_var = tk.StringVar(value="")
        ttk.Label(status_frame, textvariable=self.progress_count_var, width=28, anchor="e").pack(side="left")

    def _choose_db(self) -> None:
        current = Path(self.db_var.get())
        path = filedialog.asksaveasfilename(
            title="Database SQLite", defaultextension=".db",
            initialfile=current.name, initialdir=str(current.parent) if current.parent.exists() else None,
            filetypes=[("Database SQLite", "*.db"), ("Tutti i file", "*.*")],
            confirmoverwrite=False,
        )
        if path:
            self.db_var.set(path)

    def _build_log_panel(self) -> None:
        frame = ttk.LabelFrame(self.root, text="Attività", padding=4)
        frame.pack(fill="both", expand=False, padx=6, pady=(0, 6))
        self.log_text = tk.Text(frame, height=10, state="disabled", wrap="word")
        scrollbar = ttk.Scrollbar(frame, command=self.log_text.yview)
        self.log_text.configure(yscrollcommand=scrollbar.set)
        self.log_text.pack(side="left", fill="both", expand=True)
        scrollbar.pack(side="right", fill="y")

    def _poll_log_queue(self) -> None:
        try:
            while True:
                text = self._log_queue.get_nowait()
                self.log_text.configure(state="normal")
                self.log_text.insert("end", text)
                self.log_text.see("end")
                self.log_text.configure(state="disabled")
        except queue.Empty:
            pass
        self.root.after(100, self._poll_log_queue)

    def log(self, text: str) -> None:
        self._log_queue.put(str(text) + "\n")

    def _num_themes(self) -> int | None:
        text = self.num_themes_var.get().strip()
        if not text:
            return None
        try:
            return int(text)
        except ValueError:
            messagebox.showerror("Valore non valido", "Il numero di temi deve essere un numero intero, oppure vuoto.")
            raise

    def _register_action_widget(self, widget: tk.Widget) -> tk.Widget:
        self._action_widgets.append(widget)
        return widget

    def _set_busy(self, busy: bool, message: str | None = None) -> None:
        self._busy = busy
        for widget in self._action_widgets:
            try:
                widget.configure(state="disabled" if busy else "normal")
            except tk.TclError:
                pass
        self.root.config(cursor="watch" if busy else "")
        self.status_var.set(message or ("In corso..." if busy else "Pronto."))
        if busy:
            self.progress_bar.configure(mode="indeterminate")
            self.progress_bar.start(15)
        else:
            self.progress_bar.stop()
            self.progress_bar.configure(mode="indeterminate", value=0)
            self.progress_count_var.set("")

    def make_progress_callback(self):
        """Ritorna un callback (phase, info) -> None da passare come
        'progress_callback' alle funzioni di cli.py che lo accettano
        (_index_roots, _sync_once, _acquire_or_review_drive). Richiamato
        dal thread in background: aggiorna la UI tramite root.after(), che
        è sicuro da chiamare da un altro thread."""
        def callback(phase: str, info: dict) -> None:
            self.root.after(0, lambda: self._apply_progress(phase, info))
        return callback

    def _apply_progress(self, phase: str, info: dict) -> None:
        if phase == "index":
            self.progress_bar.configure(mode="indeterminate")
            self.progress_count_var.set(f"file elaborati: {info['indexed']}")
        elif phase == "missing":
            total = info.get("total") or 1
            self.progress_bar.stop()
            self.progress_bar.configure(mode="determinate", maximum=total, value=info.get("current", 0))
            self.progress_count_var.set(f"controllo rimossi: {info.get('current', 0)}/{total}")

    def run_in_background(self, func, *args, on_done=None, busy_message: str | None = None, **kwargs) -> None:
        """Esegue 'func' in un thread separato, redirigendo sys.stdout nel
        pannello "Attività", senza bloccare la finestra. 'on_done' viene
        richiamato nel thread principale con il risultato (o None in caso
        di errore, già mostrato all'utente)."""
        if self._busy:
            messagebox.showinfo("Operazione in corso", "Attendi il termine dell'operazione corrente.")
            return
        self._set_busy(True, busy_message)

        def worker() -> None:
            old_stdout = sys.stdout
            sys.stdout = _QueueWriter(self._log_queue)
            result, error = None, None
            try:
                result = func(*args, **kwargs)
            except Exception as exc:  # noqa: BLE001 - va mostrato all'utente, non far sparire il thread
                error = exc
            finally:
                sys.stdout = old_stdout
            self.root.after(0, lambda: self._on_background_done(on_done, result, error))

        threading.Thread(target=worker, daemon=True).start()

    def _on_background_done(self, on_done, result, error) -> None:
        self._set_busy(False)
        if error is not None:
            self.log(f"Errore: {error}")
            messagebox.showerror("Errore", str(error))
            return
        if on_done is not None:
            on_done(result)

    def _make_results_tree(self, parent: tk.Widget, columns: tuple[str, ...], headings: dict[str, str]) -> ttk.Treeview:
        tree = ttk.Treeview(parent, columns=columns, show="headings", selectmode="browse")
        for col in columns:
            tree.heading(col, text=headings.get(col, col))
            tree.column(col, width=140 if col != "percorso" else 260, stretch=True)
        return tree

    def _open_action_buttons(self, parent: tk.Widget, get_selected) -> None:
        def do_open(reveal: bool, with_program: bool) -> None:
            row = get_selected()
            if row is None:
                messagebox.showinfo("Nessuna selezione", "Seleziona prima un file nell'elenco dei risultati.")
                return
            program = None
            if with_program:
                program = simpledialog.askstring("Apri con...", "Comando/percorso del programma:", parent=self.root)
                if not program:
                    return
            path = Path(row["current_path"])
            try:
                _cli._open_or_reveal(path, reveal=reveal, program=program)
                self.log(f"Apertura: {path}" + (" (cartella)" if reveal else f" con {program}" if program else ""))
            except opener.OpenError as exc:
                messagebox.showerror("Errore", str(exc))

        frame = ttk.Frame(parent)
        frame.pack(fill="x", pady=4)
        self._register_action_widget(
            ttk.Button(frame, text="Apri file", command=lambda: do_open(False, False))
        ).pack(side="left", padx=2)
        self._register_action_widget(
            ttk.Button(frame, text="Apri cartella", command=lambda: do_open(True, False))
        ).pack(side="left", padx=2)
        self._register_action_widget(
            ttk.Button(frame, text="Apri con...", command=lambda: do_open(False, True))
        ).pack(side="left", padx=2)

    # ------------------------------------------------------------------
    # Tab: Dischi (agente)
    # ------------------------------------------------------------------
    def _build_tab_dischi(self) -> None:
        tab = ttk.Frame(self._notebook, padding=6)
        self._notebook.add(tab, text="Dischi")

        ttk.Label(tab, text="Dischi collegati:").pack(anchor="w")
        self.drives_tree = ttk.Treeview(tab, columns=("disco", "stato", "volume"), show="headings", height=8,
                                          selectmode="extended")
        for col, text in (("disco", "Disco"), ("stato", "Stato"), ("volume", "ID volume")):
            self.drives_tree.heading(col, text=text)
        self.drives_tree.pack(fill="both", expand=True, pady=4)

        self._register_action_widget(
            ttk.Button(tab, text="Aggiorna elenco dischi", command=self.refresh_drives)
        ).pack(anchor="w", pady=(0, 6))

        options = ttk.LabelFrame(tab, text="Immagini", padding=6)
        options.pack(fill="x", pady=4)
        self.drive_image_mode = tk.StringVar(value="normale")
        for value, text in (("normale", "Normale, solo per nome"),
                            ("con", "Normale + immagini (OCR e soggetto, più lento)"),
                            ("solo", "Solo immagini (salta tutto il resto)")):
            ttk.Radiobutton(options, text=text, value=value, variable=self.drive_image_mode).pack(anchor="w")

        buttons = ttk.Frame(tab)
        buttons.pack(fill="x", pady=6)
        self._register_action_widget(
            ttk.Button(buttons, text="Sottoponi disco/i selezionato/i", command=self._submit_selected_drives)
        ).pack(side="left", padx=2)
        self._register_action_widget(
            ttk.Button(buttons, text="Sottoponi tutti i dischi", command=self._submit_all_drives)
        ).pack(side="left", padx=2)

    def refresh_drives(self, then=None) -> None:
        def work():
            with FileDatabase(self.db_var.get()) as db:
                return _cli._drive_statuses(db)

        def done(statuses):
            self._drive_statuses = statuses or []
            self.drives_tree.delete(*self.drives_tree.get_children())
            for i, s in enumerate(self._drive_statuses):
                stato = f"conosciuto ({len(s['known'])} radice/i)" if s["known"] else "nuovo"
                self.drives_tree.insert("", "end", iid=str(i),
                                         values=(s["mountpoint"], stato, s["volume_id"] or "n/d"))
            self.log(f"Dischi individuati: {len(self._drive_statuses)}")
            if then is not None:
                then()

        self.run_in_background(work, on_done=done, busy_message="Ricerca dischi collegati...")

    def _image_mode_flags(self) -> tuple[bool, bool]:
        mode = self.drive_image_mode.get()
        return (mode in ("con", "solo")), (mode == "solo")

    def _submit_drives(self, statuses: list[dict]) -> None:
        if not statuses:
            messagebox.showinfo("Nessun disco", "Nessun disco selezionato.")
            return
        try:
            num_themes = self._num_themes()
        except ValueError:
            return
        analyze_images, only_images = self._image_mode_flags()
        db_path = self.db_var.get()
        progress_callback = self.make_progress_callback()

        def work():
            with FileDatabase(db_path) as db:
                for s in statuses:
                    _cli._acquire_or_review_drive(db, s, db_path, num_themes,
                                                    analyze_images=analyze_images, only_images=only_images,
                                                    progress_callback=progress_callback)

        self.run_in_background(work, on_done=lambda _: self.refresh_drives(then=self.refresh_keywords),
                                busy_message="Analisi disco in corso...")

    def _submit_selected_drives(self) -> None:
        indices = [int(iid) for iid in self.drives_tree.selection()]
        if not indices:
            messagebox.showinfo("Nessuna selezione", "Seleziona almeno un disco nell'elenco.")
            return
        self._submit_drives([self._drive_statuses[i] for i in indices])

    def _submit_all_drives(self) -> None:
        self._submit_drives(list(self._drive_statuses))

    # ------------------------------------------------------------------
    # Tab: Indicizza
    # ------------------------------------------------------------------
    def _build_tab_indicizza(self) -> None:
        tab = ttk.Frame(self._notebook, padding=6)
        self._notebook.add(tab, text="Indicizza")

        self.index_all_drives = tk.BooleanVar(value=False)
        folder_frame = ttk.Frame(tab)
        folder_frame.pack(fill="x", pady=4)
        ttk.Label(folder_frame, text="Cartella:").pack(side="left")
        self.index_folder_var = tk.StringVar(value="")
        self.index_folder_entry = ttk.Entry(folder_frame, textvariable=self.index_folder_var)
        self.index_folder_entry.pack(side="left", padx=4, fill="x", expand=True)
        ttk.Button(folder_frame, text="Sfoglia...",
                   command=lambda: self._choose_folder(self.index_folder_var)).pack(side="left")

        ttk.Checkbutton(tab, text="Tutti i dischi (--all-drives), invece di una cartella",
                         variable=self.index_all_drives).pack(anchor="w", pady=2)

        self.index_immagini = tk.BooleanVar(value=False)
        self.index_solo_immagini = tk.BooleanVar(value=False)
        self.index_verbose = tk.BooleanVar(value=False)
        ttk.Checkbutton(tab, text="Analizza anche le immagini (OCR + soggetto, più lento)",
                         variable=self.index_immagini).pack(anchor="w")
        ttk.Checkbutton(tab, text="Solo immagini (salta tutti gli altri tipi di file)",
                         variable=self.index_solo_immagini).pack(anchor="w")
        ttk.Checkbutton(tab, text="Modalità verbosa (un messaggio per ogni file)",
                         variable=self.index_verbose).pack(anchor="w")

        self._register_action_widget(
            ttk.Button(tab, text="Indicizza", command=self._run_index)
        ).pack(anchor="w", pady=8)

    def _choose_folder(self, var: tk.StringVar) -> None:
        path = filedialog.askdirectory(title="Scegli una cartella")
        if path:
            var.set(path)

    def _run_index(self) -> None:
        all_drives = self.index_all_drives.get()
        folder = self.index_folder_var.get().strip()
        if not all_drives and not folder:
            messagebox.showinfo("Cartella mancante", "Scegli una cartella, oppure spunta 'Tutti i dischi'.")
            return

        db_path = self.db_var.get()
        analyze_images = self.index_immagini.get() or self.index_solo_immagini.get()
        only_images = self.index_solo_immagini.get()
        verbose = self.index_verbose.get()
        progress_callback = self.make_progress_callback()

        def work():
            if all_drives:
                roots = [Path(d) for d in list_drives()]
                if not roots:
                    print("Nessun disco individuato.")
                    return
            else:
                root = Path(folder).expanduser().resolve()
                if not root.is_dir():
                    print(f"'{root}' non è una cartella valida.")
                    return
                roots = [root]

            with FileDatabase(db_path) as db:
                count, _, _, unchanged = _cli._index_roots(
                    db, roots, db_path, verbose=verbose,
                    analyze_images=analyze_images, only_images=only_images,
                    progress_callback=progress_callback,
                )
                print(f"Indicizzati {count} file ({unchanged} invariati, saltati).")

        self.run_in_background(work, on_done=lambda _: self.refresh_keywords(), busy_message="Indicizzazione in corso...")

    # ------------------------------------------------------------------
    # Tab: Classifica
    # ------------------------------------------------------------------
    def _build_tab_classifica(self) -> None:
        tab = ttk.Frame(self._notebook, padding=6)
        self._notebook.add(tab, text="Classifica")

        ttk.Label(tab, text="Classifica tutti i file indicizzati per argomento (TF-IDF + clustering).\n"
                             "Il numero di temi si imposta in alto; vuoto = automatico.",
                  justify="left").pack(anchor="w", pady=(0, 8))
        self._register_action_widget(
            ttk.Button(tab, text="Classifica adesso", command=self._run_classify)
        ).pack(anchor="w")

        self.themes_tree_classify = self._make_results_tree(
            tab, ("tema", "n_file"), {"tema": "Tema", "n_file": "N. file"}
        )
        self.themes_tree_classify.pack(fill="both", expand=True, pady=8)

    def _run_classify(self) -> None:
        try:
            num_themes = self._num_themes()
        except ValueError:
            return
        db_path = self.db_var.get()

        def work():
            with FileDatabase(db_path) as db:
                records = db.all_files()
                if not records:
                    print("Nessun file indicizzato. Usa prima la scheda 'Indicizza'.")
                    return []
                results = classify_files(records, num_themes=num_themes)
                for result in results:
                    db.set_theme(result.file_id, result.theme, result.keywords)
                summary: dict[str, int] = {}
                for result in results:
                    summary[result.theme] = summary.get(result.theme, 0) + 1
                print(f"Classificati {len(results)} file in {len(summary)} temi.")
                return db.themes_summary()

        def done(rows):
            self.themes_tree_classify.delete(*self.themes_tree_classify.get_children())
            for row in rows or []:
                self.themes_tree_classify.insert("", "end", values=(row["theme"], row["n_files"]))
            self.refresh_keywords(then=self.refresh_themes)

        self.run_in_background(work, on_done=done, busy_message="Classificazione in corso...")

    # ------------------------------------------------------------------
    # Tab: Sincronizza
    # ------------------------------------------------------------------
    def _build_tab_sincronizza(self) -> None:
        tab = ttk.Frame(self._notebook, padding=6)
        self._notebook.add(tab, text="Sincronizza")

        ttk.Label(tab, text="Verifica le cartelle/dischi già registrati: nuovi file, cestino, cancellazioni.",
                  justify="left").pack(anchor="w", pady=(0, 8))

        self.sync_immagini = tk.BooleanVar(value=False)
        self.sync_solo_immagini = tk.BooleanVar(value=False)
        ttk.Checkbutton(tab, text="Analizza anche le immagini nuove (OCR + soggetto, più lento)",
                         variable=self.sync_immagini).pack(anchor="w")
        ttk.Checkbutton(tab, text="Solo immagini (salta tutti gli altri tipi)",
                         variable=self.sync_solo_immagini).pack(anchor="w")

        shutdown_frame = ttk.LabelFrame(tab, text="Spegnimento (solo Windows)", padding=6)
        shutdown_frame.pack(fill="x", pady=8)
        self.sync_block_shutdown = tk.BooleanVar(value=False)
        self.sync_shutdown_when_done = tk.BooleanVar(value=False)
        ttk.Checkbutton(shutdown_frame, text="Blocca lo spegnimento di Windows durante la sincronizzazione",
                         variable=self.sync_block_shutdown).pack(anchor="w")
        ttk.Checkbutton(shutdown_frame, text="Spegni il computer al termine",
                         variable=self.sync_shutdown_when_done).pack(anchor="w")
        delay_frame = ttk.Frame(shutdown_frame)
        delay_frame.pack(anchor="w", pady=2)
        ttk.Label(delay_frame, text="Secondi di attesa prima dello spegnimento:").pack(side="left")
        self.sync_shutdown_delay = tk.StringVar(value="30")
        ttk.Entry(delay_frame, textvariable=self.sync_shutdown_delay, width=6).pack(side="left", padx=4)
        if not shutdown_guard.IS_WINDOWS:
            ttk.Label(shutdown_frame, text="Il blocco dello spegnimento non ha effetto su questo sistema "
                                            "(disponibile solo su Windows); lo spegnimento al termine funziona comunque.",
                      foreground="#a06000", wraplength=600, justify="left").pack(anchor="w", pady=(4, 0))

        self._register_action_widget(
            ttk.Button(tab, text="Sincronizza adesso", command=self._run_sync)
        ).pack(anchor="w", pady=8)

    def _run_sync(self) -> None:
        try:
            num_themes = self._num_themes()
            shutdown_delay = int(self.sync_shutdown_delay.get().strip() or "30")
        except ValueError:
            messagebox.showerror("Valore non valido", "I secondi di attesa devono essere un numero intero.")
            return

        db_path = self.db_var.get()
        analyze_images = self.sync_immagini.get() or self.sync_solo_immagini.get()
        only_images = self.sync_solo_immagini.get()
        block_shutdown = self.sync_block_shutdown.get() or self.sync_shutdown_when_done.get()
        shutdown_when_done = self.sync_shutdown_when_done.get()
        progress_callback = self.make_progress_callback()

        def work():
            with FileDatabase(db_path) as db:
                if not db.scan_roots():
                    print("Nessuna cartella/disco registrato. Usa prima 'Indicizza' o 'Dischi'.")
                    return

                from contextlib import nullcontext
                guard = nullcontext()
                if block_shutdown:
                    guard = shutdown_guard.ShutdownGuard(
                        "file-classifier sta sincronizzando l'archivio: attendere il termine prima di spegnere il PC."
                    )
                    if shutdown_when_done:
                        print("Il computer verrà spento automaticamente al termine di questa sincronizzazione.")

                with guard:
                    roots = _cli._resolve_connected_roots(db)
                    if not roots:
                        print("Nessuno dei dischi/cartelle registrati risulta collegato in questo momento.")
                        return
                    _cli._sync_once(db, roots, db_path, num_themes,
                                     analyze_images=analyze_images, only_images=only_images,
                                     progress_callback=progress_callback)

                    if shutdown_when_done:
                        print(f"Il computer si spegnerà tra {shutdown_delay} secondi "
                              f"(per annullare: 'shutdown /a' su Windows).")
                        shutdown_guard.request_shutdown(delay_seconds=shutdown_delay)

        self.run_in_background(
            work,
            on_done=lambda _: self.refresh_keywords(then=lambda: self.refresh_themes(then=self.refresh_drives)),
            busy_message="Sincronizzazione in corso...",
        )

    # ------------------------------------------------------------------
    # Tab: Organizza
    # ------------------------------------------------------------------
    def _build_tab_organizza(self) -> None:
        tab = ttk.Frame(self._notebook, padding=6)
        self._notebook.add(tab, text="Organizza")

        ttk.Label(tab, text="Copia (o sposta) i file classificati in cartelle per tema.",
                  justify="left").pack(anchor="w", pady=(0, 8))

        folder_frame = ttk.Frame(tab)
        folder_frame.pack(fill="x", pady=4)
        ttk.Label(folder_frame, text="Cartella di destinazione:").pack(side="left")
        self.organize_dest_var = tk.StringVar(value="")
        ttk.Entry(folder_frame, textvariable=self.organize_dest_var).pack(side="left", padx=4, fill="x", expand=True)
        ttk.Button(folder_frame, text="Sfoglia...",
                   command=lambda: self._choose_folder(self.organize_dest_var)).pack(side="left")

        mode_frame = ttk.Frame(tab)
        mode_frame.pack(anchor="w", pady=4)
        ttk.Label(mode_frame, text="Modalità:").pack(side="left")
        self.organize_mode = tk.StringVar(value="copy")
        ttk.Radiobutton(mode_frame, text="Copia (sicuro, i file originali restano)", value="copy",
                        variable=self.organize_mode).pack(side="left", padx=4)
        ttk.Radiobutton(mode_frame, text="Sposta", value="move",
                        variable=self.organize_mode).pack(side="left", padx=4)

        self.organize_execute = tk.BooleanVar(value=False)
        ttk.Checkbutton(tab, text="Esegui davvero (altrimenti solo anteprima, dry-run)",
                         variable=self.organize_execute).pack(anchor="w", pady=4)

        self._register_action_widget(
            ttk.Button(tab, text="Genera piano / esegui", command=self._run_organize)
        ).pack(anchor="w", pady=8)

    def _run_organize(self) -> None:
        dest = self.organize_dest_var.get().strip()
        if not dest:
            messagebox.showinfo("Cartella mancante", "Scegli una cartella di destinazione.")
            return
        db_path = self.db_var.get()
        mode = self.organize_mode.get()
        execute = self.organize_execute.get()

        def work():
            dest_root = Path(dest).expanduser().resolve()
            with FileDatabase(db_path) as db:
                plan = build_plan(db, dest_root)
                if not plan:
                    print("Nessun file da riorganizzare (classifica prima i file).")
                    return
                executed = execute_plan(db, plan, mode=mode, dry_run=not execute)
                verbo = "sposta" if mode == "move" else "copia"
                for item in executed:
                    print(f"  {verbo}: {item.source} -> {item.destination}")
                if execute:
                    print(f"Completate {len(executed)} operazioni ({mode}).")
                else:
                    print(f"[anteprima] {len(executed)} operazioni pianificate. Spunta 'Esegui davvero' per applicarle.")

        self.run_in_background(work, busy_message="Pianificazione/esecuzione in corso...")

    # ------------------------------------------------------------------
    # Tab: Cerca (parole chiave con AND/OR/NOT)
    # ------------------------------------------------------------------
    def _build_tab_cerca(self) -> None:
        tab = ttk.Frame(self._notebook, padding=6)
        self._notebook.add(tab, text="Cerca")

        paned = ttk.Frame(tab)
        paned.pack(fill="both", expand=True)

        left = ttk.LabelFrame(paned, text="Parole chiave disponibili", padding=4)
        left.pack(side="left", fill="y", padx=(0, 6))
        self.keywords_list = tk.Listbox(left, width=24, height=18)
        self.keywords_list.pack(fill="y", expand=True)
        self.keywords_list.bind("<Double-Button-1>", self._use_selected_keyword)
        self._register_action_widget(
            ttk.Button(left, text="Aggiorna", command=self.refresh_keywords)
        ).pack(fill="x", pady=4)
        ttk.Label(left, text="Doppio clic per usarla\nnella prima riga libera.",
                  justify="left", foreground="#606060").pack(anchor="w")

        right = ttk.Frame(paned)
        right.pack(side="left", fill="both", expand=True)

        terms_frame = ttk.LabelFrame(right, text="Fino a 4 parole chiave (anche il tipo di file conta come parola chiave)",
                                      padding=6)
        terms_frame.pack(fill="x")
        self._search_rows = []
        for i in range(4):
            row = ttk.Frame(terms_frame)
            row.pack(fill="x", pady=2)
            if i == 0:
                ttk.Label(row, text="Parola chiave 1:", width=16).pack(side="left")
                op_var = None
            else:
                op_var = tk.StringVar(value="AND")
                ttk.Combobox(row, textvariable=op_var, values=("AND", "OR", "NOT"), width=6,
                             state="readonly").pack(side="left")
                ttk.Label(row, text=f"parola chiave {i + 1}:").pack(side="left", padx=(4, 0))
            kw_var = tk.StringVar(value="")
            entry = ttk.Entry(row, textvariable=kw_var)
            entry.pack(side="left", fill="x", expand=True, padx=4)
            self._search_rows.append({"op": op_var, "kw": kw_var, "entry": entry})

        self._register_action_widget(
            ttk.Button(terms_frame, text="Cerca", command=self._run_search)
        ).pack(anchor="e", pady=4)

        self.search_tree = self._make_results_tree(right, RESULT_COLUMNS, {
            "id": "ID", "nome": "Nome", "tipo": "Tipo", "percorso": "Percorso",
            "scritto_il": "Scritto il", "parole_chiave": "Parole chiave",
        })
        self.search_tree.pack(fill="both", expand=True, pady=6)
        self._search_results: dict[str, dict] = {}

        self._open_action_buttons(right, lambda: self._search_results.get(
            next(iter(self.search_tree.selection()), None)))

    def _use_selected_keyword(self, _event=None) -> None:
        selection = self.keywords_list.curselection()
        if not selection:
            return
        keyword = self.keywords_list.get(selection[0]).split(":")[0].strip()
        for row in self._search_rows:
            if not row["kw"].get().strip():
                row["kw"].set(keyword)
                return
        messagebox.showinfo("Righe esaurite", "Tutte e 4 le righe sono già compilate.")

    def refresh_keywords(self, then=None) -> None:
        def work():
            with FileDatabase(self.db_var.get()) as db:
                return db.keywords_summary()

        def done(rows):
            self.keywords_list.delete(0, "end")
            for row in rows or []:
                self.keywords_list.insert("end", f"{row['keyword']}: {row['n_files']} file")
            if then is not None:
                then()

        self.run_in_background(work, on_done=done, busy_message="Aggiornamento parole chiave...")

    def _collect_search_terms(self) -> list[tuple[str, str]]:
        raw = [(row["op"].get() if row["op"] is not None else "", row["kw"].get())
               for row in self._search_rows]
        return _terms_from_values(raw)

    def _run_search(self) -> None:
        terms = self._collect_search_terms()
        if not terms:
            messagebox.showinfo("Nessuna parola chiave", "Inserisci almeno una parola chiave.")
            return
        db_path = self.db_var.get()

        def work():
            with FileDatabase(db_path) as db:
                return db.find_by_keyword_query(terms)

        def done(rows):
            self.search_tree.delete(*self.search_tree.get_children())
            self._search_results = {}
            for row in rows or []:
                iid = str(row["id"])
                self._search_results[iid] = row
                self.search_tree.insert("", "end", iid=iid, values=(
                    row["id"], row["filename"], row.get("extension") or "",
                    row["current_path"], row.get("modified_at") or "n/d",
                    row.get("theme_keywords") or "-",
                ))
            self.log(f"Trovati {len(rows or [])} file.")

        self.run_in_background(work, on_done=done, busy_message="Ricerca in corso...")

    # ------------------------------------------------------------------
    # Tab: Query (ricerca full-text)
    # ------------------------------------------------------------------
    def _build_tab_query(self) -> None:
        tab = ttk.Frame(self._notebook, padding=6)
        self._notebook.add(tab, text="Contenuto (full-text)")

        search_frame = ttk.Frame(tab)
        search_frame.pack(fill="x", pady=4)
        ttk.Label(search_frame, text="Termini di ricerca nel contenuto:").pack(side="left")
        self.query_var = tk.StringVar(value="")
        entry = ttk.Entry(search_frame, textvariable=self.query_var)
        entry.pack(side="left", fill="x", expand=True, padx=4)
        entry.bind("<Return>", lambda _e: self._run_query())
        self._register_action_widget(
            ttk.Button(search_frame, text="Cerca", command=self._run_query)
        ).pack(side="left")

        self.query_tree = self._make_results_tree(tab, QUERY_COLUMNS, {
            "id": "ID", "nome": "Nome", "tipo": "Tipo", "percorso": "Percorso",
            "scritto_il": "Scritto il", "estratto": "Estratto",
        })
        self.query_tree.pack(fill="both", expand=True, pady=6)
        self._query_results: dict[str, dict] = {}

        self._open_action_buttons(tab, lambda: self._query_results.get(
            next(iter(self.query_tree.selection()), None)))

    def _run_query(self) -> None:
        terms = self.query_var.get().strip()
        if not terms:
            messagebox.showinfo("Termini mancanti", "Inserisci dei termini di ricerca.")
            return
        db_path = self.db_var.get()

        def work():
            with FileDatabase(db_path) as db:
                return db.search(terms, limit=50)

        def done(rows):
            self.query_tree.delete(*self.query_tree.get_children())
            self._query_results = {}
            for row in rows or []:
                iid = str(row["id"])
                self._query_results[iid] = row
                self.query_tree.insert("", "end", iid=iid, values=(
                    row["id"], row["filename"], row.get("extension") or "",
                    row["current_path"], row.get("modified_at") or "n/d", row.get("snippet") or "",
                ))
            self.log(f"Trovati {len(rows or [])} file.")

        self.run_in_background(work, on_done=done, busy_message="Ricerca nel contenuto in corso...")

    # ------------------------------------------------------------------
    # Tab: Temi
    # ------------------------------------------------------------------
    def _build_tab_temi(self) -> None:
        tab = ttk.Frame(self._notebook, padding=6)
        self._notebook.add(tab, text="Temi")

        self._register_action_widget(
            ttk.Button(tab, text="Aggiorna", command=self.refresh_themes)
        ).pack(anchor="w", pady=4)
        self.themes_tree = self._make_results_tree(tab, ("tema", "n_file"), {"tema": "Tema", "n_file": "N. file"})
        self.themes_tree.pack(fill="both", expand=True)

    def refresh_themes(self, then=None) -> None:
        def work():
            with FileDatabase(self.db_var.get()) as db:
                return db.themes_summary()

        def done(rows):
            self.themes_tree.delete(*self.themes_tree.get_children())
            for row in rows or []:
                self.themes_tree.insert("", "end", values=(row["theme"], row["n_files"]))
            if then is not None:
                then()

        self.run_in_background(work, on_done=done, busy_message="Aggiornamento temi...")


def main() -> int:
    root = tk.Tk()
    FileClassifierApp(root)
    root.mainloop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
