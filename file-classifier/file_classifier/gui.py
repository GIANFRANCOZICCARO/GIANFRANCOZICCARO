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


class _Tooltip:
    """Piccolo riquadro giallo con una spiegazione, mostrato quando il
    mouse resta fermo sopra un controllo (con un breve ritardo, per non
    apparire a ogni passaggio veloce)."""

    def __init__(self, widget: tk.Widget, text: str, delay: int = 450, wraplength: int = 320):
        self.widget = widget
        self.text = text
        self.delay = delay
        self.wraplength = wraplength
        self._after_id: str | None = None
        self._tip: tk.Toplevel | None = None
        widget.bind("<Enter>", self._schedule, add="+")
        widget.bind("<Leave>", self._hide, add="+")
        widget.bind("<ButtonPress>", self._hide, add="+")

    def _schedule(self, _event=None) -> None:
        self._cancel()
        self._after_id = self.widget.after(self.delay, self._show)

    def _cancel(self) -> None:
        if self._after_id is not None:
            try:
                self.widget.after_cancel(self._after_id)
            except tk.TclError:
                pass
            self._after_id = None

    def _show(self) -> None:
        if self._tip is not None or not self.text:
            return
        x = self.widget.winfo_rootx() + 12
        y = self.widget.winfo_rooty() + self.widget.winfo_height() + 6
        self._tip = tk.Toplevel(self.widget)
        self._tip.wm_overrideredirect(True)
        try:
            self._tip.wm_attributes("-topmost", True)
        except tk.TclError:
            pass
        self._tip.wm_geometry(f"+{x}+{y}")
        tk.Label(self._tip, text=self.text, justify="left", background="#ffffe0",
                 relief="solid", borderwidth=1, wraplength=self.wraplength, padx=6, pady=4).pack()

    def _hide(self, _event=None) -> None:
        self._cancel()
        if self._tip is not None:
            self._tip.destroy()
            self._tip = None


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

        self._tab_help_text: dict[str, str] = {}
        self._tab_tip_window: tk.Toplevel | None = None
        self._tab_tip_index: int | None = None

        # Interrompi/Riprendi/Cancella: valgono per l'operazione in background
        # attualmente in corso (se interrompibile) o per l'ultima eseguita.
        self._stop_event: threading.Event | None = None
        self._last_run: dict | None = None
        self._new_file_ids_this_run: list[int] = []
        self._cancel_requested = False
        self._cancel_db_path: str | None = None

        self._build_top_bar()
        self._build_control_bar()
        self._notebook = ttk.Notebook(root)
        self._notebook.pack(fill="both", expand=True, padx=6, pady=(0, 4))
        self._notebook.bind("<Motion>", self._on_notebook_motion)
        self._notebook.bind("<Leave>", lambda _e: self._hide_tab_tip())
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
        self._tip(
            ttk.Entry(frame, textvariable=self.db_var, width=55),
            "Il file (.db) dove file-classifier tiene l'archivio di tutto ciò "
            "che ha indicizzato: percorsi, parole chiave, temi. Di norma non va "
            "cambiato: vive già dentro la cartella del programma, così funziona "
            "anche se sposti l'intera cartella su un altro disco o computer.",
        ).pack(side="left", padx=4, fill="x", expand=True)
        self._tip(
            ttk.Button(frame, text="Sfoglia...", command=self._choose_db),
            "Usa un database diverso da quello di default (es. per tenere "
            "archivi separati per dischi o scopi diversi).",
        ).pack(side="left")

        ttk.Label(frame, text="  Numero di temi (vuoto = automatico):").pack(side="left")
        self.num_themes_var = tk.StringVar(value="")
        self._tip(
            ttk.Entry(frame, textvariable=self.num_themes_var, width=5),
            "In quanti gruppi/temi dividere i file quando vengono classificati "
            "(schede Classifica, Dischi, Sincronizza). Lascia vuoto per farlo "
            "decidere automaticamente in base al numero di file; indica un "
            "numero solo se vuoi un numero preciso di cartelle/temi.",
        ).pack(side="left")

        status_frame = ttk.Frame(self.root, padding=(6, 2))
        status_frame.pack(fill="x")
        self.status_var = tk.StringVar(value="Pronto.")
        ttk.Label(status_frame, textvariable=self.status_var, width=28, anchor="w").pack(side="left")
        self.progress_bar = ttk.Progressbar(status_frame, mode="indeterminate")
        self.progress_bar.pack(side="left", fill="x", expand=True, padx=6)
        self.progress_count_var = tk.StringVar(value="")
        ttk.Label(status_frame, textvariable=self.progress_count_var, width=28, anchor="e").pack(side="left")

    def _build_control_bar(self) -> None:
        frame = ttk.Frame(self.root, padding=(6, 0))
        frame.pack(fill="x")
        self.interrompi_button = self._tip(
            ttk.Button(frame, text="Interrompi", command=self._on_interrompi),
            "Ferma adesso l'operazione in corso (Indicizza/Dischi/Sincronizza), "
            "appena finisce il file su cui si trova: tutto quello già fatto "
            "resta nel database. Si può riprendere in seguito da dove si era "
            "fermata con 'Riprendi'.",
        )
        self.interrompi_button.pack(side="left", padx=(0, 4))
        self.riprendi_button = self._tip(
            ttk.Button(frame, text="Riprendi", command=self._on_riprendi),
            "Continua l'ultima operazione (Indicizza/Dischi/Sincronizza) da "
            "dove era stata interrotta: i file già fatti vengono saltati, si "
            "analizzano solo quelli rimasti.",
        )
        self.riprendi_button.pack(side="left", padx=4)
        self.cancella_button = self._tip(
            ttk.Button(frame, text="Cancella", command=self._on_cancella),
            "Annulla l'ultima operazione (in corso o già finita che sia): "
            "rimuove dal database i file che erano stati aggiunti per la "
            "prima volta durante quell'operazione. Non tocca eventuali "
            "cambi di tema/parole chiave, né i file segnalati come "
            "cestinati/cancellati durante una sincronizzazione.",
        )
        self.cancella_button.pack(side="left", padx=4)
        self._update_control_buttons()

    def _update_control_buttons(self) -> None:
        running_interruptible = self._busy and self._stop_event is not None
        can_cancel = running_interruptible or (not self._busy and bool(self._new_file_ids_this_run))
        can_resume = (not self._busy) and self._last_run is not None
        self.interrompi_button.configure(state="normal" if running_interruptible else "disabled")
        self.cancella_button.configure(state="normal" if can_cancel else "disabled")
        self.riprendi_button.configure(state="normal" if can_resume else "disabled")

    def _on_interrompi(self) -> None:
        if self._stop_event is not None:
            self._stop_event.set()
            self.status_var.set("Interruzione in corso...")
        self._update_control_buttons()

    def _on_riprendi(self) -> None:
        if self._last_run is None:
            return
        run = self._last_run
        self.run_in_background(run["func"], on_done=run["on_done"], busy_message=run["busy_message"],
                                interruptible=True, _resume=True)

    def _on_cancella(self) -> None:
        if self._busy and self._stop_event is not None:
            self._cancel_requested = True
            self._stop_event.set()
            self.status_var.set("Annullamento in corso...")
            self._update_control_buttons()
        elif not self._busy and self._new_file_ids_this_run:
            self._cleanup_cancelled_files()

    def _cleanup_cancelled_files(self) -> None:
        ids = self._new_file_ids_this_run
        self._new_file_ids_this_run = []
        self._last_run = None
        self._update_control_buttons()
        if not ids:
            return
        db_path = self._cancel_db_path or self.db_var.get()

        def work():
            with FileDatabase(db_path) as db:
                for file_id in ids:
                    db.delete_file(file_id)
            print(f"Annullati {len(ids)} file aggiunti nell'ultima operazione.")

        self.run_in_background(work, on_done=lambda _: self.refresh_keywords(then=self.refresh_themes),
                                busy_message="Annullamento in corso...")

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

    def _tip(self, widget: tk.Widget, text: str) -> tk.Widget:
        """Aggiunge un piccolo riquadro di aiuto al passaggio del mouse su
        'widget', con la spiegazione di cosa fa. Ritorna il widget stesso,
        per poterla incatenare ad altre chiamate (es. _register_action_widget)."""
        _Tooltip(widget, text)
        return widget

    def _set_tab_help(self, tab: tk.Widget, text: str) -> None:
        """Registra la spiegazione mostrata al passaggio del mouse sul
        titolo della scheda (le 'voci di menù' della finestra)."""
        self._tab_help_text[str(tab)] = text

    def _on_notebook_motion(self, event: tk.Event) -> None:
        try:
            index = self._notebook.index(f"@{event.x},{event.y}")
        except tk.TclError:
            self._hide_tab_tip()
            return
        tabs = self._notebook.tabs()
        if index is None or not (0 <= index < len(tabs)):
            self._hide_tab_tip()
            return
        text = self._tab_help_text.get(tabs[index])
        if not text:
            self._hide_tab_tip()
            return
        if self._tab_tip_index == index and self._tab_tip_window is not None:
            return
        self._hide_tab_tip()
        self._tab_tip_index = index
        win = tk.Toplevel(self._notebook)
        win.wm_overrideredirect(True)
        try:
            win.wm_attributes("-topmost", True)
        except tk.TclError:
            pass
        win.wm_geometry(f"+{event.x_root + 12}+{event.y_root + 20}")
        tk.Label(win, text=text, justify="left", background="#ffffe0", relief="solid",
                 borderwidth=1, wraplength=360, padx=6, pady=4).pack()
        self._tab_tip_window = win

    def _hide_tab_tip(self) -> None:
        if self._tab_tip_window is not None:
            self._tab_tip_window.destroy()
            self._tab_tip_window = None
        self._tab_tip_index = None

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

    def make_stop_check(self):
        """Ritorna una funzione (senza argomenti) da passare come
        'should_stop' alle funzioni di cli.py che lo accettano. Verifica lo
        stop_event corrente ad ogni chiamata (non lo cattura subito), così
        funziona anche su un'operazione ripresa con 'Riprendi', che ha un
        nuovo stop_event creato da run_in_background al momento del rilancio."""
        def check() -> bool:
            return self._stop_event is not None and self._stop_event.is_set()
        return check

    def _apply_progress(self, phase: str, info: dict) -> None:
        if phase == "index":
            self.progress_bar.configure(mode="indeterminate")
            self.progress_count_var.set(f"file elaborati: {info['indexed']}")
            if info.get("event") == "indexed" and info.get("is_new"):
                self._new_file_ids_this_run.append(info["file_id"])
        elif phase == "missing":
            total = info.get("total") or 1
            self.progress_bar.stop()
            self.progress_bar.configure(mode="determinate", maximum=total, value=info.get("current", 0))
            self.progress_count_var.set(f"controllo rimossi: {info.get('current', 0)}/{total}")

    def run_in_background(self, func, *args, on_done=None, busy_message: str | None = None,
                           interruptible: bool = False, _resume: bool = False, **kwargs) -> None:
        """Esegue 'func' in un thread separato, redirigendo sys.stdout nel
        pannello "Attività", senza bloccare la finestra. 'on_done' viene
        richiamato nel thread principale con il risultato (o None in caso
        di errore, già mostrato all'utente).

        Se 'interruptible' è vero, l'operazione può essere fermata con
        'Interrompi' (che fa scattare un nuovo threading.Event, da leggere
        con make_stop_check()) e, una volta finita o fermata, può essere
        ripresa con 'Riprendi' (richiama di nuovo esattamente la stessa
        'func', che quindi deve farsi bastare i parametri già catturati al
        primo avvio) oppure annullata con 'Cancella' (rimuove dal database
        i file aggiunti durante l'operazione, tracciati da _apply_progress).
        '_resume' è solo per uso interno di _on_riprendi: evita di
        azzerare l'elenco dei file da annullare, che deve accumularsi
        anche fra un'interruzione e la ripresa successiva."""
        if self._busy:
            messagebox.showinfo("Operazione in corso", "Attendi il termine dell'operazione corrente.")
            return
        if interruptible:
            self._stop_event = threading.Event()
            self._cancel_db_path = self.db_var.get()
            if not _resume:
                self._new_file_ids_this_run = []
            self._last_run = {"func": func, "on_done": on_done, "busy_message": busy_message}
        else:
            self._stop_event = None
        self._cancel_requested = False
        self._set_busy(True, busy_message)
        self._update_control_buttons()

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
        cancel_requested = self._cancel_requested
        self._cancel_requested = False
        if error is not None:
            self.log(f"Errore: {error}")
            messagebox.showerror("Errore", str(error))
            self._update_control_buttons()
            return
        if cancel_requested:
            self._cleanup_cancelled_files()
            return
        if on_done is not None:
            on_done(result)
        self._update_control_buttons()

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
        self._tip(self._register_action_widget(
            ttk.Button(frame, text="Apri file", command=lambda: do_open(False, False))
        ), "Apre il file selezionato nell'elenco qui sopra con il programma "
           "predefinito di Windows per quel tipo di file.").pack(side="left", padx=2)
        self._tip(self._register_action_widget(
            ttk.Button(frame, text="Apri cartella", command=lambda: do_open(True, False))
        ), "Apre Esplora file mostrando la cartella che contiene il file "
           "selezionato, con il file evidenziato.").pack(side="left", padx=2)
        self._tip(self._register_action_widget(
            ttk.Button(frame, text="Apri con...", command=lambda: do_open(False, True))
        ), "Apre il file selezionato con un programma specifico, a scelta "
           "(ti verrà chiesto il nome/percorso del programma).").pack(side="left", padx=2)

    # ------------------------------------------------------------------
    # Tab: Dischi (agente)
    # ------------------------------------------------------------------
    def _build_tab_dischi(self) -> None:
        tab = ttk.Frame(self._notebook, padding=6)
        self._notebook.add(tab, text="Dischi")
        self._set_tab_help(
            tab,
            "Elenca i dischi/unità collegati adesso, dicendo per ciascuno se è "
            "già conosciuto (ha già delle cartelle registrate) o è nuovo. Sui "
            "dischi conosciuti fa una revisione (nuovi file, cestino, "
            "cancellazioni); su quelli nuovi fa la prima acquisizione completa. "
            "È l'equivalente grafico del comando 'agente'.",
        )

        ttk.Label(tab, text="Dischi collegati:").pack(anchor="w")
        self.drives_tree = self._tip(
            ttk.Treeview(tab, columns=("disco", "nome", "stato", "volume"), show="headings", height=8,
                         selectmode="extended"),
            "Elenco dei dischi/unità collegati in questo momento. 'Nome disco' è "
            "l'etichetta che gli è stata data (se presente): utile per "
            "riconoscerlo anche se Windows gli assegna una lettera diversa "
            "(es. da D: a E:). 'Stato' dice se il disco è già conosciuto (con "
            "quante cartelle registrate) o nuovo. 'ID volume' è l'identificativo "
            "con cui il disco viene riconosciuto automaticamente anche se cambia "
            "lettera.",
        )
        for col, text in (("disco", "Disco"), ("nome", "Nome disco"), ("stato", "Stato"), ("volume", "ID volume")):
            self.drives_tree.heading(col, text=text)
        self.drives_tree.pack(fill="both", expand=True, pady=4)

        self._tip(self._register_action_widget(
            ttk.Button(tab, text="Aggiorna elenco dischi", command=self.refresh_drives)
        ), "Ricontrolla quali dischi sono collegati adesso (utile dopo aver "
           "inserito/rimosso una chiavetta o un disco esterno).").pack(anchor="w", pady=(0, 6))

        options = ttk.LabelFrame(tab, text="Immagini", padding=6)
        options.pack(fill="x", pady=4)
        self.drive_image_mode = tk.StringVar(value="normale")
        image_mode_help = {
            "normale": "Le immagini vengono classificate solo dal nome del file, senza "
                       "guardarne il contenuto: veloce, adatto all'uso quotidiano.",
            "con": "Oltre ai file normali, analizza anche il contenuto delle immagini "
                   "(testo riconosciuto con l'OCR e soggetto riconosciuto, es. 'cane', "
                   "'fattura'): più lento, utile la prima volta o su poche immagini.",
            "solo": "Analizza SOLO le immagini (salta tutti gli altri tipi di file), "
                    "con OCR e riconoscimento del soggetto: utile per completare in un "
                    "secondo momento l'analisi delle immagini senza rifare il resto.",
        }
        for value, text in (("normale", "Normale, solo per nome"),
                            ("con", "Normale + immagini (OCR e soggetto, più lento)"),
                            ("solo", "Solo immagini IA (salta tutto il resto)")):
            self._tip(
                ttk.Radiobutton(options, text=text, value=value, variable=self.drive_image_mode),
                image_mode_help[value],
            ).pack(anchor="w")

        self.drive_descrivi_immagini = tk.BooleanVar(value=False)
        self._tip(
            ttk.Checkbutton(options, text="+ Descrizione dettagliata con IA locale (LM Studio/Ollama)",
                             variable=self.drive_descrivi_immagini),
            "Per ogni immagine chiede a un'IA 'con visione' già avviata sul "
            "computer (LM Studio o Ollama, con un modello che legge le "
            "immagini) una descrizione dettagliata in italiano e una categoria "
            "(es. FAMIGLIA, MARE, DOCUMENTI): molto più lenta (anche minuti per "
            "immagine), ma aggiunge molte più informazioni di OCR/soggetto da "
            "sola. Analizza comunque le immagini anche se sopra è selezionato "
            "'Normale'. Se il server non è raggiungibile, prosegue senza (le "
            "altre informazioni non vanno perse).",
        ).pack(anchor="w", pady=(4, 0))
        modello_frame = ttk.Frame(options)
        modello_frame.pack(anchor="w", pady=(2, 0))
        ttk.Label(modello_frame, text="Modello IA (vuoto = automatico):").pack(side="left")
        self.drive_modello_ia = tk.StringVar(value="")
        self._tip(
            ttk.Entry(modello_frame, textvariable=self.drive_modello_ia, width=30),
            "Nome esatto del modello da usare (es. 'llava:7b-v1.6-mistral-q4_K_M'), "
            "come mostrato da 'Verifica IA locale'. Lascia vuoto per usare "
            "automaticamente il primo modello disponibile.",
        ).pack(side="left", padx=4)
        self.drive_descrivi_documenti = tk.BooleanVar(value=False)
        self._tip(
            ttk.Checkbutton(options, text="+ Classifica documenti (PDF/DOCX/testo) con IA locale",
                             variable=self.drive_descrivi_documenti),
            "Per ogni documento (PDF, Word, testo) chiede a un'IA già avviata "
            "sul computer (basta un modello solo testo, non serve che legga "
            "le immagini) una categoria (es. BANCARI, CONTRATTI, RICEVUTE_FATTURE) "
            "e una breve descrizione, aggiunte al contenuto cercabile. Se il "
            "server non è raggiungibile, prosegue senza.",
        ).pack(anchor="w", pady=(4, 0))
        modello_doc_frame = ttk.Frame(options)
        modello_doc_frame.pack(anchor="w", pady=(2, 0))
        ttk.Label(modello_doc_frame, text="Modello IA documenti (vuoto = automatico):").pack(side="left")
        self.drive_modello_ia_documenti = tk.StringVar(value="")
        self._tip(
            ttk.Entry(modello_doc_frame, textvariable=self.drive_modello_ia_documenti, width=30),
            "Nome esatto del modello di testo da usare (es. 'qwen3:4b'), come "
            "mostrato da 'Verifica IA locale'. Lascia vuoto per usare "
            "automaticamente il primo modello disponibile.",
        ).pack(side="left", padx=4)
        self._tip(self._register_action_widget(
            ttk.Button(options, text="Verifica IA locale", command=self._verifica_ia_locale)
        ), "Controlla se LM Studio o Ollama sono avviati adesso e, per ogni "
           "modello trovato, se legge le immagini: utile prima di avviare "
           "un'analisi lunga con 'Descrizione dettagliata con IA locale'.").pack(anchor="w", pady=(4, 0))

        buttons = ttk.Frame(tab)
        buttons.pack(fill="x", pady=6)
        self._tip(self._register_action_widget(
            ttk.Button(buttons, text="Sottoponi disco/i selezionato/i", command=self._submit_selected_drives)
        ), "Analizza solo i dischi selezionati nell'elenco sopra (clic, oppure "
           "Ctrl+clic per selezionarne più di uno).").pack(side="left", padx=2)
        self._tip(self._register_action_widget(
            ttk.Button(buttons, text="Sottoponi tutti i dischi", command=self._submit_all_drives)
        ), "Analizza tutti i dischi elencati sopra, uno dopo l'altro, secondo il "
           "proprio stato (revisione se conosciuti, acquisizione se nuovi).").pack(side="left", padx=2)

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
                                         values=(s["mountpoint"], s.get("label") or "(senza nome)",
                                                 stato, s["volume_id"] or "n/d"))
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
        descrivi_richiesto = self.drive_descrivi_immagini.get()
        modello_ia = self.drive_modello_ia.get().strip() or None
        descrivi_documenti_richiesto = self.drive_descrivi_documenti.get()
        modello_ia_documenti = self.drive_modello_ia_documenti.get().strip() or None
        db_path = self.db_var.get()
        progress_callback = self.make_progress_callback()
        should_stop = self.make_stop_check()

        def work():
            describe_images, warning = _cli._resolve_describe_images(descrivi_richiesto, modello_ia)
            if warning:
                print(f"Attenzione: {warning}")
            describe_documents, warning_doc = _cli._resolve_describe_documents(
                descrivi_documenti_richiesto, modello_ia_documenti)
            if warning_doc:
                print(f"Attenzione: {warning_doc}")
            with FileDatabase(db_path) as db:
                for s in statuses:
                    if should_stop():
                        break
                    _cli._acquire_or_review_drive(db, s, db_path, num_themes,
                                                    analyze_images=(analyze_images or descrivi_richiesto),
                                                    only_images=only_images, describe_images=describe_images,
                                                    ia_model=modello_ia,
                                                    describe_documents=describe_documents,
                                                    ia_model_documenti=modello_ia_documenti,
                                                    progress_callback=progress_callback, should_stop=should_stop)

        self.run_in_background(work, on_done=lambda _: self.refresh_drives(then=self.refresh_keywords),
                                busy_message="Analisi disco in corso...", interruptible=True)

    def _submit_selected_drives(self) -> None:
        indices = [int(iid) for iid in self.drives_tree.selection()]
        if not indices:
            messagebox.showinfo("Nessuna selezione", "Seleziona almeno un disco nell'elenco.")
            return
        self._submit_drives([self._drive_statuses[i] for i in indices])

    def _submit_all_drives(self) -> None:
        self._submit_drives(list(self._drive_statuses))

    def _verifica_ia_locale(self) -> None:
        from . import llm_vision

        def work():
            return llm_vision.format_availability_report(llm_vision.list_available_models())

        def done(report):
            self.log(report)
            messagebox.showinfo("Verifica IA locale", report)

        self.run_in_background(work, on_done=done, busy_message="Verifica IA locale in corso...")

    # ------------------------------------------------------------------
    # Tab: Indicizza
    # ------------------------------------------------------------------
    def _build_tab_indicizza(self) -> None:
        tab = ttk.Frame(self._notebook, padding=6)
        self._notebook.add(tab, text="Indicizza")
        self._set_tab_help(
            tab,
            "Legge e analizza per la prima volta i file di una cartella (o di "
            "tutti i dischi), salvandoli nel database. I file già indicizzati e "
            "non cambiati vengono saltati automaticamente, anche in scansioni "
            "successive. Non classifica ancora per argomento: per quello usa "
            "la scheda Classifica.",
        )

        self.index_all_drives = tk.BooleanVar(value=False)
        folder_frame = ttk.Frame(tab)
        folder_frame.pack(fill="x", pady=4)
        ttk.Label(folder_frame, text="Cartella:").pack(side="left")
        self.index_folder_var = tk.StringVar(value="")
        self.index_folder_entry = self._tip(
            ttk.Entry(folder_frame, textvariable=self.index_folder_var),
            "La cartella da analizzare (con tutte le sue sottocartelle). "
            "Ignorata se sotto è spuntato 'Tutti i dischi'.",
        )
        self.index_folder_entry.pack(side="left", padx=4, fill="x", expand=True)
        self._tip(
            ttk.Button(folder_frame, text="Sfoglia...",
                       command=lambda: self._choose_folder(self.index_folder_var)),
            "Apre una finestra per scegliere la cartella da analizzare.",
        ).pack(side="left")

        self._tip(
            ttk.Checkbutton(tab, text="Tutti i dischi (--all-drives), invece di una cartella",
                             variable=self.index_all_drives),
            "Analizza tutti i dischi/unità collegati al posto di una singola "
            "cartella. Le cartelle di sistema (Windows, Program Files, "
            "cestino, ecc.) vengono escluse automaticamente.",
        ).pack(anchor="w", pady=2)

        self.index_immagini = tk.BooleanVar(value=False)
        self.index_solo_immagini = tk.BooleanVar(value=False)
        self.index_verbose = tk.BooleanVar(value=False)
        self._tip(
            ttk.Checkbutton(tab, text="Analizza anche le immagini (OCR + soggetto, più lento)",
                             variable=self.index_immagini),
            "Oltre ai documenti, legge anche il contenuto delle immagini "
            "(testo con l'OCR, soggetto riconosciuto): più lento, ma le rende "
            "cercabili per contenuto e non solo per nome del file.",
        ).pack(anchor="w")
        self._tip(
            ttk.Checkbutton(tab, text="Solo immagini IA (salta tutti gli altri tipi di file)",
                             variable=self.index_solo_immagini),
            "Analizza solo le immagini, ignorando tutti gli altri file. Utile "
            "per completare l'analisi delle immagini in un secondo momento "
            "senza rianalizzare il resto.",
        ).pack(anchor="w")
        self.index_descrivi_immagini = tk.BooleanVar(value=False)
        self._tip(
            ttk.Checkbutton(tab, text="+ Descrizione dettagliata con IA locale (LM Studio/Ollama)",
                             variable=self.index_descrivi_immagini),
            "Per ogni immagine chiede a un'IA 'con visione' già avviata sul "
            "computer (LM Studio o Ollama, con un modello che legge le "
            "immagini) una descrizione dettagliata in italiano e una categoria "
            "(es. FAMIGLIA, MARE, DOCUMENTI): molto più lenta (anche minuti per "
            "immagine), ma aggiunge molte più informazioni di OCR/soggetto da "
            "sola. Analizza comunque le immagini anche senza spuntare le "
            "opzioni sopra. Se il server non è raggiungibile, prosegue senza "
            "(le altre informazioni non vanno perse).",
        ).pack(anchor="w")
        modello_frame = ttk.Frame(tab)
        modello_frame.pack(anchor="w", pady=(2, 4))
        ttk.Label(modello_frame, text="Modello IA (vuoto = automatico):").pack(side="left")
        self.index_modello_ia = tk.StringVar(value="")
        self._tip(
            ttk.Entry(modello_frame, textvariable=self.index_modello_ia, width=30),
            "Nome esatto del modello da usare (es. 'llava:7b-v1.6-mistral-q4_K_M'), "
            "come mostrato da 'Verifica IA locale' nella scheda Dischi. Lascia "
            "vuoto per usare automaticamente il primo modello disponibile.",
        ).pack(side="left", padx=4)
        self.index_descrivi_documenti = tk.BooleanVar(value=False)
        self._tip(
            ttk.Checkbutton(tab, text="+ Classifica documenti (PDF/DOCX/testo) con IA locale",
                             variable=self.index_descrivi_documenti),
            "Per ogni documento (PDF, Word, testo) chiede a un'IA già avviata "
            "sul computer (basta un modello solo testo) una categoria (es. "
            "BANCARI, CONTRATTI, RICEVUTE_FATTURE) e una breve descrizione, "
            "aggiunte al contenuto cercabile. Se il server non è raggiungibile, "
            "prosegue senza.",
        ).pack(anchor="w")
        modello_doc_frame = ttk.Frame(tab)
        modello_doc_frame.pack(anchor="w", pady=(2, 4))
        ttk.Label(modello_doc_frame, text="Modello IA documenti (vuoto = automatico):").pack(side="left")
        self.index_modello_ia_documenti = tk.StringVar(value="")
        self._tip(
            ttk.Entry(modello_doc_frame, textvariable=self.index_modello_ia_documenti, width=30),
            "Nome esatto del modello di testo da usare (es. 'qwen3:4b'), come "
            "mostrato da 'Verifica IA locale' nella scheda Dischi. Lascia "
            "vuoto per usare automaticamente il primo modello disponibile.",
        ).pack(side="left", padx=4)
        self._tip(
            ttk.Checkbutton(tab, text="Modalità verbosa (un messaggio per ogni file)",
                             variable=self.index_verbose),
            "Scrive nel pannello Attività una riga per ogni singolo file "
            "analizzato, invece del solo contatore in tempo reale. Utile per "
            "controllare in dettaglio cosa sta succedendo.",
        ).pack(anchor="w")

        self._tip(self._register_action_widget(
            ttk.Button(tab, text="Indicizza", command=self._run_index)
        ), "Avvia l'analisi con le opzioni scelte sopra.").pack(anchor="w", pady=8)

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
        descrivi_richiesto = self.index_descrivi_immagini.get()
        modello_ia = self.index_modello_ia.get().strip() or None
        descrivi_documenti_richiesto = self.index_descrivi_documenti.get()
        modello_ia_documenti = self.index_modello_ia_documenti.get().strip() or None
        analyze_images = self.index_immagini.get() or self.index_solo_immagini.get() or descrivi_richiesto
        only_images = self.index_solo_immagini.get()
        verbose = self.index_verbose.get()
        progress_callback = self.make_progress_callback()
        should_stop = self.make_stop_check()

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

            describe_images, warning = _cli._resolve_describe_images(descrivi_richiesto, modello_ia)
            if warning:
                print(f"Attenzione: {warning}")
            describe_documents, warning_doc = _cli._resolve_describe_documents(
                descrivi_documenti_richiesto, modello_ia_documenti)
            if warning_doc:
                print(f"Attenzione: {warning_doc}")

            with FileDatabase(db_path) as db:
                count, _, _, unchanged = _cli._index_roots(
                    db, roots, db_path, verbose=verbose,
                    analyze_images=analyze_images, only_images=only_images,
                    describe_images=describe_images, ia_model=modello_ia,
                    describe_documents=describe_documents, ia_model_documenti=modello_ia_documenti,
                    progress_callback=progress_callback, should_stop=should_stop,
                )
                print(f"Indicizzati {count} file ({unchanged} invariati, saltati).")

        self.run_in_background(work, on_done=lambda _: self.refresh_keywords(),
                                busy_message="Indicizzazione in corso...", interruptible=True)

    # ------------------------------------------------------------------
    # Tab: Classifica
    # ------------------------------------------------------------------
    def _build_tab_classifica(self) -> None:
        tab = ttk.Frame(self._notebook, padding=6)
        self._notebook.add(tab, text="Classifica")
        self._set_tab_help(
            tab,
            "Raggruppa per argomento i file già indicizzati (nome e "
            "contenuto), assegnando a ciascuno un tema e delle parole chiave. "
            "Serve prima di poter usare 'Organizza', e prima che le parole "
            "chiave dei temi siano cercabili nella scheda Cerca.",
        )

        ttk.Label(tab, text="Classifica tutti i file indicizzati per argomento (TF-IDF + clustering).\n"
                             "Il numero di temi si imposta in alto; vuoto = automatico.",
                  justify="left").pack(anchor="w", pady=(0, 8))
        self._tip(self._register_action_widget(
            ttk.Button(tab, text="Classifica adesso", command=self._run_classify)
        ), "Riclassifica insieme TUTTI i file indicizzati (serve farlo insieme "
           "per raggrupparli in temi coerenti): i temi/parole chiave assegnati "
           "in precedenza possono quindi cambiare se nel frattempo sono stati "
           "indicizzati altri file.").pack(anchor="w")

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
        self._set_tab_help(
            tab,
            "Ricontrolla le cartelle/dischi già registrati in precedenza "
            "(con Indicizza o Dischi): trova i file nuovi, li classifica, "
            "individua quelli cestinati e quelli cancellati per davvero. Non "
            "tocca cartelle mai indicizzate prima.",
        )

        ttk.Label(tab, text="Verifica le cartelle/dischi già registrati: nuovi file, cestino, cancellazioni.",
                  justify="left").pack(anchor="w", pady=(0, 8))

        self.sync_immagini = tk.BooleanVar(value=False)
        self.sync_solo_immagini = tk.BooleanVar(value=False)
        self._tip(
            ttk.Checkbutton(tab, text="Analizza anche le immagini nuove (OCR + soggetto, più lento)",
                             variable=self.sync_immagini),
            "Applica l'analisi del contenuto (OCR + soggetto) anche alle "
            "immagini nuove trovate durante questo controllo.",
        ).pack(anchor="w")
        self._tip(
            ttk.Checkbutton(tab, text="Solo immagini IA (salta tutti gli altri tipi)",
                             variable=self.sync_solo_immagini),
            "Durante questo controllo considera solo le immagini, ignorando "
            "gli altri tipi di file.",
        ).pack(anchor="w")
        self.sync_descrivi_immagini = tk.BooleanVar(value=False)
        self._tip(
            ttk.Checkbutton(tab, text="+ Descrizione dettagliata con IA locale (LM Studio/Ollama)",
                             variable=self.sync_descrivi_immagini),
            "Per ogni immagine nuova chiede a un'IA 'con visione' già avviata "
            "sul computer (LM Studio o Ollama, con un modello che legge le "
            "immagini) una descrizione dettagliata e una categoria: molto più "
            "lenta (anche minuti per immagine). Analizza comunque le immagini "
            "anche senza spuntare le opzioni sopra. Se il server non è "
            "raggiungibile, prosegue senza.",
        ).pack(anchor="w")
        modello_frame = ttk.Frame(tab)
        modello_frame.pack(anchor="w", pady=(2, 4))
        ttk.Label(modello_frame, text="Modello IA (vuoto = automatico):").pack(side="left")
        self.sync_modello_ia = tk.StringVar(value="")
        self._tip(
            ttk.Entry(modello_frame, textvariable=self.sync_modello_ia, width=30),
            "Nome esatto del modello da usare (es. 'llava:7b-v1.6-mistral-q4_K_M'), "
            "come mostrato da 'Verifica IA locale' nella scheda Dischi. Lascia "
            "vuoto per usare automaticamente il primo modello disponibile.",
        ).pack(side="left", padx=4)
        self.sync_descrivi_documenti = tk.BooleanVar(value=False)
        self._tip(
            ttk.Checkbutton(tab, text="+ Classifica documenti (PDF/DOCX/testo) con IA locale",
                             variable=self.sync_descrivi_documenti),
            "Per ogni documento nuovo (PDF, Word, testo) chiede a un'IA già "
            "avviata sul computer (basta un modello solo testo) una categoria "
            "e una breve descrizione, aggiunte al contenuto cercabile. Se il "
            "server non è raggiungibile, prosegue senza.",
        ).pack(anchor="w")
        modello_doc_frame = ttk.Frame(tab)
        modello_doc_frame.pack(anchor="w", pady=(2, 4))
        ttk.Label(modello_doc_frame, text="Modello IA documenti (vuoto = automatico):").pack(side="left")
        self.sync_modello_ia_documenti = tk.StringVar(value="")
        self._tip(
            ttk.Entry(modello_doc_frame, textvariable=self.sync_modello_ia_documenti, width=30),
            "Nome esatto del modello di testo da usare (es. 'qwen3:4b'), come "
            "mostrato da 'Verifica IA locale' nella scheda Dischi. Lascia "
            "vuoto per usare automaticamente il primo modello disponibile.",
        ).pack(side="left", padx=4)

        shutdown_frame = ttk.LabelFrame(tab, text="Spegnimento (solo Windows)", padding=6)
        shutdown_frame.pack(fill="x", pady=8)
        self.sync_block_shutdown = tk.BooleanVar(value=False)
        self.sync_shutdown_when_done = tk.BooleanVar(value=False)
        self._tip(
            ttk.Checkbutton(shutdown_frame, text="Blocca lo spegnimento di Windows durante la sincronizzazione",
                             variable=self.sync_block_shutdown),
            "Impedisce a Windows di spegnersi (es. per aggiornamenti) finché "
            "la sincronizzazione non è terminata, per non interromperla a metà.",
        ).pack(anchor="w")
        self._tip(
            ttk.Checkbutton(shutdown_frame, text="Spegni il computer al termine",
                             variable=self.sync_shutdown_when_done),
            "Una volta finita la sincronizzazione, spegne automaticamente il "
            "computer (utile per farla girare di notte). Si può annullare "
            "finché il conto alla rovescia non è scaduto.",
        ).pack(anchor="w")
        delay_frame = ttk.Frame(shutdown_frame)
        delay_frame.pack(anchor="w", pady=2)
        ttk.Label(delay_frame, text="Secondi di attesa prima dello spegnimento:").pack(side="left")
        self.sync_shutdown_delay = tk.StringVar(value="30")
        self._tip(
            ttk.Entry(delay_frame, textvariable=self.sync_shutdown_delay, width=6),
            "Quanti secondi aspettare, dopo la fine della sincronizzazione, "
            "prima di spegnere davvero il computer (tempo per annullare).",
        ).pack(side="left", padx=4)
        if not shutdown_guard.IS_WINDOWS:
            ttk.Label(shutdown_frame, text="Il blocco dello spegnimento non ha effetto su questo sistema "
                                            "(disponibile solo su Windows); lo spegnimento al termine funziona comunque.",
                      foreground="#a06000", wraplength=600, justify="left").pack(anchor="w", pady=(4, 0))

        self._tip(self._register_action_widget(
            ttk.Button(tab, text="Sincronizza adesso", command=self._run_sync)
        ), "Avvia subito il controllo con le opzioni scelte sopra.").pack(anchor="w", pady=8)

    def _run_sync(self) -> None:
        try:
            num_themes = self._num_themes()
            shutdown_delay = int(self.sync_shutdown_delay.get().strip() or "30")
        except ValueError:
            messagebox.showerror("Valore non valido", "I secondi di attesa devono essere un numero intero.")
            return

        db_path = self.db_var.get()
        descrivi_richiesto = self.sync_descrivi_immagini.get()
        modello_ia = self.sync_modello_ia.get().strip() or None
        descrivi_documenti_richiesto = self.sync_descrivi_documenti.get()
        modello_ia_documenti = self.sync_modello_ia_documenti.get().strip() or None
        analyze_images = self.sync_immagini.get() or self.sync_solo_immagini.get() or descrivi_richiesto
        only_images = self.sync_solo_immagini.get()
        block_shutdown = self.sync_block_shutdown.get() or self.sync_shutdown_when_done.get()
        shutdown_when_done = self.sync_shutdown_when_done.get()
        progress_callback = self.make_progress_callback()
        should_stop = self.make_stop_check()

        def work():
            describe_images, warning = _cli._resolve_describe_images(descrivi_richiesto, modello_ia)
            if warning:
                print(f"Attenzione: {warning}")
            describe_documents, warning_doc = _cli._resolve_describe_documents(
                descrivi_documenti_richiesto, modello_ia_documenti)
            if warning_doc:
                print(f"Attenzione: {warning_doc}")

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
                                     describe_images=describe_images, ia_model=modello_ia,
                                     describe_documents=describe_documents, ia_model_documenti=modello_ia_documenti,
                                     progress_callback=progress_callback, should_stop=should_stop)

                    if shutdown_when_done and not should_stop():
                        print(f"Il computer si spegnerà tra {shutdown_delay} secondi "
                              f"(per annullare: 'shutdown /a' su Windows).")
                        shutdown_guard.request_shutdown(delay_seconds=shutdown_delay)
                    elif shutdown_when_done:
                        print("Sincronizzazione interrotta: lo spegnimento automatico è stato annullato.")

        self.run_in_background(
            work,
            on_done=lambda _: self.refresh_keywords(then=lambda: self.refresh_themes(then=self.refresh_drives)),
            busy_message="Sincronizzazione in corso...", interruptible=True,
        )

    # ------------------------------------------------------------------
    # Tab: Organizza
    # ------------------------------------------------------------------
    def _build_tab_organizza(self) -> None:
        tab = ttk.Frame(self._notebook, padding=6)
        self._notebook.add(tab, text="Organizza")
        self._set_tab_help(
            tab,
            "Copia (o sposta) i file già classificati in una nuova cartella, "
            "dentro sottocartelle con il nome del disco di provenienza e poi "
            "del tema/parole chiave assegnate. Richiede di aver già "
            "classificato i file (scheda Classifica).",
        )

        ttk.Label(tab, text="Copia (o sposta) i file classificati in cartelle per disco e per tema.",
                  justify="left").pack(anchor="w", pady=(0, 8))

        folder_frame = ttk.Frame(tab)
        folder_frame.pack(fill="x", pady=4)
        ttk.Label(folder_frame, text="Cartella di destinazione:").pack(side="left")
        self.organize_dest_var = tk.StringVar(value="")
        self._tip(
            ttk.Entry(folder_frame, textvariable=self.organize_dest_var),
            "La cartella dove creare le sottocartelle per disco e per tema "
            "(es. 'DATI ESTERNI/fatture/...'): così i file con lo stesso nome "
            "provenienti da dischi diversi non si sovrappongono mai. Deve "
            "essere esterna alle cartelle sorgente dei file (non una cartella "
            "dentro a quella che stai organizzando).",
        ).pack(side="left", padx=4, fill="x", expand=True)
        self._tip(
            ttk.Button(folder_frame, text="Sfoglia...",
                       command=lambda: self._choose_folder(self.organize_dest_var)),
            "Apre una finestra per scegliere la cartella di destinazione.",
        ).pack(side="left")

        mode_frame = ttk.Frame(tab)
        mode_frame.pack(anchor="w", pady=4)
        ttk.Label(mode_frame, text="Modalità:").pack(side="left")
        self.organize_mode = tk.StringVar(value="copy")
        self._tip(
            ttk.Radiobutton(mode_frame, text="Copia (sicuro, i file originali restano)", value="copy",
                            variable=self.organize_mode),
            "I file originali restano dove sono: nella destinazione vengono "
            "create delle copie, organizzate per tema.",
        ).pack(side="left", padx=4)
        self._tip(
            ttk.Radiobutton(mode_frame, text="Sposta", value="move",
                            variable=self.organize_mode),
            "I file vengono spostati per davvero nella destinazione: non "
            "restano più nella posizione originale. Usarlo solo dopo aver "
            "controllato il piano in anteprima.",
        ).pack(side="left", padx=4)

        self.organize_execute = tk.BooleanVar(value=False)
        self._tip(
            ttk.Checkbutton(tab, text="Esegui davvero (altrimenti solo anteprima, dry-run)",
                             variable=self.organize_execute),
            "Se NON è spuntata: mostra solo cosa verrebbe fatto, senza "
            "toccare nessun file (anteprima sicura). Spuntala solo dopo aver "
            "controllato l'anteprima, per eseguire davvero copia/spostamento.",
        ).pack(anchor="w", pady=4)

        self._tip(self._register_action_widget(
            ttk.Button(tab, text="Genera piano / esegui", command=self._run_organize)
        ), "Genera il piano con le opzioni scelte sopra: solo anteprima, oppure "
           "lo esegue davvero se 'Esegui davvero' è spuntata.").pack(anchor="w", pady=8)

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
        self._set_tab_help(
            tab,
            "Cerca i file già classificati in base alle parole chiave "
            "assegnate (tema, nome, contenuto, e anche il tipo di file come "
            "'pdf' o 'txt'), combinando fino a 4 parole chiave con AND/OR/NOT. "
            "Non cerca nel testo completo: per quello usa la scheda Contenuto.",
        )

        paned = ttk.Frame(tab)
        paned.pack(fill="both", expand=True)

        left = ttk.LabelFrame(paned, text="Parole chiave disponibili", padding=4)
        left.pack(side="left", fill="y", padx=(0, 6))
        self.keywords_list = self._tip(
            tk.Listbox(left, width=24, height=18),
            "Tutte le parole chiave (e i tipi di file) conosciute, con il "
            "numero di file associati a ciascuna. Doppio clic per inserirla "
            "nella prima riga di ricerca libera qui a destra.",
        )
        self.keywords_list.pack(fill="y", expand=True)
        self.keywords_list.bind("<Double-Button-1>", self._use_selected_keyword)
        self._tip(self._register_action_widget(
            ttk.Button(left, text="Aggiorna", command=self.refresh_keywords)
        ), "Ricarica l'elenco delle parole chiave disponibili (utile dopo "
           "aver classificato altri file).").pack(fill="x", pady=4)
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
                self._tip(
                    ttk.Combobox(row, textvariable=op_var, values=("AND", "OR", "NOT"), width=6,
                                 state="readonly"),
                    "AND: il file deve avere anche questa parola chiave.\n"
                    "OR: il file deve avere questa parola chiave OPPURE le "
                    "precedenti.\nNOT: esclude i file che hanno questa parola "
                    "chiave.",
                ).pack(side="left")
                ttk.Label(row, text=f"parola chiave {i + 1}:").pack(side="left", padx=(4, 0))
            kw_var = tk.StringVar(value="")
            entry = self._tip(
                ttk.Entry(row, textvariable=kw_var),
                "Una parola chiave, un tema o un tipo di file (es. 'pdf'). "
                "Lascia vuota la riga se non ti serve.",
            )
            entry.pack(side="left", fill="x", expand=True, padx=4)
            self._search_rows.append({"op": op_var, "kw": kw_var, "entry": entry})

        self._tip(self._register_action_widget(
            ttk.Button(terms_frame, text="Cerca", command=self._run_search)
        ), "Cerca i file che soddisfano la combinazione di parole chiave "
           "inserita sopra.").pack(anchor="e", pady=4)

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
        self._set_tab_help(
            tab,
            "Cerca direttamente nel TESTO dei file indicizzati (non nelle "
            "parole chiave/temi), mostrando un estratto del punto trovato. "
            "Utile per trovare un file di cui ricordi una frase o un numero "
            "esatto, anche se non sai a quale tema appartiene.",
        )

        search_frame = ttk.Frame(tab)
        search_frame.pack(fill="x", pady=4)
        ttk.Label(search_frame, text="Termini di ricerca nel contenuto:").pack(side="left")
        self.query_var = tk.StringVar(value="")
        entry = self._tip(
            ttk.Entry(search_frame, textvariable=self.query_var),
            "Una o più parole da cercare nel testo dei file (ricerca "
            "full-text). Premi Invio o il pulsante Cerca.",
        )
        entry.pack(side="left", fill="x", expand=True, padx=4)
        entry.bind("<Return>", lambda _e: self._run_query())
        self._tip(self._register_action_widget(
            ttk.Button(search_frame, text="Cerca", command=self._run_query)
        ), "Avvia la ricerca nel contenuto dei file.").pack(side="left")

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
        self._set_tab_help(
            tab,
            "Mostra l'elenco dei temi/argomenti individuati dalla "
            "classificazione, con quanti file appartengono a ciascuno. Solo "
            "lettura: per classificare altri file usa la scheda Classifica.",
        )

        self._tip(self._register_action_widget(
            ttk.Button(tab, text="Aggiorna", command=self.refresh_themes)
        ), "Ricarica l'elenco dei temi (utile dopo una nuova "
           "classificazione).").pack(anchor="w", pady=4)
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
