"""A small, modern GUI for the SWF -> MP4 converter."""

from __future__ import annotations

import shutil
import sys
import tempfile
from pathlib import Path

from PySide6.QtCore import QSettings, QTimer, QUrl, Signal, Qt
from PySide6.QtGui import QColor, QDragEnterEvent, QDropEvent, QGuiApplication, QIcon, QKeySequence, QShortcut
from PySide6.QtWebEngineWidgets import QWebEngineView
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QFileDialog,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLayout,
    QMainWindow,
    QMessageBox,
    QPushButton,
    QSizePolicy,
    QSplitter,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

import converter
import interactive_capture
import runtime_paths


def _compute_export_mode(export_video: bool, export_audio: bool) -> str | None:
    if export_video and export_audio:
        return converter.EXPORT_VIDEO_AUDIO
    if export_video:
        return converter.EXPORT_VIDEO_ONLY
    if export_audio:
        return converter.EXPORT_AUDIO_ONLY
    return None


def _output_extension(export_mode: str, audio_format: str) -> str:
    if export_mode == converter.EXPORT_AUDIO_ONLY:
        return converter.audio_only_extension(audio_format)
    return ".mp4"


class AudioExportControls:
    """Builds the shared Audio Quality / Export Video / Export Audio /
    Audio Format controls and wires their enablement logic, governing
    whatever the live Interactive Capture monitor records."""

    def __init__(self, on_validity_changed=None):
        self.on_validity_changed = on_validity_changed

        self.audio_quality_combo = QComboBox()
        for key, preset in converter.AUDIO_QUALITY_PRESETS.items():
            self.audio_quality_combo.addItem(preset.name, userData=key)

        self.export_video_check = QCheckBox("Export Video")
        self.export_video_check.setChecked(True)
        self.export_audio_check = QCheckBox("Export Audio")
        self.export_audio_check.setChecked(True)

        self.audio_format_combo = QComboBox()
        for key, info in converter.AUDIO_FORMATS.items():
            self.audio_format_combo.addItem(info["label"], userData=key)

        self.warning_label = QLabel("Select Export Video and/or Export Audio.")
        self.warning_label.setStyleSheet("color: #c0392b;")
        self.warning_label.setVisible(False)

        self.export_video_check.stateChanged.connect(self._refresh)
        self.export_audio_check.stateChanged.connect(self._refresh)
        self._refresh()

    def add_to_layout(self, layout: QHBoxLayout) -> None:
        layout.addWidget(QLabel("Audio Quality:"))
        layout.addWidget(self.audio_quality_combo)
        layout.addWidget(self.export_video_check)
        layout.addWidget(self.export_audio_check)
        layout.addWidget(QLabel("Audio Format:"))
        layout.addWidget(self.audio_format_combo)
        layout.addWidget(self.warning_label)

    def _refresh(self) -> None:
        mode = self.export_mode()
        self.audio_format_combo.setEnabled(mode == converter.EXPORT_AUDIO_ONLY)
        self.warning_label.setVisible(mode is None)
        if self.on_validity_changed:
            self.on_validity_changed(mode is not None)

    def export_mode(self) -> str | None:
        return _compute_export_mode(self.export_video_check.isChecked(), self.export_audio_check.isChecked())

    def audio_quality_key(self) -> str:
        return self.audio_quality_combo.currentData()

    def audio_format_key(self) -> str:
        return self.audio_format_combo.currentData()


class InteractiveCapturePanel(QWidget):
    """The app's Source Monitor: embeds a real, interactive Ruffle player so
    the user can click buttons / trigger Easter eggs live, and records the
    session directly from the page's own canvas + Web Audio output. Lives as
    the main window's permanent central widget - this toolbar (and the
    Fullscreen button on it) is never hidden by anything, including
    Fullscreen mode itself, so there's always a way back out."""

    fullscreen_clicked = Signal()
    cleared = Signal()
    recording_started = Signal()
    capture_saved = Signal()
    capture_failed = Signal()

    def __init__(self, audio_controls: AudioExportControls, quality_key_getter, parent=None):
        super().__init__(parent)
        self.audio_controls = audio_controls
        self.quality_key_getter = quality_key_getter
        self.output_path: Path | None = None
        self.audio_quality_key = "audio_high"
        self.export_mode = converter.EXPORT_VIDEO_AUDIO
        self.audio_format = "aac"
        self.download_dir: Path | None = None
        self._recording = False
        self.server: interactive_capture.CaptureServer | None = None

        layout = QVBoxLayout(self)
        # Without this, Qt auto-derives this widget's own minimum size from
        # its children's minimumSizeHint() on every layout invalidation -
        # including QWebEngineView's, which grows once real page content
        # (the Ruffle player) is loaded. That propagated minimum is what
        # was actually blocking the splitter from moving at all once a SWF
        # was loaded: not a mouse-event issue, a hard size floor.
        layout.setSizeConstraint(QLayout.SizeConstraint.SetNoConstraint)

        toolbar = QHBoxLayout()
        self.record_btn = QPushButton("Start Recording")
        self.record_btn.clicked.connect(self.on_toggle_record)
        self.record_btn.setEnabled(False)
        toolbar.addWidget(self.record_btn)
        self.clear_btn = QPushButton("Clear Monitor")
        self.clear_btn.clicked.connect(self.request_clear)
        self.clear_btn.setEnabled(False)
        toolbar.addWidget(self.clear_btn)
        self.status_label = QLabel("Select a file in the list to load it here.")
        toolbar.addWidget(self.status_label, 1)
        self.fullscreen_btn = QPushButton("Fullscreen")
        self.fullscreen_btn.clicked.connect(self.fullscreen_clicked.emit)
        toolbar.addWidget(self.fullscreen_btn)
        layout.addLayout(toolbar)

        self.view = QWebEngineView()
        # Defense-in-depth: never let the WebEngine view's own size hint
        # push the top-level window's computed minimum size larger once
        # real page content (the Ruffle player) is loaded into it.
        self.view.setMinimumSize(1, 1)
        layout.addWidget(self.view, 1)

        # Connected once (not per load_swf call) so we never stack duplicate
        # download handlers on the profile as files get loaded repeatedly.
        self.view.page().profile().downloadRequested.connect(self._on_download_requested)

    def has_active_recording(self) -> bool:
        return self._recording

    def set_fullscreen_label(self, is_fullscreen: bool) -> None:
        self.fullscreen_btn.setText("Exit Fullscreen" if is_fullscreen else "Fullscreen")

    def refresh_record_enabled(self, export_valid: bool) -> None:
        if self.server is not None:
            self.record_btn.setEnabled(export_valid and not self._recording)

    def load_swf(
        self,
        swf_path: Path,
        audio_quality_key: str,
        export_mode: str,
        audio_format: str,
        output_path: Path,
        resolution_key: str = "1080p (1920x1080)",
    ) -> None:
        self.shutdown()

        self.audio_quality_key = audio_quality_key
        self.export_mode = export_mode
        self.audio_format = audio_format
        self.output_path = output_path
        self.download_dir = Path(tempfile.mkdtemp(prefix="swf2mp4_dl_"))

        try:
            meta = converter.read_swf_metadata(swf_path, log=lambda m: None)
            # Recording resolution - kept fixed/deliberate regardless of the
            # live panel's display size (see CaptureServer/harness: the
            # on-screen player is responsive, but pinned to exactly this
            # size only for the duration of an actual recording).
            width, height = converter.resolve_target_size(meta, resolution_key)
        except Exception:
            width, height = 1920, 1080

        try:
            self.server = interactive_capture.CaptureServer(swf_path, width, height)
        except Exception as exc:  # noqa: BLE001
            QMessageBox.critical(self, "Could not start capture", str(exc))
            self.status_label.setText(f"Error: {exc}")
            self.record_btn.setEnabled(False)
            return

        self.view.load(QUrl(self.server.url))
        self.clear_btn.setEnabled(True)
        self.refresh_record_enabled(self.audio_controls.export_mode() is not None)
        self.status_label.setText(
            f"{swf_path.name} - click Start Recording, then click the movie to begin playback "
            "(Flash content needs a click to unlock audio) - interact freely after that."
        )

    def on_toggle_record(self) -> None:
        if not self._recording:
            self.view.page().runJavaScript("startRecording()", self._on_start_result)
        else:
            self.record_btn.setEnabled(False)
            self.status_label.setText("Finishing recording...")
            self.view.page().runJavaScript("stopRecording()", lambda r: None)

    def _on_start_result(self, result) -> None:
        if result == "recording":
            self._recording = True
            self.record_btn.setText("Stop && Save")
            self.status_label.setText("Recording - interact with the cartoon now.")
            self.recording_started.emit()
        else:
            QMessageBox.warning(self, "Could not start recording", f"Player said: {result}")

    def _on_download_requested(self, download) -> None:
        if self.download_dir is None:
            return
        download.setDownloadDirectory(str(self.download_dir))
        download.setDownloadFileName("capture.webm")
        download.isFinishedChanged.connect(lambda: self._on_download_finished(download))
        download.accept()

    def _on_download_finished(self, download) -> None:
        if not download.isFinished():
            return
        webm_path = self.download_dir / "capture.webm"
        self.status_label.setText("Transcoding...")
        log_lines: list[str] = []
        # Quality/Export Video/Export Audio/Audio Format are read live here
        # (rather than cached at load_swf() time) because they're pure
        # post-hoc ffmpeg options - the user can legitimately change their
        # mind about them any time up until the actual transcode, unlike
        # the recording resolution which is already baked into the capture
        # that just finished.
        quality_key = self.quality_key_getter()
        export_mode = self.audio_controls.export_mode() or self.export_mode
        audio_format = self.audio_controls.audio_format_key()
        audio_quality_key = self.audio_controls.audio_quality_key()
        self.output_path = self.output_path.with_suffix(_output_extension(export_mode, audio_format))
        try:
            converter.transcode_capture(
                webm_path,
                self.output_path,
                quality_key,
                log=log_lines.append,
                audio_quality_key=audio_quality_key,
                export_mode=export_mode,
                audio_format=audio_format,
            )
            self.status_label.setText(f"Saved -> {self.output_path}")
            self.capture_saved.emit()
            QMessageBox.information(self, "Saved", f"Interactive capture saved to:\n{self.output_path}")
        except Exception as exc:  # noqa: BLE001
            detail = "\n".join(log_lines[-15:])
            message = f"{exc}\n\n{detail}" if detail else str(exc)
            self.capture_failed.emit()
            QMessageBox.warning(self, "Transcode failed", message)
        self._recording = False
        self.refresh_record_enabled(self.audio_controls.export_mode() is not None)
        self.record_btn.setText("Start Recording")

    def shutdown(self) -> None:
        if self.server:
            self.server.stop()
            self.server = None
        if self.download_dir:
            shutil.rmtree(self.download_dir, ignore_errors=True)
            self.download_dir = None
        self._recording = False

    def request_clear(self) -> bool:
        """Confirm-then-clear entry point used by both the panel's own
        Clear Monitor button and MainWindow's Clear List. Returns False
        (and does nothing) if the user declines to discard an in-progress
        recording."""
        if self._recording:
            reply = QMessageBox.question(
                self,
                "Recording in progress",
                "A recording is currently in progress. Clearing the monitor will discard it. Continue?",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            )
            if reply != QMessageBox.StandardButton.Yes:
                return False
        self.clear()
        self.cleared.emit()
        return True

    def clear(self) -> None:
        """Stop whatever's loaded/playing and reset to an empty state.
        shutdown() alone isn't enough - it only tears down the Python-side
        HTTP server, but an already-loaded page keeps running in the
        QWebEngineView regardless of whether its origin server is still up,
        so this also explicitly navigates away to actually stop it."""
        self.shutdown()
        self.view.setUrl(QUrl("about:blank"))
        self.output_path = None
        self.clear_btn.setEnabled(False)
        self.record_btn.setEnabled(False)
        self.record_btn.setText("Start Recording")
        self.status_label.setText("Nothing loaded. Select a file in the list to load it here.")


class FileListTable(QTableWidget):
    """A QTableWidget where double-clicking empty space (not an existing
    row) is treated as "add files" instead of doing nothing."""

    empty_area_double_clicked = Signal()

    def mouseDoubleClickEvent(self, event) -> None:
        if self.itemAt(event.position().toPoint()) is None:
            self.empty_area_double_clicked.emit()
        else:
            super().mouseDoubleClickEvent(event)


class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("SWFT")
        # Explicitly requesting the native macOS fullscreen button
        # (Qt.WindowType.WindowFullscreenButtonHint) was tried here and
        # made things worse - it caused native fullscreen to push the
        # window frame outside the monitor. Reverted; the app's own
        # in-app Fullscreen button (on the Source Monitor toolbar) covers
        # the same practical need without touching the OS window manager.
        self.resize(1200, 780)
        self.setAcceptDrops(True)

        self.input_files: list[Path] = []
        self.file_statuses: list[str] = []
        self.output_dir: Path | None = None
        self._loaded_monitor_path: Path | None = None

        # Single shared control set - governs whatever the live source
        # monitor records.
        self.audio_controls = AudioExportControls(on_validity_changed=self._on_export_validity_changed)

        # --- Source Monitor: permanent central widget. Its own toolbar
        # (Start Recording / Fullscreen) is never hidden by anything, so
        # there's always a way back out of Fullscreen mode. ---
        self.capture_panel = InteractiveCapturePanel(
            audio_controls=self.audio_controls,
            quality_key_getter=lambda: self.quality_combo.currentData(),
            parent=self,
        )
        self.capture_panel.fullscreen_clicked.connect(self.on_toggle_fullscreen)
        self.capture_panel.cleared.connect(self._on_monitor_cleared)
        self.capture_panel.recording_started.connect(lambda: self._set_status_for_loaded("processing"))
        self.capture_panel.capture_saved.connect(lambda: self._set_status_for_loaded("completed"))
        self.capture_panel.capture_failed.connect(lambda: self._set_status_for_loaded("pending"))
        self.capture_panel.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        # Belt-and-suspenders: this is the actual widget the splitter
        # queries for a minimum size, so pin it directly too.
        self.capture_panel.setMinimumSize(1, 1)
        # Loading a SWF has been observed to push the window off-screen
        # mid-session (not just at startup) - re-validate after every load
        # completes, not only once in _restore_layout().
        self.capture_panel.view.loadFinished.connect(self._ensure_window_on_screen)

        central = QWidget()
        central_layout = QVBoxLayout(central)
        central_layout.setContentsMargins(6, 6, 6, 6)

        # The "slider to make the list big or small" lives between the
        # monitor and the file list - QSplitter collapses a pane natively
        # when its handle is dragged to the edge, no custom widgets needed.
        self.file_list_widget = self._build_file_list_widget()
        self.top_splitter = QSplitter(Qt.Orientation.Horizontal)
        self.top_splitter.addWidget(self.capture_panel)
        self.top_splitter.addWidget(self.file_list_widget)
        self.top_splitter.setSizes([800, 400])
        # QWebEngineView renders via its own native compositor surface,
        # which can occlude a default-width (~4px) handle right at the
        # boundary and make it hard to grab - worse while the movie inside
        # it is actively playing/repainting. Widen the handle and make it
        # visible so there's real margin to grab reliably.
        self.top_splitter.setHandleWidth(10)
        self.top_splitter.setStyleSheet(
            "QSplitter::handle { background-color: palette(mid); }"
            "QSplitter::handle:hover { background-color: palette(highlight); }"
        )

        self.controls_widget = self._build_controls_widget()

        central_layout.addWidget(self.top_splitter, 6)
        central_layout.addWidget(self.controls_widget, 0)

        self.setCentralWidget(central)

        self._fullscreen = False
        exit_fullscreen_shortcut = QShortcut(QKeySequence("Esc"), self)
        exit_fullscreen_shortcut.activated.connect(self._exit_fullscreen_if_active)

        self._selection_timer = QTimer(self)
        self._selection_timer.setSingleShot(True)
        self._selection_timer.setInterval(250)
        self._selection_timer.timeout.connect(self._load_selected_into_monitor)

        self._restore_layout()

    # -- Fixed layout construction (Sketch B: monitor on top, controls strip,
    # file list + log side by side underneath) --
    def _build_file_list_widget(self) -> QWidget:
        widget = QWidget()
        layout = QVBoxLayout(widget)

        toolbar = QHBoxLayout()
        add_files_btn = QPushButton("Add Files...")
        add_files_btn.clicked.connect(self.on_add_files)
        add_folder_btn = QPushButton("Add Folder...")
        add_folder_btn.clicked.connect(self.on_add_folder)
        remove_btn = QPushButton("Remove Selected")
        remove_btn.clicked.connect(self.on_remove_selected)
        clear_btn = QPushButton("Clear List")
        clear_btn.clicked.connect(self.on_clear)
        toolbar.addWidget(add_files_btn)
        toolbar.addWidget(add_folder_btn)
        toolbar.addWidget(remove_btn)
        toolbar.addWidget(clear_btn)
        layout.addLayout(toolbar)

        # Double-clicking anywhere in the list - an existing row or empty
        # space below it - adds files, same as the Add Files... button.
        self.table = FileListTable(0, 1)
        self.table.setHorizontalHeaderLabels(["File"])
        self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        self.table.doubleClicked.connect(lambda _: self.on_add_files())
        self.table.empty_area_double_clicked.connect(self.on_add_files)
        self.table.itemSelectionChanged.connect(self._on_selection_changed)
        remove_shortcut = QShortcut(QKeySequence.StandardKey.Delete, self.table)
        remove_shortcut.setContext(Qt.ShortcutContext.WidgetShortcut)
        remove_shortcut.activated.connect(self.on_remove_selected)
        layout.addWidget(self.table)

        out_row = QHBoxLayout()
        self.output_label = QLabel("Output folder: (same as source, in a 'Converted' subfolder)")
        out_row.addWidget(self.output_label, 1)
        out_btn = QPushButton("Choose Output Folder...")
        out_btn.clicked.connect(self.on_choose_output)
        out_row.addWidget(out_btn)
        layout.addLayout(out_row)

        return widget

    def _build_controls_widget(self) -> QWidget:
        widget = QWidget()
        layout = QVBoxLayout(widget)
        layout.setContentsMargins(0, 0, 0, 0)

        quality_row = QHBoxLayout()
        quality_row.addWidget(QLabel("Quality:"))
        self.quality_combo = QComboBox()
        for key, preset in converter.QUALITY_PRESETS.items():
            self.quality_combo.addItem(preset.name, userData=key)
        quality_row.addWidget(self.quality_combo)
        quality_row.addWidget(QLabel("Resolution:"))
        self.resolution_combo = QComboBox()
        for key in converter.RESOLUTION_PRESETS:
            self.resolution_combo.addItem(key, userData=key)
        self.resolution_combo.setCurrentText("1080p (1920x1080)")
        self.resolution_combo.currentIndexChanged.connect(self._on_resolution_changed)
        quality_row.addWidget(self.resolution_combo)
        self.audio_controls.add_to_layout(quality_row)
        quality_row.addStretch(1)
        layout.addLayout(quality_row)

        return widget

    # -- Layout persistence: only window geometry and the Monitor/List
    # splitter position are worth remembering - fullscreen state is
    # deliberately never saved, so every launch starts in the normal layout
    # no matter what (and collapsing the File List is just wherever its
    # splitter handle happens to be, so it's covered by the same key). --
    def _restore_layout(self) -> None:
        settings = QSettings()
        geometry = settings.value("mainWindowGeometry")
        if geometry is not None:
            self.restoreGeometry(geometry)
            if not self._fits_on_a_screen(self.frameGeometry()):
                # Saved geometry is from a monitor arrangement that no
                # longer exists (e.g. an external display got disconnected)
                # - restoring it would leave part or all of the window
                # off-screen. Fall back to a sane default instead.
                self.resize(1200, 780)
                self._center_on_primary_screen()
        top_state = settings.value("topSplitterState")
        if top_state is not None:
            self.top_splitter.restoreState(top_state)

    @staticmethod
    def _fits_on_a_screen(rect) -> bool:
        return any(screen.availableGeometry().intersects(rect) for screen in QGuiApplication.screens())

    def _center_on_primary_screen(self) -> None:
        screen_geo = QGuiApplication.primaryScreen().availableGeometry()
        frame = self.frameGeometry()
        frame.moveCenter(screen_geo.center())
        self.move(frame.topLeft())

    def _ensure_window_on_screen(self, *_args) -> None:
        if not self._fits_on_a_screen(self.frameGeometry()):
            self.resize(1200, 780)
            self._center_on_primary_screen()

    # -- Fullscreen (expand monitor within the window) --
    def on_toggle_fullscreen(self) -> None:
        self._fullscreen = not self._fullscreen
        self.file_list_widget.setVisible(not self._fullscreen)
        self.controls_widget.setVisible(not self._fullscreen)
        self.capture_panel.set_fullscreen_label(self._fullscreen)

    def _exit_fullscreen_if_active(self) -> None:
        if self._fullscreen:
            self.on_toggle_fullscreen()

    # -- Drag and drop --
    def dragEnterEvent(self, event: QDragEnterEvent) -> None:
        if event.mimeData().hasUrls():
            event.acceptProposedAction()

    def dropEvent(self, event: QDropEvent) -> None:
        paths = [Path(u.toLocalFile()) for u in event.mimeData().urls()]
        swfs: list[Path] = []
        for p in paths:
            if p.is_dir():
                swfs += sorted(p.rglob("*.swf"))
            elif p.suffix.lower() == ".swf":
                swfs.append(p)
        self._add_files(swfs)

    # -- Buttons --
    def on_add_files(self) -> None:
        files, _ = QFileDialog.getOpenFileNames(self, "Select SWF files", "", "Flash files (*.swf)")
        self._add_files([Path(f) for f in files])

    def on_add_folder(self) -> None:
        folder = QFileDialog.getExistingDirectory(self, "Select folder of SWF files")
        if folder:
            self._add_files(sorted(Path(folder).rglob("*.swf")))

    def on_clear(self) -> None:
        if not self.capture_panel.request_clear():
            return  # user declined to discard the in-progress recording - leave the list alone too
        self.input_files.clear()
        self.file_statuses.clear()
        self.table.setRowCount(0)
        self._loaded_monitor_path = None

    def on_remove_selected(self) -> None:
        rows = sorted({idx.row() for idx in self.table.selectedIndexes()}, reverse=True)
        if not rows:
            return
        removed_paths = [self.input_files[r] for r in rows]
        if self._loaded_monitor_path in removed_paths and self.capture_panel.has_active_recording():
            reply = QMessageBox.question(
                self,
                "Recording in progress",
                "A recording is currently in progress for a file you're removing. "
                "Removing it will discard the recording. Continue?",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            )
            if reply != QMessageBox.StandardButton.Yes:
                return
        for row in rows:
            del self.input_files[row]
            del self.file_statuses[row]
            self.table.removeRow(row)
        if self._loaded_monitor_path in removed_paths:
            self.capture_panel.clear()
            self._loaded_monitor_path = None

    def _on_monitor_cleared(self) -> None:
        self._loaded_monitor_path = None

    def on_choose_output(self) -> None:
        folder = QFileDialog.getExistingDirectory(self, "Select output folder")
        if folder:
            self.output_dir = Path(folder)
            self.output_label.setText(f"Output folder: {folder}")

    # -- Source monitor auto-load on selection --
    def _on_selection_changed(self) -> None:
        self._selection_timer.start()

    def _load_selected_into_monitor(self) -> None:
        row = self.table.currentRow()
        if row < 0 or row >= len(self.input_files):
            return
        swf_path = self.input_files[row]
        if swf_path == self._loaded_monitor_path:
            return
        self._load_monitor(swf_path)

    def _on_resolution_changed(self) -> None:
        # Resolution is baked into the live capture pipeline at load time
        # (it sizes the actual recording canvas), unlike Quality/Export
        # Video/Export Audio/Audio Format which are read live at Stop &
        # Save - so picking up a new Resolution requires reloading the
        # monitor. Only do this if nothing would be discarded by it.
        if self._loaded_monitor_path is None or self.capture_panel.has_active_recording():
            return
        self._load_monitor(self._loaded_monitor_path, force=True)

    def _load_monitor(self, swf_path: Path, force: bool = False) -> None:
        if not force and self.capture_panel.has_active_recording():
            reply = QMessageBox.question(
                self,
                "Recording in progress",
                "A recording is currently in progress in the source monitor. "
                "Loading a new file will discard it. Continue?",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            )
            if reply != QMessageBox.StandardButton.Yes:
                return

        export_mode = self.audio_controls.export_mode()
        if export_mode is None:
            return
        audio_format = self.audio_controls.audio_format_key()
        out_dir = self.output_dir if self.output_dir else swf_path.parent / "Converted"
        ext = _output_extension(export_mode, audio_format)
        out_path = out_dir / (swf_path.stem + "_interactive" + ext)
        audio_quality_key = self.audio_controls.audio_quality_key()

        resolution_key = self.resolution_combo.currentData()

        self._loaded_monitor_path = swf_path
        self.capture_panel.load_swf(swf_path, audio_quality_key, export_mode, audio_format, out_path, resolution_key)

    def _add_files(self, files: list[Path]) -> None:
        for f in files:
            if f in self.input_files:
                continue
            self.input_files.append(f)
            self.file_statuses.append("pending")
            row = self.table.rowCount()
            self.table.insertRow(row)
            self.table.setItem(row, 0, QTableWidgetItem(str(f)))

    _STATUS_COLORS = {"processing": QColor("#e67e22"), "completed": QColor("#27ae60")}

    def _set_row_status(self, row: int, status: str) -> None:
        self.file_statuses[row] = status
        item = self.table.item(row, 0)
        if item is None:
            return
        item.setData(Qt.ItemDataRole.ForegroundRole, self._STATUS_COLORS.get(status))

    def _set_status_for_loaded(self, status: str) -> None:
        if self._loaded_monitor_path is None:
            return
        try:
            row = self.input_files.index(self._loaded_monitor_path)
        except ValueError:
            return
        self._set_row_status(row, status)

    def _on_export_validity_changed(self, valid: bool) -> None:
        if hasattr(self, "capture_panel"):
            self.capture_panel.refresh_record_enabled(valid)

    def closeEvent(self, event) -> None:
        settings = QSettings()
        settings.setValue("mainWindowGeometry", self.saveGeometry())
        settings.setValue("topSplitterState", self.top_splitter.saveState())
        self.capture_panel.shutdown()
        super().closeEvent(event)


def main() -> None:
    runtime_paths.fix_macos_webengine_helper()
    app = QApplication(sys.argv)
    app.setOrganizationName("SWFT")
    app.setApplicationName("SWFT")
    icon_path = runtime_paths.icon_path()
    if icon_path.exists():
        app.setWindowIcon(QIcon(str(icon_path)))
    win = MainWindow()
    win.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
