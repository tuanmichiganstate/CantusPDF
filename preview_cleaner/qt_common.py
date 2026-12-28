"""Qt worker coordination and native dialogs shared by all workspaces."""
from pathlib import Path

from PySide6.QtCore import QObject, QTimer, Signal, Qt
from PySide6.QtGui import QImage, QPixmap
from PySide6.QtWidgets import QMessageBox, QFileDialog, QInputDialog, QLineEdit
from .assembly_jobs import AssemblyJob


def confirm_prepare(parent, pending, mixed):
    box = QMessageBox(parent)
    box.setWindowTitle('Encrypted PDF · Cantus PDF')
    box.setIcon(QMessageBox.Icon.Question)
    box.setTextFormat(Qt.TextFormat.PlainText)
    if len(pending) == 1:
        box.setText(f'Use Prepare for this encrypted PDF?\n{Path(next(iter(pending))).name}')
    else:
        box.setText(f'Use Prepare for {len(pending)} encrypted PDFs?')
    box.setInformativeText(
        'Continue only if you have permission. Prepare makes temporary working copies without '
        'encryption, passwords or permission restrictions. Originals and text overlays stay intact. '
        'Saved projects and exports may contain unencrypted content.')
    box.setDetailedText('\n'.join(pending))
    prepare = box.addButton('Prepare copies', QMessageBox.ButtonRole.AcceptRole)
    skip = box.addButton('Skip encrypted', QMessageBox.ButtonRole.ActionRole) if mixed else None
    box.setDefaultButton(box.addButton(QMessageBox.StandardButton.Cancel))
    box.exec()
    clicked = box.clickedButton()
    box.deleteLater()
    if clicked is prepare:
        return 'prepare'
    if skip is not None and clicked is skip:
        return 'skip'
    return 'cancel'


class JobRunner(QObject):
    changed = Signal()
    progress = Signal(str)
    failure = Signal(str)

    def __init__(self, shell, parent=None):
        super().__init__(parent)
        self.shell, self.job, self.callback, self.event_callback = shell, None, None, None
        self.cleanup = self.on_cancel = None
        self.operation = ''
        self.pending_import = None
        self.timer = QTimer(self)
        self.timer.setInterval(40)
        self.timer.timeout.connect(self.poll)
        shell.runners.append(self)

    @property
    def rendering(self):
        return self.operation in ('library_render', 'library_thumbnails', 'library_preview_page')

    def start(self, options, callback, events=None, *, cleanup=None, on_cancel=None):
        if self.shell.closing or self not in self.shell.runners:
            return False
        if self.job and not self.rendering:
            return False
        available = self.shell.acquire()
        if self not in self.shell.runners or self.shell.closing or self.job:
            return False
        if not available:
            self.progress.emit('Another PDF task is running. Finish or cancel it first.')
            return False
        try:
            self.operation = options['operation']
            check = self.operation in ('inspect', 'library_import') and not options.get('snapshot')
            self.job = AssemblyJob(dict(options, check_encryption=True) if check else options)
            self.pending_import = options if check else None
            self.callback, self.event_callback = callback, events
            self.cleanup, self.on_cancel = cleanup, on_cancel
            self.timer.start()
            self.changed.emit()
            return True
        except Exception as exc:
            self.failure.emit(str(exc))
            return False

    def resume_import(self, job, pending):
        # Hold the processing slot across nested dialogs. Cancellation or shutdown
        # can retire the request while a password prompt is still visible.
        self.timer.stop()
        options, self.pending_import = self.pending_import, None

        def stop():
            self.cancel()
            if self in self.shell.runners and self.job is None:
                self.progress.emit('Import cancelled.')

        remaining = [p for p in options['paths'] if p not in pending]
        choice = confirm_prepare(self.parent(), pending, bool(remaining))
        if self.job is not job:
            return
        if choice not in ('prepare', 'skip'):
            return stop()
        approvals = {}
        if choice == 'prepare':
            for path, info in pending.items():
                password = ''
                if info['needs_password']:
                    password, ok = QInputDialog.getText(self.parent(), 'PDF password',
                        'Opening password for ' + Path(path).name, QLineEdit.EchoMode.Password)
                    if self.job is not job:
                        return
                    if not ok:
                        return stop()
                approvals[path] = dict(hash=info['hash'], password=password)
        # Only this worker's stdin receives passwords. Keep callbacks and cleanup
        # from the original request, including its private import directory.
        paths = options['paths'] if approvals else remaining
        self.job = AssemblyJob(dict(options, paths=paths, approvals=approvals))
        self.timer.start()

    def poll(self):
        job = self.job
        if job is None:
            return
        try:
            for message in job.poll():
                # A signal handler can cancel this job and start another during the same poll.
                if self.job is not job:
                    return
                if message[0] == 'progress':
                    self.progress.emit(f'{message[1]} · {message[2]} / {message[3]}')
                elif message[0] == 'done':
                    if self.pending_import is not None and message[1].get('prepare_required'):
                        self.resume_import(job, message[1]['prepare_required'])
                        return
                    self.pending_import = None
                    callback, cleanup = self.callback, self.cleanup
                    self.callback = self.event_callback = self.cleanup = self.on_cancel = None
                    self.job = None
                    self.timer.stop()
                    try:
                        # Commit the result before an idle listener can start the next request.
                        callback(message[1])
                    finally:
                        try:
                            if cleanup:
                                cleanup()
                        finally:
                            if self.job is None and self in self.shell.runners:
                                self.changed.emit()
                    return
                elif message[0] == 'error':
                    raise RuntimeError(message[1])
                elif self.event_callback:
                    self.event_callback(message)
        except Exception as exc:
            # A completion callback may already have launched a follow-up request.
            saved = self.cancel() if self.job is job else job.outputs
            if self in self.shell.runners and not self.shell.closing:
                self.failure.emit(str(exc) + ('\nFiles already saved:\n' + '\n'.join(saved) if saved else ''))

    def cancel(self):
        self.timer.stop()
        self.pending_import = None
        cleanup, on_cancel = self.cleanup, self.on_cancel
        self.callback = self.event_callback = self.cleanup = self.on_cancel = None
        outputs = []
        try:
            if self.job:
                job, self.job = self.job, None
                job.close()
                outputs = job.outputs[:]
                if on_cancel:
                    on_cancel(job)
        finally:
            if cleanup:
                cleanup()
            self.changed.emit()
        return outputs

    def shutdown(self):
        """Stop taking requests before cancellation signals can start another job."""
        if self in self.shell.runners:
            self.shell.runners.remove(self)
        self.cancel()


class DeferredDrops(QTimer):
    """Open files after Qt completes the drop, unless the owner closes first."""
    ready = Signal(list)

    def __init__(self, parent, *, multiple, music=False, combine=False):
        super().__init__(parent)
        self.multiple = multiple
        self.music = music
        self.combine = combine
        self.pending = []
        self.setSingleShot(True)
        self.timeout.connect(self.dispatch)

    def handle(self, event, *, drop=False):
        event.ignore()
        if not self.parent().isEnabled() or not self.parent().acceptDrops():
            return
        # The source must never be told to move or delete the original file.
        if not event.possibleActions() & Qt.DropAction.CopyAction:
            return
        paths = dropped_paths(event, music=self.music, multiple=self.multiple, check_files=drop)
        if not paths:
            return
        # A worker started by the first drop would otherwise ignore the next.
        merge = self.combine and bool(self.pending)
        if merge:
            first = self.pending[0][0]
            if not self.multiple or any(Path(p).suffix.lower() == '.pcset' for p in (first, paths[0])):
                return
        event.setDropAction(Qt.DropAction.CopyAction)
        event.accept()
        if not drop:
            return
        if merge:
            self.pending[-1].extend(paths)
        else:
            self.pending.append(paths)
        self.start(0)

    def dispatch(self):
        self.ready.emit(self.pending.pop(0))
        if self.pending:
            self.start(0)

    def cancel(self):
        self.stop()
        self.pending.clear()


def dropped_paths(event, *, music=False, multiple=True, check_files=False):
    """Accept the entire local selection or none of it. Defer disk checks until drop."""
    urls = event.mimeData().urls()
    if not multiple and len(urls) > 1:
        return []
    allowed = {'.pdf'}
    if music:
        allowed.update(('.png', '.jpg', '.jpeg'))
        if len(urls) == 1:
            allowed.add('.pcset')
    paths = []
    for url in urls:
        if not url.isLocalFile():
            return []
        path = url.toLocalFile()
        if Path(path).suffix.lower() not in allowed or (check_files and not Path(path).is_file()):
            return []
        paths.append(path)
    return paths


def image_from_result(result):
    import base64
    return QPixmap.fromImage(QImage.fromData(base64.b64decode(result['image'])))


def warn(parent, text):
    box = QMessageBox(parent)
    box.setWindowTitle('Cantus PDF')
    box.setIcon(QMessageBox.Icon.Warning)
    box.setTextFormat(Qt.TextFormat.PlainText)
    box.setText(str(text))
    box.exec()
    box.deleteLater()


def choose_save(parent, title, suggested, suffix):
    path, _ = QFileDialog.getSaveFileName(parent, title, str(suggested), f'{suffix.upper()} files (*.{suffix})')
    if path and not Path(path).suffix:
        path += '.' + suffix
    return path
