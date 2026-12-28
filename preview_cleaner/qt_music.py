"""Persistent Qt notes and service-collection workspaces."""
from copy import deepcopy
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import uuid

from PySide6.QtCore import Qt, Signal, QTimer, QRectF
from PySide6.QtGui import QColor, QPen
from PySide6.QtWidgets import (QWidget, QDialog, QVBoxLayout, QHBoxLayout, QLineEdit,
    QPlainTextEdit, QCheckBox, QDoubleSpinBox, QComboBox, QListWidget, QListWidgetItem,
    QAbstractItemView, QTabWidget, QStackedWidget, QFormLayout, QScrollArea, QFileDialog, QMessageBox)
from .qt_prepare import label, button, ScoreView, Emblem
from .qt_common import DeferredDrops, JobRunner, image_from_result, warn, choose_save
from .core import CleanerError
from .music_library import asset_path, new_set, validate_model, validate_note, selected_pages, page_text
from .pdf_layout import map_rect, export_options
from .ui_helpers import count_label


class SongList(QListWidget):
    reordered = Signal()
    files = Signal(list)

    def __init__(self, *, music=False, multiple=True):
        super().__init__()
        self.drops = DeferredDrops(self, multiple=multiple, music=music, combine=True)
        self.drops.ready.connect(self.files)
        self.setDragDropMode(QAbstractItemView.DragDropMode.InternalMove)
        self.setDefaultDropAction(Qt.DropAction.MoveAction)

    def dragEnterEvent(self, event):
        if event.mimeData().hasUrls():
            self.drops.handle(event)
        else:
            super().dragEnterEvent(event)

    def dragMoveEvent(self, event):
        if event.mimeData().hasUrls():
            self.drops.handle(event)
        else:
            super().dragMoveEvent(event)

    def dropEvent(self, event):
        if event.mimeData().hasUrls():
            self.drops.handle(event, drop=True)
        else:
            # Qt changes the current row while moving items. Reconcile only the final order.
            blocked = self.blockSignals(True)
            try:
                super().dropEvent(event)
            finally:
                self.blockSignals(blocked)
            self.reordered.emit()

    def checked_order(self, rows, key):
        order = [self.item(i).data(Qt.ItemDataRole.UserRole) for i in range(self.count())]
        if len(order) != len(rows) or set(order) != {row[key] for row in rows}:
            return None
        return order


class NoteView(ScoreView):
    point_clicked = Signal(float, float)
    moved = Signal(float, float)

    def __init__(self):
        super().__init__()
        self.start = None
        self.drag_note = False
        self.outline = None
        self.rect = QRectF()

    def point(self, position):
        point = self.mapToScene(position)
        if self.rect.isEmpty() or not self.rect.contains(point):
            return None
        return point.x() / self.rect.width(), point.y() / self.rect.height()

    def mousePressEvent(self, event):
        if event.button() != Qt.MouseButton.LeftButton:
            super().mousePressEvent(event)
            return
        self.cancel_drag()
        self.start = self.point(event.position().toPoint())
        if self.start:
            self.point_clicked.emit(*self.start)
            event.accept()
        else:
            super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        point = self.point(event.position().toPoint())
        if self.start and point and self.drag_note and self.outline is not None:
            self.outline.setPos((point[0] - self.start[0]) * self.rect.width(),
                                (point[1] - self.start[1]) * self.rect.height())
            event.accept()
        else:
            super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton and self.start:
            start = self.start
            point = self.point(event.position().toPoint()) if self.drag_note else None
            self.cancel_drag()
            if point:
                self.moved.emit(point[0] - start[0], point[1] - start[1])
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def cancel_drag(self):
        self.start = None
        self.drag_note = False
        if self.outline is not None:
            self.outline.setPos(0, 0)

    def clear_page(self):
        self.cancel_drag()
        self.outline = None
        self.rect = QRectF()
        self.scene().clear()

    def set_image(self, pixmap):
        self.scene().addPixmap(pixmap)
        self.rect = QRectF(0, 0, pixmap.width(), pixmap.height())
        self.scene().setSceneRect(self.rect)
        self.fit()

    def select_rect(self, rect):
        if self.outline is not None:
            self.scene().removeItem(self.outline)
            self.outline = None
        if rect is not None and not self.rect.isEmpty():
            x, y, w, h = rect
            self.outline = self.scene().addRect(x*self.rect.width(), y*self.rect.height(),
                w*self.rect.width(), h*self.rect.height(), QPen(QColor('#2e6253'), 2))


class MusicWorkspace(QWidget):
    def __init__(self, shell, kind):
        super().__init__()
        self.shell, self.kind = shell, kind
        self.storage = TemporaryDirectory(prefix='cantus-music-')
        self.session = self.storage.name
        self.snapshots = {}
        self.model = new_set(kind)
        self.saved_model = self.model
        self.project_path = self.project_hash = None
        self.track_index = None
        self.note_id = None
        self.page = 0
        self.dirty = self.editing = self.loading = self.placing = False
        self.revision = 0
        self.history = []
        self.approved_model = None
        self.runner = JobRunner(shell, self)
        self.runner.failure.connect(self.failure)
        self.runner.progress.connect(lambda text: self.status.setText(text))
        self.runner.changed.connect(self.busy_changed)
        self.build()
        self.load_fields()

    def build(self):
        outer = QVBoxLayout(self)
        outer.setContentsMargins(22, 20, 22, 14)
        head = QHBoxLayout()
        head.addStretch()
        self.saved = label('New project', 'muted')
        head.addWidget(self.saved)
        outer.addLayout(head)
        tools = QHBoxLayout()
        self.project_controls = []
        for text, action in [('New', self.new), ('Open project…', self.open_project),
                             ('Open file…' if self.kind == 'practice' else 'Add files…', self.choose_pdfs), ('Undo', self.undo)]:
            control = button(text, action)
            self.project_controls.append(control)
            tools.addWidget(control)
        tools.addWidget(label('Title', 'muted'))
        self.title = QLineEdit()
        tools.addWidget(self.title, 1)
        outer.addLayout(tools)
        self.body = QWidget()
        body = QHBoxLayout(self.body)
        body.setContentsMargins(0, 12, 0, 12)
        left = QWidget()
        left.setFixedWidth(210)
        left_layout = QVBoxLayout(left)
        left_layout.setContentsMargins(0, 0, 0, 0)
        left_layout.addWidget(label('SONGS' if self.kind == 'service' else 'DOCUMENT', 'section'))
        self.tracks = SongList(music=True, multiple=self.kind == 'service')
        self.tracks.currentRowChanged.connect(self.select_track)
        self.tracks.reordered.connect(self.reorder)
        self.tracks.files.connect(self.add_paths)
        left_layout.addWidget(self.tracks, 1)
        actions = QHBoxLayout()
        for text, cb in [('↑', lambda: self.move(-1)), ('↓', lambda: self.move(1)), ('Remove', self.remove_track)]:
            actions.addWidget(button(text, cb, 'quiet'))
        self.track_actions = QWidget()
        self.track_actions.setLayout(actions)
        left_layout.addWidget(self.track_actions)
        hint = label('Drop PDFs or images here.', 'muted')
        hint.setWordWrap(True)
        left_layout.addWidget(hint)
        body.addWidget(left)
        self.left = left
        center = QVBoxLayout()
        self.view = NoteView()
        self.view.point_clicked.connect(self.page_click)
        self.view.moved.connect(self.move_note)
        self.stage=QStackedWidget()
        empty=QWidget();content=QVBoxLayout(empty);content.addStretch()
        content.addWidget(Emblem(), 0, Qt.AlignmentFlag.AlignHCenter)
        title=label('Add notes to your music' if self.kind=='practice' else 'Arrange your service','title')
        title.setAlignment(Qt.AlignmentFlag.AlignCenter);title.setWordWrap(True);content.addWidget(title)
        hint=label('Use Open file above or drop a file into the list.' if self.kind=='practice' else 'Use Add files above or drop songs into the list.','muted')
        hint.setAlignment(Qt.AlignmentFlag.AlignCenter);hint.setWordWrap(True);content.addWidget(hint)
        content.addStretch();self.stage.addWidget(empty);self.stage.addWidget(self.view)
        center.addWidget(self.stage, 1)
        nav = QHBoxLayout()
        nav.addWidget(button('←', lambda: self.go(-1), 'quiet'))
        self.page_label = label('No document', 'muted')
        nav.addWidget(self.page_label)
        nav.addWidget(button('→', lambda: self.go(1), 'quiet'))
        nav.addStretch()
        nav.addWidget(button('−', lambda: self.view.zoom(1/1.2), 'quiet'))
        nav.addWidget(button('+', lambda: self.view.zoom(1.2), 'quiet'))
        nav.addWidget(button('Fit', self.view.fit, 'quiet'))
        nav.addWidget(button('Expand', self.expand, 'quiet'))
        self.navigation = QWidget()
        self.navigation.setLayout(nav)
        center.addWidget(self.navigation)
        body.addLayout(center, 1)
        self.inspector = QTabWidget()
        self.inspector.setFixedWidth(280)
        self.song_title, self.pages = QLineEdit(), QLineEdit()
        self.section = QComboBox()
        self.section.setEditable(True)
        self.section.setInsertPolicy(QComboBox.InsertPolicy.NoInsert)
        self.section.addItems([
            '', 'Entrance', 'Penitential Act', 'Kyrie', 'Gloria',
            'Responsorial Psalm', 'Gospel Acclamation', 'Offertory', 'Sanctus',
            'Memorial Acclamation', 'Great Amen', "Lord’s Prayer", 'Agnus Dei',
            'Communion', 'Thanksgiving', 'Recessional',
        ])
        self.section.lineEdit().setPlaceholderText('Choose or type…')
        self.section.setToolTip('Choose a liturgical part or type your own.')
        song = QWidget()
        form = QFormLayout(song)
        form.addRow('Song title', self.song_title)
        form.addRow('Liturgical part', self.section)
        form.addRow('Keep pages', self.pages)
        self.pages.setPlaceholderText('All pages')
        self.pages.setToolTip('Leave blank to include all pages.')
        form.addRow(button('Organize / crop pages…', self.organize))
        form.addRow(button('Apply song / pages', self.apply_and_render, 'primary'))
        self.inspector.addTab(song, 'Song')
        notes = QWidget()
        nf = QVBoxLayout(notes)
        self.notes = QListWidget()
        self.notes.setMaximumHeight(130)
        self.notes.currentRowChanged.connect(self.select_note)
        nf.addWidget(self.notes)
        note_buttons = QHBoxLayout()
        note_buttons.addWidget(button('Place note', self.place_note))
        delete_button = button('Delete', self.delete_note, 'quiet')
        note_buttons.addWidget(delete_button)
        nf.addLayout(note_buttons)
        self.note_text = QPlainTextEdit()
        self.note_text.setPlaceholderText('Select a note or place one on the page.')
        self.note_text.setMaximumHeight(130)
        nf.addWidget(self.note_text)
        self.print_note = QCheckBox('Include in PDF / print')
        nf.addWidget(self.print_note)
        self.scope = label('', 'muted')
        nf.addWidget(self.scope)
        dims = QFormLayout()
        self.note_size = QDoubleSpinBox(); self.note_size.setRange(8,40)
        self.note_width = QDoubleSpinBox(); self.note_width.setRange(1,100)
        self.note_height = QDoubleSpinBox(); self.note_height.setRange(1,100)
        for title, control in [('Text size', self.note_size), ('Width %', self.note_width), ('Height %', self.note_height)]:
            dims.addRow(title, control)
        nf.addLayout(dims)
        apply_button = button('Apply note', self.apply_and_render, 'primary')
        nf.addWidget(apply_button)
        self.note_controls = (self.note_text, self.print_note, self.note_size,
                              self.note_width, self.note_height, delete_button, apply_button)
        nf.addStretch()
        scroll = QScrollArea(); scroll.setWidgetResizable(True); scroll.setWidget(notes)
        self.inspector.addTab(scroll, 'Notes')
        body.addWidget(self.inspector)
        outer.addWidget(self.body, 1)
        footer = QHBoxLayout()
        save = button('Save project', self.save_project)
        save_as = button('Save as…', lambda: self.save_project(save_as=True), 'quiet')
        footer.addWidget(save)
        footer.addWidget(save_as)
        footer.addStretch()
        self.cancel_button = button('Cancel', self.cancel, 'quiet')
        self.cancel_button.hide()
        footer.addWidget(self.cancel_button)
        self.layout_button = button('Export layout…', self.export_layout)
        self.export_button = button('Export PDF…', self.export, 'primary')
        self.project_controls.extend([save, save_as, self.layout_button, self.export_button])
        footer.addWidget(self.layout_button)
        footer.addWidget(self.export_button)
        outer.addLayout(footer)
        self.status = label('Original files stay unchanged.', 'muted')
        self.status.setWordWrap(True)
        outer.addWidget(self.status)
        for field in (self.title, self.song_title, self.pages):
            field.textChanged.connect(self.edited)
        self.section.currentTextChanged.connect(self.edited)
        self.note_text.textChanged.connect(self.edited)
        self.print_note.toggled.connect(self.edited)
        for field in (self.note_size, self.note_width, self.note_height):
            field.valueChanged.connect(self.edited)

    def track(self):
        return self.model['tracks'][self.track_index] if self.track_index is not None and self.track_index < len(self.model['tracks']) else None

    def note(self):
        return next((n for n in (self.track() or {}).get('notes', []) if n['id'] == self.note_id), None)

    def page_edit(self):
        return (self.track() or {}).get('page_edits', {}).get(str(self.page), {})

    def edited(self, *_):
        if not self.loading:
            self.revision += 1
            self.editing = True
            self.saved.setText('Unsaved changes')

    def refresh_saved_state(self):
        self.dirty = self.model != self.saved_model
        clean_label = 'Saved' if self.project_path else 'New project'
        self.saved.setText('Unsaved changes' if self.dirty or self.editing else clean_label)

    def apply_model(self, candidate):
        """Replace the model without mutating versions shared by Undo and the last save."""
        if candidate != self.model:
            self.revision += 1
            self.history.append(self.model)
            self.model = candidate
            self.approved_model = None
            if len(self.history) > 30:
                expired = self.history.pop(0)
                self.release_snapshots({track['asset'] for track in expired['tracks']})
        self.refresh_saved_state()

    def can_edit(self):
        # A replacement job cancels an old render. Merely inspecting a draft must not.
        return (not self.shell.closing and self.runner in self.shell.runners
                and (self.runner.job is None or self.runner.rendering))

    def commit(self):
        if not self.can_edit():
            return False
        if not self.editing:
            return True
        candidate = deepcopy(self.model)
        candidate['title'] = self.title.text().strip() or new_set(self.kind)['title']
        try:
            if self.track() is not None:
                track = candidate['tracks'][self.track_index]
                track['title'] = self.song_title.text().strip() or track['source_name']
                track['section'] = self.section.currentText().strip()
                track['pages'] = selected_pages(self.pages.text(), track['count'])
                if self.note():
                    note = next(n for n in track['notes'] if n['id'] == self.note_id)
                    note['text'] = self.note_text.toPlainText().strip()
                    note['size'], note['print'] = self.note_size.value(), self.print_note.isChecked()
                    # Display controls round dimensions and clamp cropped notes to 100%.
                    if self.dimensions() != self.loaded_dimensions:
                        edit = track.get('page_edits', {}).get(str(note['page']), {})
                        x,y,_,_ = map_rect(note['rect'], edit)
                        w,h = (value / 100 for value in self.dimensions())
                        note['rect'] = map_rect([min(x,1-w), min(y,1-h),w,h], edit, inverse=True)
                    validate_note(note, track['count'])
            validate_model(candidate)
            self.loaded_dimensions = self.dimensions()
            self.editing = False
            self.apply_model(candidate)
            if self.track():
                item = self.tracks.item(self.track_index)
                if item is not None and item.data(Qt.ItemDataRole.UserRole) == self.track()['id']:
                    item.setText(self.track_label(self.track()))
                self.refresh_notes()
            return True
        except Exception as exc:
            self.failure(str(exc))
            return False

    def apply_and_render(self):
        if self.commit():
            self.render()

    @staticmethod
    def track_label(track):
        section = f" · {track['section']}" if track['section'] else ''
        return f"{track['title']}\n{count_label(len(track['pages']))}{section}"

    def refresh_tracks(self):
        self.tracks.blockSignals(True)
        self.tracks.clear()
        for track in self.model['tracks']:
            item = QListWidgetItem(self.track_label(track))
            item.setData(Qt.ItemDataRole.UserRole, track['id'])
            self.tracks.addItem(item)
        self.tracks.setCurrentRow(self.track_index if self.track_index is not None else -1)
        self.tracks.blockSignals(False)

    def dimensions(self):
        return self.note_width.value(), self.note_height.value()

    def refresh_notes(self):
        self.notes.blockSignals(True)
        self.notes.clear()
        for note in (self.track() or {}).get('notes', []):
            private = '' if note['print'] else ' · Private'
            item = QListWidgetItem(f"p. {note['page']+1} · {note['text'][:35]}{private}")
            item.setData(Qt.ItemDataRole.UserRole, note['id'])
            self.notes.addItem(item)
            if note['id'] == self.note_id:
                self.notes.setCurrentItem(item)
        self.notes.blockSignals(False)

    def load_fields(self):
        self.loading = True
        self.title.setText(self.model['title'])
        track = self.track()
        self.inspector.setVisible(track is not None)
        self.navigation.setVisible(track is not None)
        self.track_actions.setVisible(track is not None)
        self.layout_button.setVisible(bool(self.model['tracks']))
        self.export_button.setVisible(bool(self.model['tracks']))
        for widget, value in ((self.song_title, track['title'] if track else ''),
                              (self.pages, page_text(track['pages']) if track else '')):
            widget.setText(value)
        self.section.setEditText(track['section'] if track else '')
        self.refresh_notes()
        note = self.note()
        for control in self.note_controls:
            control.setEnabled(note is not None)
        self.note_text.setPlainText(note['text'] if note else '')
        self.note_size.setValue(note['size'] if note else 14)
        self.print_note.setChecked(note['print'] if note else True)
        rect = map_rect(note['rect'], self.page_edit()) if note else [0,0,.5,.15]
        self.note_width.setValue(rect[2]*100); self.note_height.setValue(rect[3]*100)
        self.loaded_dimensions = self.dimensions()
        self.scope.setText(('Song note' if note['scope']=='song' else 'Service note') if note else '')
        self.loading = False
        self.editing = False
        self.draw_selection()

    def select_track(self, index):
        if self.loading or index == self.track_index or index < 0:
            return
        if not self.commit():
            self.refresh_tracks(); return
        self.track_index, self.page, self.note_id = index, 0, None
        self.placing = False
        self.load_fields(); self.render()

    def select_note(self, row):
        item = self.notes.item(row)
        if self.loading or item is None:
            return
        identity = item.data(Qt.ItemDataRole.UserRole)
        if identity == self.note_id:
            return
        if not self.commit():
            self.refresh_notes()
            return
        self.placing = False
        self.note_id = identity
        self.page = self.note()['page']
        self.load_fields(); self.render()

    def reorder(self):
        self.apply_order(self.tracks.checked_order(self.model['tracks'], 'id'))

    def move(self, delta):
        if not self.track():
            return
        order = [track['id'] for track in self.model['tracks']]
        target = self.track_index + delta
        if 0 <= target < len(order):
            order.insert(target, order.pop(self.track_index))
            self.apply_order(order)

    def apply_order(self, order):
        redraw = self.editing or self.runner.job is not None
        if order is None or not self.commit():
            self.refresh_tracks()
            return
        current = self.track()['id'] if self.track() else None
        by_id = {track['id']: track for track in self.model['tracks']}
        if order != list(by_id):
            self.apply_model(dict(self.model, tracks=[by_id[key] for key in order]))
            self.track_index = order.index(current) if current is not None else None
        self.refresh_tracks()
        if redraw:
            self.render()

    def remove_track(self):
        if not self.track() or not self.commit(): return
        tracks = self.model['tracks'].copy()
        tracks.pop(self.track_index)
        self.apply_model(dict(self.model, tracks=tracks))
        self.placing = False
        self.track_index = min(self.track_index,len(self.model['tracks'])-1) if self.model['tracks'] else None
        self.note_id=None; self.page=0; self.refresh_tracks(); self.load_fields(); self.render()

    def undo(self):
        if not self.can_edit() or not (self.editing or self.history):
            return
        self.revision += 1
        current = self.track()['id'] if self.track() else None
        if not self.editing:
            self.model = self.history.pop()
            self.approved_model = None
            self.release_snapshots()
        tracks = self.model['tracks']
        fallback = min(self.track_index or 0, len(tracks)-1) if tracks else None
        self.track_index = next((i for i, track in enumerate(tracks) if track['id'] == current), fallback)
        if not self.track() or self.track()['id'] != current:
            self.page = 0
            self.note_id = None
        elif not self.note():
            self.note_id = None
        self.placing = False
        self.refresh_tracks()
        self.load_fields()
        self.refresh_saved_state()
        self.render()

    def place_note(self):
        if self.track() and self.commit():
            self.placing=True; self.inspector.setCurrentIndex(1)
            if self.view.rect.isEmpty() and not self.runner.job:
                self.render()
            self.status.setText('Click on the page to place a note. Esc cancels placement.')

    def apply_note(self, note):
        candidate = deepcopy(self.model)
        notes = candidate['tracks'][self.track_index]['notes']
        for index, previous in enumerate(notes):
            if previous['id'] == note['id']:
                notes[index] = note
                break
        else:
            notes.append(note)
        try:
            validate_model(candidate)
        except CleanerError as exc:
            self.draw_selection()
            self.failure(str(exc))
            return False
        self.apply_model(candidate)
        self.note_id = note['id']
        self.load_fields()
        self.render()
        return True

    def page_click(self, x, y):
        if self.view.rect.isEmpty() or not self.track() or not self.commit(): return
        self.view.drag_note=False
        if self.placing:
            self.placing = False
            note = dict(id=uuid.uuid4().hex,page=self.page,text='New note',
                rect=map_rect([min(x,.5),min(y,.85),.5,.15],self.page_edit(),inverse=True),
                size=14,rotation=self.page_edit().get('rotation',0),scope='song' if self.kind=='practice' else 'service',print=True)
            if self.apply_note(note):
                self.note_text.setFocus()
                self.note_text.selectAll()
            return
        for note in reversed(self.track()['notes']):
            a,b,w,h=map_rect(note['rect'],self.page_edit())
            if note['page']==self.page and a<=x<=a+w and b<=y<=b+h:
                self.note_id=note['id']; self.inspector.setCurrentIndex(1); self.load_fields()
                self.view.drag_note=True; return
        self.note_id=None; self.load_fields()

    def move_note(self, dx, dy):
        if not self.note() or (abs(dx)+abs(dy)<.001): return
        if not self.can_edit(): return
        rect = self.note()['rect']
        x, y, w, h = map_rect(rect, self.page_edit())
        # A note wider than the crop can still move within the original page.
        left = max(0, min(1-w, x+dx)) if w <= 1 else x+dx
        top = max(0, min(1-h, y+dy)) if h <= 1 else y+dy
        x, y, _, _ = map_rect([left, top, w, h], self.page_edit(), inverse=True)
        w, h = rect[2:]
        moved = [max(0, min(1-w, x)), max(0, min(1-h, y)), w, h]
        if moved == rect:
            self.draw_selection()
            return
        self.apply_note(dict(self.note(), rect=moved))

    def draw_selection(self):
        self.view.select_rect(map_rect(self.note()['rect'],self.page_edit()) if self.note() and self.note()['page']==self.page else None)

    def delete_note(self):
        if self.note() and self.commit():
            tracks = self.model['tracks'].copy()
            notes = [n for n in self.track()['notes'] if n['id'] != self.note_id]
            tracks[self.track_index] = dict(self.track(), notes=notes)
            self.apply_model(dict(self.model, tracks=tracks))
            self.note_id=None; self.load_fields(); self.render()

    def go(self, delta):
        if self.track() and self.commit():
            self.page = max(0, min(self.track()['count']-1, self.page+delta))
            self.placing = False
            self.note_id = None
            self.load_fields(); self.render()

    def render(self, *, keep_status=False):
        if not self.can_edit(): return
        self.view.clear_page()
        if not self.track():
            if self.runner.job:
                self.runner.cancel()
            self.stage.setCurrentIndex(0)
            self.page_label.setText('No document'); return
        self.stage.setCurrentIndex(1)
        model, page, index = deepcopy(self.model), self.page, self.track_index
        if not self.placing and not keep_status:
            self.status.setText('Loading page…')

        def receive(result):
            if self.model != model or self.page != page or self.track_index != index:
                self.render(keep_status=keep_status)
                return
            self.view.set_image(image_from_result(result))
            self.draw_selection()
            if not self.placing and not keep_status:
                self.status.setText('Ready · Originals unchanged')

        track = self.track()
        omitted = ' · Omitted' if page not in track['pages'] else ''
        self.page_label.setText(f"{page + 1} / {track['count']}{omitted}")
        self.launch('library_render', receive, model=model, track=index, page=page, width=1200, height=1600)

    def release_snapshots(self, candidates=None):
        retained = {track['asset'] for model in [self.model, *self.history] for track in model['tracks']}
        for identity in (set(self.snapshots) if candidates is None else candidates) - retained:
            owned = self.snapshots.get(identity)
            if owned is None:
                continue
            path = asset_path(self.session, identity)
            try:
                if os.path.samestat(owned, path.lstat()):
                    path.unlink()
            except FileNotFoundError:
                pass
            except OSError:
                continue  # Retry at the next cleanup or when the workspace exits.
            del self.snapshots[identity]

    def adopt_snapshots(self, incoming, tracks):
        try:
            for identity in {track['asset'] for track in tracks}:
                source = asset_path(incoming, identity)
                target = asset_path(self.session, identity)
                info = source.stat()
                owned = self.snapshots.get(identity)
                if owned is not None and target.exists():
                    current = target.lstat()
                    if not os.path.samestat(owned, current):
                        raise CleanerError('A workspace snapshot was replaced. Reopen the project.')
                    if current.st_size == info.st_size and current.st_mtime_ns == owned.st_mtime_ns:
                        continue
                    source.replace(target)
                else:
                    os.link(source, target)
                self.snapshots[identity] = info
        except Exception:
            self.release_snapshots()
            raise

    def import_files(self, operation, callback, **options):
        # Only a validated result may leave this per-request directory.
        incoming = TemporaryDirectory(dir=self.session, prefix='import-')
        request = dict(operation=operation, session=incoming.name, **options)
        if not self.runner.start(request, lambda result: callback(result, incoming.name), cleanup=incoming.cleanup):
            incoming.cleanup()

    def launch(self, operation, callback, **options):
        return self.runner.start(dict(operation=operation,session=self.session,**options),callback)

    def choose_pdfs(self):
        if not self.can_edit():
            self.status.setText('Finish or cancel the current task first.')
            return
        revision = self.revision
        paths,_=QFileDialog.getOpenFileNames(self,'Add PDFs or images','','PDFs and images (*.pdf *.png *.jpg *.jpeg)')
        if not paths or not self.can_edit():
            return
        if self.revision != revision:
            self.status.setText('Project changed. Choose the files again.')
            return
        self.add_paths(paths)

    def add_paths(self, paths, confirmed=False, *, expected_hash=None, snapshot=None, on_imported=None):
        if not paths or not self.can_edit(): return
        if expected_hash is None and len(paths)==1 and Path(paths[0]).suffix.lower()=='.pcset':
            self.open_project(paths[0]); return
        if self.kind=='practice' and len(paths)!=1:
            self.failure('PDF notes opens one file. Use Service collection for multiple files.'); return
        practice = self.kind == 'practice'
        if practice and not confirmed and (self.model['tracks'] or self.editing or self.dirty):
            self.guard(lambda: self.add_paths(paths, True, expected_hash=expected_hash,
                                              snapshot=snapshot, on_imported=on_imported))
            return
        if not practice and not self.commit():
            return
        base = new_set(self.kind) if practice else self.model
        revision = self.revision

        def receive(result, incoming):
            if result['tracks']:
                if self.revision != revision:
                    self.status.setText('Project changed during import. Add the files again.')
                    return
                candidate = deepcopy(base)
                candidate['tracks'].extend(result['tracks'])
                if practice:
                    candidate['title'] = candidate['tracks'][0]['title']
                validate_model(candidate)
                self.adopt_snapshots(incoming, result['tracks'])
                if practice:
                    self.replace_project(candidate, dirty=True)
                else:
                    self.track_index = len(base['tracks'])
                    self.apply_model(candidate)
                    self.page = 0
                    self.note_id = None
                    self.placing = False
                    self.refresh_tracks()
                    self.load_fields()
                    self.render()
                if on_imported:
                    on_imported()
            if result['errors']: self.failure('\n'.join(result['errors']))
        self.import_files('library_import', receive, paths=list(map(str,paths)), current_model=base,
                          expected_hash=expected_hash, snapshot=snapshot, existing_session=self.session)

    def guard(self, action, *, after_save=None):
        if not self.can_edit():
            self.failure('Finish or cancel the current task first.'); return
        if self.dirty or self.editing:
            revision = self.revision
            answer=QMessageBox.question(self,'Save changes?','Save the editable project before continuing?',
                QMessageBox.StandardButton.Save|QMessageBox.StandardButton.Discard|QMessageBox.StandardButton.Cancel,
                QMessageBox.StandardButton.Save)
            if answer not in (QMessageBox.StandardButton.Save, QMessageBox.StandardButton.Discard):
                return
            if not self.can_edit(): return
            if self.revision != revision:
                self.status.setText('Project changed. Review your edits before continuing.')
                return
            if answer==QMessageBox.StandardButton.Save:
                self.save_project(after=after_save or action); return
        action()

    def replace_project(self, model, path=None, fingerprint=None, *, dirty=False):
        """Install a validated model without inheriting the previous project's edits."""
        self.revision += 1
        self.model = model
        self.saved_model = None if dirty else model
        self.project_path, self.project_hash = path, fingerprint
        self.track_index = 0 if model['tracks'] else None
        self.page = 0
        self.note_id = self.approved_model = None
        self.placing = False
        self.history.clear()
        self.release_snapshots()
        self.refresh_tracks()
        self.load_fields()
        self.refresh_saved_state()
        self.render()

    def new(self):
        self.guard(lambda: self.replace_project(new_set(self.kind)))

    def open_project(self, path=None):
        if not self.can_edit():
            return
        # The archive determines which tab will receive the project.
        revisions = {kind: workspace.revision for kind, workspace in self.shell.music.items()}
        if not isinstance(path,(str,Path)):
            path,_=QFileDialog.getOpenFileName(self,'Open project','','Music projects (*.pcset)')
        if not path or not self.can_edit():
            return

        def receive(result, incoming):
            model = result['model']
            kind = model['kind']
            if self.shell.music[kind].revision != revisions[kind]:
                self.status.setText('Destination project changed. Open the project again.')
                return
            target = self.shell.music_for(kind)

            def install():
                target.adopt_snapshots(incoming, model['tracks'])
                target.replace_project(model, str(path), result['project_hash'])

            # Saving may change the very archive being opened. Read it again only then.
            target.guard(install, after_save=lambda: target.open_project(path))

        self.import_files('library_open', receive, path=str(path))

    def save_project(self, destination=None, save_as=False, after=None):
        if not self.commit(): return False
        revision = self.revision
        if not isinstance(destination,(str,Path)): destination=None
        path=destination or (None if save_as else self.project_path)
        if not path: path=choose_save(self,'Save editable project',self.model['title']+'.pcset','pcset')
        if not path or not self.can_edit(): return False
        if self.revision != revision:
            self.status.setText('Project changed. Review your edits and save again.')
            return False
        # Let the worker check the original path without following a replacement link.
        replace_current = not save_as and self.project_path and Path(path) == Path(self.project_path)
        expected = self.project_hash if replace_current else None
        model = self.model

        def record_save(saved_path, fingerprint):
            self.project_path, self.project_hash = saved_path, fingerprint
            self.saved_model = model
            self.refresh_saved_state()

        def recover(job):
            if job.saved_project:
                record_save(*job.saved_project)

        def receive(result):
            record_save(result['outputs'][0], result['project_hash'])
            if self.revision != revision:
                self.status.setText('Earlier version saved. Review your newer edits.')
                return
            self.status.setText('Project saved · ' + self.project_path)
            if after: after()

        request = dict(operation='library_save', session=self.session, model=model,
                       destination=str(path), expected=expected)
        return self.runner.start(request, receive, on_cancel=recover)

    def export(self, destination=None):
        if not self.commit() or not self.model['tracks']: return
        if export_options(self.model)['image_quality']!='Original' and self.approved_model!=self.model:
            self.status.setText('Review the reduced-image output before exporting.'); self.export_layout(); return
        revision = self.revision
        path=destination if isinstance(destination,(str,Path)) else choose_save(self,'Export PDF',self.model['title']+'.pdf','pdf')
        if not path or not self.can_edit(): return
        if self.revision != revision:
            self.status.setText('Project changed. Review your edits and export again.')
            return
        self.launch('library_export',lambda result:self.status.setText('Exported '+result['outputs'][0]),model=self.model,destination=str(path))

    def organize(self):
        if self.track() and self.commit():
            from .qt_music_dialogs import PageOrganizer
            self.run_editor(PageOrganizer(self), reload_fields=True)

    def export_layout(self):
        if self.commit() and self.model['tracks']:
            from .qt_music_dialogs import ExportLayout
            self.run_editor(ExportLayout(self))

    def run_editor(self, dialog, *, reload_fields=False):
        result = dialog.exec()
        dialog.deleteLater()
        if self.shell.closing:
            return
        if reload_fields and result == QDialog.DialogCode.Accepted and not self.editing:
            self.load_fields()
        self.render()

    def expand(self):
        visible=self.left.isVisible()
        self.left.setVisible(not visible); self.inspector.setVisible(not visible)
        self.view.fit()

    def busy_changed(self):
        editable = self.can_edit()
        for control in self.project_controls:
            control.setEnabled(editable)
        self.body.setEnabled(editable)
        self.title.setEnabled(editable)
        self.cancel_button.setVisible(not editable)
        # Resume an interrupted preview only if the completed task left the page empty.
        if not self.runner.job and not self.runner.rendering and self.view.rect.isEmpty() and self.track():
            QTimer.singleShot(0, self.resume_page)

    def resume_page(self):
        if (not self.shell.closing and self.shell.tabs.currentWidget() is self
                and not self.runner.job and self.track() and self.view.rect.isEmpty()):
            self.render(keep_status=True)

    def cancel(self):
        saved=self.runner.cancel()
        self.status.setText('Cancelled.' + (' Files already saved: '+', '.join(saved) if saved else ''))

    def failure(self, text):
        self.status.setText(text); warn(self,text)

    def shutdown(self):
        self.tracks.drops.cancel()
        self.runner.shutdown()
        self.storage.cleanup()
