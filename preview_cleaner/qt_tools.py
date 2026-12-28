"""Native Qt batch export and independent Join / Split workspaces."""
from pathlib import Path
from tempfile import TemporaryDirectory
import base64
import unicodedata

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import (QDialog, QVBoxLayout, QHBoxLayout,
    QListWidgetItem, QComboBox, QLineEdit, QCheckBox, QFileDialog, QMessageBox, QInputDialog,
    QPlainTextEdit, QAbstractItemView)
from .qt_prepare import label, button, show_text_details
from .qt_music import SongList
from .qt_common import JobRunner, warn, choose_save
from .core import read_pdf, open_pdf, PasswordNeeded, save_new, CleanerError, validate_target
from .jobs import CleaningJob
from .assembly import split_ranges, part_name
from .ui_helpers import count_label


class PageTools(QDialog):
    def __init__(self,shell,mode):
        super().__init__(shell)
        self.shell,self.mode=shell,mode;self.rows=[]
        self.copies = TemporaryDirectory(prefix='cantus-pages-')
        self.setWindowTitle(('Join PDFs' if mode=='join' else 'Split PDF')+' — Cantus PDF')
        self.resize(980,660);self.setMinimumSize(800,560)
        self.runner=JobRunner(shell,self)
        self.task_revision = 0
        self.runner.failure.connect(self.failure)
        self.runner.progress.connect(lambda text:self.status.setText(text))
        root=QVBoxLayout(self)
        bar=QHBoxLayout()
        self.add_button = button('Add PDFs…', self.choose)
        bar.addWidget(self.add_button)
        self.file_controls=[]
        for text,cb in [('Remove',self.remove),('↑',lambda:self.move(-1)),('↓',lambda:self.move(1)),('Organize / crop…',self.organize)]:
            if mode=='split' and text in ('↑','↓'):continue
            control=button(text,cb);bar.addWidget(control)
            self.file_controls.append(control)
        bar.addStretch();root.addLayout(bar)
        content=QHBoxLayout();self.list=SongList(multiple=mode=='join');self.list.currentRowChanged.connect(self.select)
        self.list.files.connect(self.add_paths);self.list.reordered.connect(self.reorder);content.addWidget(self.list,1)
        self.preview=label('Choose a PDF to inspect.','muted');self.preview.setFixedWidth(240);self.preview.setAlignment(Qt.AlignmentFlag.AlignCenter);self.preview.setWordWrap(True);content.addWidget(self.preview)
        root.addLayout(content,1)
        if mode=='split':
            line=QHBoxLayout();self.split_mode=QComboBox();self.split_mode.addItems(['Every page','Every N pages','Custom ranges'])
            self.value=QLineEdit();self.value.setPlaceholderText('Example: 1–3; 4–8; 10')
            line.addWidget(self.split_mode);line.addWidget(self.value,1);root.addLayout(line)
            self.plan=QPlainTextEdit();self.plan.setReadOnly(True);self.plan.setMaximumHeight(120);root.addWidget(self.plan)
            self.split_values = {}
            self.active_mode = self.split_mode.currentText()
            self.split_mode.currentTextChanged.connect(self.change_split_mode)
            self.value.textChanged.connect(self.update_plan)
        self.status=label('Add PDFs or drop files into the list.','muted');self.status.setWordWrap(True);root.addWidget(self.status)
        actions=QHBoxLayout();actions.addWidget(button('Close',self.close));actions.addStretch()
        self.saved_paths = []
        self.saved_button = button('Saved files…', self.show_saved, 'quiet')
        self.saved_button.hide()
        actions.addWidget(self.saved_button)
        self.cancel_button=button('Cancel task',self.cancel,'quiet');actions.addWidget(self.cancel_button)
        self.export_button=button('Join and save…' if mode=='join' else 'Split and save…',self.export,'primary');actions.addWidget(self.export_button);root.addLayout(actions)
        self.runner.changed.connect(self.update_controls);self.update_controls()
        if mode=='split':self.update_plan()
        self.finished.connect(self.cleanup)

    def ready(self, revision=None):
        # A drop is accepted before Qt delivers its paths. Let inspection run first.
        return (not self.shell.closing and self in self.shell.dialogs
                and self.runner.job is None and not self.list.drops.isActive()
                and (revision is None or revision == self.task_revision))

    def choose(self):
        if not self.ready():
            return
        revision, inputs = self.task_revision, self.export_request()
        if self.mode == 'split':
            path, _ = QFileDialog.getOpenFileName(self, 'Choose a PDF', '', 'PDF files (*.pdf)')
            paths = [path] if path else []
        else:
            paths, _ = QFileDialog.getOpenFileNames(self, 'Choose PDFs', '', 'PDF files (*.pdf)')
        if paths and self.ready(revision) and inputs == self.export_request():
            self.add_paths(paths)

    def add_paths(self,paths):
        if self.runner.job or not paths:return
        if self.mode=='split' and len(paths)!=1:warn(self,'Split opens one PDF.');return
        known = {r['path'] for r in self.rows} if self.mode == 'join' else set()
        unique = dict.fromkeys(str(Path(p).resolve()) for p in paths)
        pending = [path for path in unique if path not in known]
        if not pending:
            return

        replacement = None

        def event(message):
            nonlocal replacement
            if message[0] != 'inspected':
                return
            if self.mode == 'split':
                replacement = message[1]
            else:
                self.rows.append(message[1])
                self.append_item(message[1])
                if len(self.rows) == 1:
                    self.list.setCurrentRow(0)
                    self.update_controls()

        def finished(_result):
            if replacement is not None:
                if replacement.get('error'):
                    self.failure(f"Cannot open {Path(replacement['path']).name}.\n{replacement['error']}")
                    return
                self.rows = [replacement]
                self.refresh()
            elif self.mode == 'join':
                self.select(self.list.currentRow())

        self.start_task(dict(operation='inspect', paths=pending, snapshot_dir=self.copies.name), finished, event)

    def append_item(self, row):
        detail = row.get('error') or count_label(row['pages'])
        if row.get('snapshot'):
            detail += ' · Prepared copy'
        item = QListWidgetItem(Path(row['path']).name + '\n' + detail)
        item.setData(Qt.ItemDataRole.UserRole, row['path'])
        self.list.addItem(item)

    def refresh(self, index=None):
        if index is None:
            index = self.list.currentRow()
        self.list.blockSignals(True);self.list.clear()
        for row in self.rows:
            self.append_item(row)
        self.list.blockSignals(False)
        if self.rows:
            self.list.setCurrentRow(max(0, min(index, len(self.rows)-1)))
        else:
            self.preview.clear()
            self.status.setText('Add PDFs or drop files into the list.')
        if self.mode=='split':self.update_plan()
        self.update_controls()

    def select(self,index):
        if not 0<=index<len(self.rows):return
        row=self.rows[index]
        if row.get('thumbnail'):
            pix=QPixmap();pix.loadFromData(base64.b64decode(row['thumbnail']));self.preview.setPixmap(pix.scaled(220,280,Qt.AspectRatioMode.KeepAspectRatio,Qt.TransformationMode.SmoothTransformation))
        else:self.preview.setPixmap(QPixmap());self.preview.setText(row.get('error','No preview'))
        self.status.setText(row.get('error') or f"{row['path']} · {count_label(row['pages'])} · {row['bytes']/1024:,.0f} KB")

    def reorder(self):
        order = self.list.checked_order(self.rows, 'path')
        if self.runner.job or order is None:
            self.refresh()
            return
        by_path = {row['path']: row for row in self.rows}
        self.rows = [by_path[path] for path in order]
        self.select(self.list.currentRow())

    def move(self,delta):
        if self.runner.job:return
        i=self.list.currentRow();j=max(0,min(len(self.rows)-1,i+delta))
        if i>=0 and i!=j:self.rows.insert(j,self.rows.pop(i));self.refresh(j)

    def remove(self):
        if self.runner.job:return
        i=self.list.currentRow()
        if i>=0:self.rows.pop(i);self.refresh()

    def organize(self):
        if not self.ready():
            return
        i=self.list.currentRow()
        if i>=0:
            row = self.rows[i]
            if row.get('error'):
                warn(self, row['error'])
                return
            # A cancelled save prompt or a failed import must leave this list intact.
            inputs = self.export_request()

            def imported():
                if self.ready() and self.export_request() == inputs and self.list.currentRow() == i:
                    self.accept()

            self.shell.music_for('practice').add_paths(
                [row['path']], expected_hash=row['hash'], snapshot=row.get('snapshot'), on_imported=imported)

    def change_split_mode(self, mode):
        # A part size of 2 must not turn into a request to export only page 2.
        self.split_values[self.active_mode] = self.value.text()
        self.active_mode = mode
        self.value.blockSignals(True)
        self.value.setText(self.split_values.get(mode, ''))
        self.value.blockSignals(False)
        self.update_plan()

    def update_plan(self,*_):
        self.value.setEnabled(not self.runner.job and self.active_mode != 'Every page')
        self.value.setVisible(self.active_mode != 'Every page')
        self.value.setPlaceholderText('Pages per file' if self.active_mode == 'Every N pages' else 'Example: 1–3; 4–8; 10')
        self.plan.setVisible(bool(self.rows))
        try:
            if not self.rows or self.rows[0].get('error'):self.plan.setPlainText('Choose a valid PDF.');return
            row=self.rows[0];ranges=split_ranges(row['pages'],self.active_mode,self.value.text())
            omitted=row['pages']-sum(b-a+1 for a,b in ranges)
            lines=[part_name(row['path'],i,a,b) for i,(a,b) in enumerate(ranges)]
            self.plan.setPlainText('\n'.join(lines)+f'\n{count_label(omitted)} omitted')
        except Exception as exc:self.plan.setPlainText(str(exc))

    def export_request(self):
        sources = [dict(path=row['path'], hash=row.get('hash'), snapshot=row.get('snapshot')) for row in self.rows]
        options = dict(operation=self.mode, sources=sources)
        if self.mode == 'split':
            options.update(mode=self.active_mode, value=self.value.text())
        return options

    def export(self,destination=None):
        if not self.ready():
            return
        if not self.rows or any(r.get('error') or not r.get('hash') for r in self.rows):
            warn(self,'Remove invalid files before exporting.');return
        if self.mode=='join' and len(self.rows)<2:warn(self,'Choose at least two PDFs.');return
        revision, options = self.task_revision, self.export_request()
        if self.mode=='split':
            try:split_ranges(self.rows[0]['pages'],options['mode'],options['value'])
            except Exception as exc:warn(self,exc);return
            path=destination if isinstance(destination,(str,Path)) else QFileDialog.getExistingDirectory(self,'Save split PDFs')
        else:path=destination if isinstance(destination,(str,Path)) else choose_save(self,'Save joined PDF','Joined.pdf','pdf')
        if not path or not self.ready(revision):
            return
        if options != self.export_request():
            self.status.setText('Inputs changed. Review the list and export again.')
            return
        options['destination']=str(path)
        self.start_task(options, lambda result: self.report_saved(result['outputs']))

    def start_task(self, options, receive, event=None):
        # Even a completed task with identical inputs supersedes an older dialog.
        self.task_revision += 1
        # A failed worker launch must not report files from an earlier export.
        self.saved_paths = []
        self.saved_button.hide()
        self.runner.start(options, receive, event, on_cancel=self.cancelled)

    def report_saved(self, paths, *, cancelled=False):
        self.saved_paths = paths
        self.saved_button.setVisible(len(paths) > 1)
        if not paths:
            self.status.setText('Cancelled.' if cancelled else 'No files saved.')
            return
        detail = paths[0] if len(paths) == 1 else count_label(len(paths), 'file') + '.'
        self.status.setText(('Cancelled. Kept ' if cancelled else 'Saved ') + detail)

    def show_saved(self):
        show_text_details(self, 'Saved files', '\n'.join(self.saved_paths), 440)

    def update_controls(self):
        busy=self.runner.job is not None;self.list.setEnabled(not busy);self.cancel_button.setVisible(busy)
        if not busy:
            retained = {row['snapshot']['path'] for row in self.rows if row.get('snapshot')}
            for path in Path(self.copies.name).glob('*.pdf'):
                if str(path) not in retained:
                    try:
                        path.unlink()
                    except OSError:
                        pass  # Retry when the private workspace closes.
        self.add_button.setEnabled(not busy)
        if self.mode == 'split':
            self.split_mode.setEnabled(not busy)
            self.value.setEnabled(not busy and self.active_mode != 'Every page')
        for control in self.file_controls:
            control.setVisible(bool(self.rows));control.setEnabled(not busy)
        self.preview.setVisible(bool(self.rows))
        self.export_button.setEnabled(not busy and bool(self.rows))

    def cancel(self):
        self.runner.cancel()

    def cancelled(self, job):
        # Closing the main window can cancel a job before an unsaved-project prompt aborts the close.
        self.report_saved(job.outputs, cancelled=True)

    def failure(self, text):
        message = text.split('\n', 1)[0]
        if self.saved_paths:
            self.saved_button.show()
            message += f" Kept {count_label(len(self.saved_paths), 'file')}."
        self.status.setText(message)
        if text.count('\n') > 4:
            show_text_details(self, 'PDF warning', text, 440)
        else:
            warn(self, text)

    def cleanup(self,*_):
        self.list.drops.cancel()
        self.runner.shutdown()
        self.copies.cleanup()

    def reject(self):
        job = self.runner.job
        if job:
            answer=QMessageBox.question(self,'Cancel task?','Cancel the current task and close? Completed files will be kept.')
            if answer != QMessageBox.StandardButton.Yes or (self.runner.job and self.runner.job is not job):
                return
        super().reject()


def batch_path_key(path):
    """Reserve even missing input names on case-insensitive and normalizing volumes."""
    return unicodedata.normalize('NFC', str(path).casefold())


class BatchWindow(QDialog):
    def __init__(self,shell,paths=()):
        super().__init__(shell);self.shell=shell;self.rows=[];self.job=None;self.running=False;self.index=0
        self.snapshot = None
        self.setWindowModality(Qt.WindowModality.WindowModal)
        self.setWindowTitle('Batch printable copies — Cantus PDF');self.resize(850,640)
        self.timer=QTimer(self);self.timer.setInterval(50);self.timer.timeout.connect(self.poll)
        self.next_timer = QTimer(self)
        self.next_timer.setSingleShot(True)
        self.next_timer.timeout.connect(self.next_file)
        root=QVBoxLayout(self)
        self.remove=QCheckBox('Remove text overlay');self.remove.setChecked(shell.prepare.remove.isChecked())
        self.target=QLineEdit(shell.prepare.target.text());options=QHBoxLayout();options.addWidget(self.remove);options.addWidget(self.target,1);root.addLayout(options)
        disclosure=label('Print-restricted copies lose password protection and restrictions. Originals stay unchanged.','muted');disclosure.setWordWrap(True);root.addWidget(disclosure)
        self.list=SongList();self.list.setDragDropMode(QAbstractItemView.DragDropMode.DropOnly);self.list.files.connect(self.add_paths)
        self.list.currentRowChanged.connect(self.select);root.addWidget(self.list,1)
        self.details=QPlainTextEdit();self.details.setReadOnly(True);self.details.setMaximumHeight(160);self.details.hide();root.addWidget(self.details)
        actions=QHBoxLayout()
        self.add_button = button('Add PDFs…', self.choose)
        self.clear_button = button('Clear', self.clear, 'quiet')
        actions.addWidget(self.add_button)
        actions.addWidget(self.clear_button)
        actions.addWidget(button('PDF / security…',self.metadata,'quiet'))
        actions.addStretch();self.cancel_button=button('Stop batch',self.cancel);actions.addWidget(self.cancel_button)
        self.export_button=button('Export all…',self.start,'primary');actions.addWidget(self.export_button)
        self.close_button=button('Close',self.close,'quiet');actions.addWidget(self.close_button);root.addLayout(actions)
        self.status=label('Ready','muted');self.status.setWordWrap(True);root.addWidget(self.status)
        self.remove.toggled.connect(lambda checked:self.target.setEnabled(checked and not self.running))
        self.finished.connect(self.list.drops.cancel)
        self.add_paths(paths);self.finished.connect(lambda _:self.cancel())

    def add_paths(self,paths):
        if self.running:return
        known={r['path'] for r in self.rows}
        for path in paths:
            resolved = str(Path(path).resolve())
            if resolved not in known:
                known.add(resolved)
                self.rows.append(dict(path=resolved, status='Queued', detail=''))
                self.list.addItem('')
                self.status.setText('Ready')
        self.refresh()

    def can_edit(self):
        return not self.shell.closing and self in self.shell.dialogs and not self.running

    def choose(self):
        if not self.can_edit():
            return
        previous, queued = self.snapshot, self.queued_paths()
        paths, _ = QFileDialog.getOpenFileNames(self, 'Add PDFs', '', 'PDF files (*.pdf)')
        if paths and self.can_edit() and self.snapshot is previous and self.queued_paths() == queued:
            self.add_paths(paths)

    def clear(self):
        if not self.running:
            self.list.drops.cancel()
            self.rows.clear()
            self.list.clear()
            self.status.setText('Ready')
            self.refresh()

    def update_row(self, index):
        row = self.rows[index]
        self.list.item(index).setText(f"{Path(row['path']).name} — {row['status']}")
        if self.list.currentRow() == index:
            self.select(index)

    def refresh(self):
        for index in range(len(self.rows)):
            self.update_row(index)
        if not self.rows:
            self.select(-1)
        self.list.setAcceptDrops(not self.running)
        self.add_button.setEnabled(not self.running)
        self.clear_button.setEnabled(not self.running)
        self.export_button.setEnabled(bool(self.rows) and not self.running);self.cancel_button.setVisible(self.running)
        self.remove.setEnabled(not self.running);self.target.setEnabled(not self.running and self.remove.isChecked())

    def select(self,index):
        self.details.setVisible(0<=index<len(self.rows))
        if 0<=index<len(self.rows):self.details.setPlainText(self.rows[index]['detail'] or self.rows[index]['path'])
        else:self.details.clear()

    def metadata(self):
        index=self.list.currentRow()
        if 0<=index<len(self.rows):self.shell.show_metadata(Path(self.rows[index]['path']))

    def queued_paths(self):
        if self.list.drops.isActive():
            self.list.drops.stop()
            self.list.drops.dispatch()
        return [row['path'] for row in self.rows]

    def options(self):
        remove = self.remove.isChecked()
        return self.target.text() if remove else '', remove

    def start(self, destination=None):
        if not self.can_edit():
            return
        paths = self.queued_paths()
        if not paths:
            return
        target, remove = self.options()
        if remove:
            try:
                validate_target(target)
            except CleanerError as exc:
                warn(self, exc)
                return
        previous = self.snapshot

        def current_request():
            if not self.can_edit() or self.snapshot is not previous:
                return False
            if self.queued_paths() != paths or self.options() != (target, remove):
                self.status.setText('Batch changed. Review the queue and options before exporting again.')
                return False
            return True

        path = destination
        if not isinstance(path, (str, Path)):
            path = QFileDialog.getExistingDirectory(self, 'Save printable copies', str(Path(paths[0]).parent))
        # Both the folder picker and stopping a preview can dispatch pending changes.
        if not path or not current_request():
            return
        available = self.shell.acquire()
        if not current_request():
            return
        if not available:
            self.status.setText('Another PDF task is running.')
            return
        self.destination = Path(path)
        self.running = True
        self.index = 0
        self.status.setText('Processing…')
        self.snapshot = (target, remove)
        self.sources = {batch_path_key(source) for source in paths}
        for row in self.rows:row.update(status='Queued',detail='')
        self.refresh();self.next_file()

    def next_file(self):
        if not self.running or self.job is not None:return
        snapshot = self.snapshot
        row=self.rows[self.index]
        try:
            data=read_pdf(row['path']);password=''
            try:doc=open_pdf(data)
            except PasswordNeeded:
                password,ok=QInputDialog.getText(self,'PDF password',Path(row['path']).name,QLineEdit.EchoMode.Password)
                # The modal prompt runs a nested event loop. This run may have ended.
                if not self.running or self.snapshot is not snapshot:
                    return
                if not ok:
                    row.update(status='Skipped',detail='Password entry cancelled.');self.advance();return
                doc=open_pdf(data,password)
            doc.close()
            self.job=CleaningJob(data,snapshot[0],password,snapshot[1]);password=''
            row['status']='Processing';self.timer.start();self.update_row(self.index)
        except Exception as exc:row.update(status='Failed',detail=str(exc));self.advance()

    def advance(self):
        snapshot = self.snapshot
        # An itemChanged handler can stop the batch as soon as the saved row appears.
        self.index += 1
        self.update_row(self.index - 1)
        if not self.running or self.snapshot is not snapshot:
            return
        if self.index < len(self.rows):
            self.next_timer.start(0)
            return
        self.running = False
        self.refresh()
        saved = sum(row['status'].startswith('Saved') for row in self.rows)
        skipped = sum(row['status'] == 'Skipped' for row in self.rows)
        failed = sum(row['status'] == 'Failed' for row in self.rows)
        self.status.setText(f'Batch complete · {saved} saved · {skipped} skipped · {failed} failed')

    def save_copy(self, source, data):
        name = Path(source).stem + '-printable'
        counter = 0
        while True:
            suffix = f'-{counter}' if counter else ''
            path = self.destination / f'{name}{suffix}.pdf'
            counter += 1
            # A missing input must not be re-created by an earlier export.
            if batch_path_key(path.resolve()) in self.sources:
                continue
            try:
                save_new(path, data, source)
                return path
            except CleanerError as exc:
                if not isinstance(exc.__cause__, FileExistsError):
                    raise

    def poll(self):
        job = self.job
        if job is None:
            return
        row = self.rows[self.index]
        try:
            for message in job.poll():
                if self.job is not job:
                    return
                if message[0] == 'progress':
                    self.status.setText(f"{Path(row['path']).name} · {message[1]}")
                elif message[0] == 'error':
                    raise RuntimeError(message[1])
                elif message[0] == 'done':
                    result = message[1]
                    path = self.save_copy(row['path'], result.pdf_bytes)
                    row.update(status='Saved · review needed' if result.report['unsupported_pages'] else 'Saved',
                               detail=f"{path}\n{result.report['security_note']}\n{result.report['pages']}")
                    break
            else:
                return
        except Exception as exc:
            if self.job is not job:
                return
            job.close()
            row.update(status='Failed', detail=str(exc))
        self.job = None
        self.timer.stop()
        self.advance()

    def cancel(self):
        self.timer.stop()
        self.next_timer.stop()
        if self.job:self.job.close();self.job=None
        if self.running:
            for row in self.rows[self.index:]:row.update(status='Cancelled',detail='Cancelled before completion.')
            self.status.setText('Batch cancelled. Completed copies were kept.')
        self.running=False;self.refresh()

    def reject(self):
        if self.running:
            snapshot = self.snapshot
            answer=QMessageBox.question(self,'Cancel batch?','Cancel remaining files and close? Completed copies will be kept.')
            if answer != QMessageBox.StandardButton.Yes or self.snapshot is not snapshot:
                return
        super().reject()
