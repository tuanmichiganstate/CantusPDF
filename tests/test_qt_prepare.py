"""Exercise the Qt frontend against real PDF workers and export guards."""
import time
from pathlib import Path

import pytest

pytest.importorskip('PySide6')
from PySide6.QtCore import QEvent, QMimeData, QPointF, Qt, QUrl
from PySide6.QtGui import QDropEvent
from PySide6.QtWidgets import QApplication, QDialog, QFileDialog, QPlainTextEdit, QPushButton
from preview_cleaner.qt_app import CantusWindow, configure_appearance
from shiboken6 import delete
from test_core import make_pdf


@pytest.fixture(scope="session")
def qt_app():
    app=QApplication.instance() or QApplication([])
    configure_appearance(app)
    return app


@pytest.fixture
def qt_window(monkeypatch, qt_app):
    app = qt_app
    shell = CantusWindow()
    window = shell.prepare
    errors = []
    monkeypatch.setattr(window, 'error', lambda title, error: errors.append((title, str(error))))
    shell.show()
    app.processEvents()
    yield app, window, errors
    shell.closing = True
    shell.close()
    delete(shell)
    app.processEvents()


def finish(app, window):
    deadline = time.monotonic() + 20
    while window.job is not None and time.monotonic() < deadline:
        app.processEvents()
        time.sleep(.01)
    assert window.job is None


def test_workspace_emblems_render_the_application_icon(qt_window):
    from preview_cleaner.qt_prepare import Emblem

    app, window, _ = qt_window
    shell = window.shell
    icon = app.windowIcon()
    assert not icon.isNull()
    for tab, count in enumerate((3, 1, 1)):
        shell.tabs.setCurrentIndex(tab)
        app.processEvents()
        marks = [mark for mark in shell.findChildren(Emblem) if mark.isVisible()]
        assert len(marks) == count
        for mark in marks:
            actual = mark.grab().toImage()
            expected = icon.pixmap(mark.size(), mark.devicePixelRatioF()).toImage()
            assert actual.size() == expected.size()
            # Compare opaque artwork only. The header and workspace backgrounds differ.
            for x, y in ((.25, .4), (.53, .31), (.5, .54), (.35, .65)):
                point = int(x * actual.width()), int(y * actual.height())
                assert actual.pixelColor(*point) == expected.pixelColor(*point)


def test_qt_verified_export_and_invalidation(qt_window, tmp_path):
    app, window, errors = qt_window
    source = tmp_path / 'score.pdf'
    data = make_pdf()
    source.write_bytes(data)
    assert window.load_path(source)
    assert not window.save_button.isEnabled()
    assert window.job is not None
    finish(app, window)
    assert not errors
    assert window.result.report['removed_count'] == 1
    assert window.panes[1].stack.currentIndex() == 1
    app.processEvents()
    for pane in window.panes:
        visible = pane.view.mapFromScene(pane.view.scene().itemsBoundingRect()).boundingRect()
        assert pane.view.viewport().rect().contains(visible)
    output = tmp_path / 'printable.pdf'
    window.save_to(output)
    assert output.exists()
    assert source.read_bytes() == data
    with pytest.raises(Exception):
        window.save_to(source)
    with pytest.raises(Exception):
        window.save_to(output)
    window.target.setText('Draft')
    assert window.saved_copy is None
    assert window.result is None and window.output is None
    assert window.job is None
    assert not window.save_button.isEnabled()
    assert window.panes[1].stack.currentIndex() == 0
    with pytest.raises(RuntimeError):
        window.save_to(tmp_path / 'stale.pdf')


@pytest.mark.parametrize('stage', ['progress', 'hide'])
def test_prepare_drops_invalidated_result_during_poll(qt_window, tmp_path, monkeypatch, stage):
    app, window, errors = qt_window
    source = tmp_path / 'score.pdf'
    source.write_bytes(make_pdf())
    assert window.load_path(source)
    old = window.job
    assert old.process.wait(timeout=10) == 0
    widget, method = (window.status, 'setText') if stage == 'progress' else (window.progress, 'hide')
    original = getattr(widget, method)
    replacements = []

    def change_options(*args):
        monkeypatch.setattr(widget, method, original)
        original(*args)
        window.target.setText('Draft')
        window.process()
        replacements.append(window.job)

    monkeypatch.setattr(widget, method, change_options)
    try:
        window.poll_job()
        assert replacements and window.job is replacements[0] and window.timer.isActive()
        assert window.result is None and window.output is None and not window.save_button.isEnabled()
        finish(app, window)
        assert window.result.report['removed_count'] == 0 and not errors
        assert old.closed and not old.folder.exists()
    finally:
        for job in replacements:
            if job:
                job.close()


@pytest.mark.parametrize('mode', ['prepare', 'music'])
def test_quick_close_does_not_refit_deleted_view(qt_app, tmp_path, monkeypatch, mode):
    import sys
    failures = []
    monkeypatch.setattr(sys, 'excepthook', lambda kind, error, trace: failures.append(str(error)))
    shell = CantusWindow()
    shell.show()
    qt_app.processEvents()
    try:
        if mode == 'prepare':
            source = tmp_path / 'score.pdf'
            source.write_bytes(make_pdf())
            assert shell.prepare.load_path(source)
        else:
            shell.music_for('practice').expand()
    finally:
        shell.closing = True
        shell.close()
        delete(shell)
        qt_app.processEvents()
    assert not failures


def test_prepare_immediate_zoom_survives_layout_updates(qt_window, tmp_path):
    app, window, errors = qt_window
    source = tmp_path / 'zoom.pdf'
    source.write_bytes(make_pdf())
    assert window.load_path(source)
    finish(app, window)
    window.render()
    pane = window.panes[0]
    pane.zoom_in.click()
    scale = pane.view.transform().m11()
    app.processEvents()
    assert not pane.view.fit_mode and pane.view.transform().m11() == scale
    pane.fit_button.click()
    for width, height in [(1120, 800), (1500, 940), (1250, 850)]:
        window.shell.resize(width, height)
        app.processEvents()
        for pane in window.panes:
            bounds = pane.view.mapFromScene(pane.view.scene().itemsBoundingRect()).boundingRect()
            assert pane.view.viewport().rect().contains(bounds)
    assert not errors


def test_prepare_checks_only_enabled_overlay_text(qt_window, tmp_path):
    app, window, errors = qt_window
    source = tmp_path / 'print.pdf'
    source.write_bytes(make_pdf())
    window.remove.setChecked(True)
    window.target.setText('x' * 41)
    assert window.load_path(source)
    assert window.job is None and len(errors) == 1 and '1-40' in errors[0][1]
    window.target.setText('x' * 5000)
    window.remove.setChecked(False)
    window.process()
    finish(app, window)
    assert len(errors) == 1 and window.result.report['target'] is None
    assert window.result.report['removed_count'] == 0
    assert window.result.pdf_bytes == source.read_bytes()


@pytest.mark.parametrize('which', ['original', 'copy', 'details', 'metadata', 'warning'])
def test_closed_prepare_dialogs_release_their_contents(qt_window, tmp_path, monkeypatch, which):
    from preview_cleaner.qt_common import warn
    from PySide6.QtWidgets import QMessageBox
    app, window, errors = qt_window
    source = tmp_path / 'Bản nhạc.pdf'
    source.write_bytes(make_pdf())
    assert window.load_path(source)
    finish(app, window)
    shell = window.shell
    previous = shell.findChildren(QDialog)
    observed = []

    def inspect(dialog):
        if which in ('copy', 'original'):
            observed.append((dialog.source.currentIndex(), len(dialog.pane.view.scene().items())))
        elif which == 'warning':
            observed.append(dialog.text())
        else:
            text, = dialog.findChildren(QPlainTextEdit)
            assert text.isReadOnly()
            observed.append(text.toPlainText())
        dialog.accept()

    monkeypatch.setattr(QMessageBox if which == 'warning' else QDialog, 'exec', inspect)
    for _ in range(2):
        if which == 'original':
            window.panes[0].expand_button.click()
        elif which == 'copy':
            window.panes[1].view.double_clicked.emit()
        elif which == 'details':
            window.show_details()
        elif which == 'metadata':
            shell.show_metadata(source)
        else:
            warn(window, 'PDF warning')
        app.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    assert len(observed) == 2 and observed[0] == observed[1]
    if which in ('copy', 'original'):
        assert observed[0] == (int(which == 'copy'), 1)
    else:
        assert {'details': 'Page 1:', 'metadata': 'DOCUMENT METADATA', 'warning': 'PDF warning'}[which] in observed[0]
    assert shell.findChildren(QDialog) == previous
    assert not errors


def test_expanded_viewer_tracks_page_and_source_independently(qt_window, tmp_path, monkeypatch):
    import pymupdf
    app, window, errors = qt_window
    source = tmp_path / 'pages.pdf'
    with pymupdf.open() as doc:
        for width in (240, 360, 480):
            doc.new_page(width=width, height=600)
        doc.save(source)
    assert window.load_path(source)
    finish(app, window)
    window.set_page(1)

    def navigate(dialog):
        actions = {action.shortcut().toString(): action for action in dialog.actions()}
        assert dialog.number.value() == 2
        for key, page in [('Right', 3), ('Right', 3), ('Left', 2), ('Left', 1), ('Left', 1)]:
            actions[key].trigger()
            assert dialog.number.value() == page
            assert dialog.pane.view.scene().itemsBoundingRect().width() == (120 * page + 120) * 2
        dialog.source.setCurrentIndex(1)
        assert dialog.number.value() == 1
        assert dialog.pane.view.scene().itemsBoundingRect().width() == 480
        dialog.accept()

    monkeypatch.setattr(QDialog, 'exec', navigate)
    window.expand(0)
    assert window.page == 1 and not errors


def test_expanded_viewer_tracks_verification_and_invalidation(qt_window, tmp_path, monkeypatch):
    app, window, errors = qt_window
    source = tmp_path / 'score.pdf'
    source.write_bytes(make_pdf())
    assert window.load_path(source)

    def inspect(dialog):
        printable = dialog.source.model().item(1)
        assert not printable.isEnabled()
        finish(app, window)
        assert printable.isEnabled() and dialog.source.currentIndex() == 0
        original = dialog.pane.view.scene().items()[0].pixmap().toImage()
        dialog.source.setCurrentIndex(1)
        assert dialog.pane.view.scene().items()[0].pixmap().toImage() != original
        window.target.setText('Draft')
        assert not printable.isEnabled() and dialog.source.currentIndex() == 0
        assert dialog.pane.view.scene().items()[0].pixmap().toImage() == original
        window.process()
        finish(app, window)
        assert printable.isEnabled()
        dialog.source.setCurrentIndex(1)
        assert dialog.pane.view.scene().items()[0].pixmap().toImage() == original
        dialog.reject()

    monkeypatch.setattr(QDialog, 'exec', inspect)
    window.expand(0)
    assert not errors


@pytest.mark.parametrize('action', ['replace', 'close'])
def test_expanded_viewer_closes_with_document(qt_window, tmp_path, monkeypatch, action):
    import sys
    import pymupdf
    app, window, errors = qt_window
    monkeypatch.setattr(sys, 'excepthook', lambda kind, error, trace: errors.append(str(error)))
    source = tmp_path / 'score.pdf'
    with pymupdf.open() as doc:
        doc.new_page()
        doc.new_page()
        doc.save(source)
    shorter = tmp_path / 'shorter.pdf'
    shorter.write_bytes(make_pdf())
    assert window.load_path(source)
    finish(app, window)
    previous = window.original

    def inspect(dialog):
        assert dialog.isVisible()
        dialog.go(1)
        assert dialog.number.value() == 2
        if action == 'replace':
            assert window.load_path(shorter)
        else:
            assert window.shell.close()
        assert not dialog.isVisible() and previous.is_closed

    monkeypatch.setattr(QDialog, 'exec', inspect)
    window.expand(1)
    app.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    assert not window.findChildren(QDialog)
    if action == 'replace':
        finish(app, window)
        assert len(window.original) == 1 and window.result is not None
    assert not errors


@pytest.mark.parametrize('change', ['page', 'source', 'resize'])
def test_expanded_fit_width_follows_view_and_current_page(qt_window, tmp_path, monkeypatch, change):
    import pymupdf
    app, window, errors = qt_window
    source = tmp_path / 'varied.pdf'
    with pymupdf.open() as doc:
        for width, height in ((600, 800), (240, 900)):
            doc.new_page(width=width, height=height)
        doc.save(source)
    assert window.load_path(source)
    finish(app, window)

    def inspect(dialog):
        dialog.showNormal()
        dialog.resize(1020, 700)
        app.processEvents()
        view = dialog.pane.view
        button, = [b for b in dialog.findChildren(QPushButton) if b.text() == 'Fit width']
        button.click()
        app.processEvents()
        view.verticalScrollBar().setValue(125)
        assert view.verticalScrollBar().value() == 125
        if change == 'page':
            dialog.go(1)
        elif change == 'source':
            dialog.source.setCurrentIndex(1)
        else:
            dialog.resize(830, 650)
        app.processEvents()
        page = view.scene().itemsBoundingRect()
        bounds = view.mapFromScene(page).boundingRect()
        assert 0 <= view.viewport().width() - bounds.width() < 40
        assert view.horizontalScrollBar().maximum() == 0
        assert view.verticalScrollBar().maximum() > 0
        if change == 'source':
            assert view.verticalScrollBar().value() == 125
        elif change == 'page':
            assert view.verticalScrollBar().value() == 0
        assert view.scene().sceneRect() == page
        dialog.pane.fit_button.click()
        app.processEvents()
        assert view.viewport().rect().contains(view.mapFromScene(page).boundingRect())
        dialog.reject()

    monkeypatch.setattr(QDialog, 'exec', inspect)
    window.expand(0)
    assert window.page == 0 and not errors


def test_prepare_file_picker_dispatches_by_selection_size(qt_window, monkeypatch):
    _, window, _ = qt_window
    opened = []
    monkeypatch.setattr(window, 'load_path', opened.append)
    choices = iter([[], ['one.pdf'], ['one.pdf', 'two.pdf']])
    monkeypatch.setattr(QFileDialog, 'getOpenFileNames', lambda *args: (next(choices), ''))
    for _ in range(3):
        window.choose_file()
    assert opened == [Path('one.pdf')]
    batch, = window.shell.dialogs
    assert [Path(row['path']).name for row in batch.rows] == ['one.pdf', 'two.pdf']
    batch.close()


@pytest.mark.parametrize('value,expected', [(1, 0), (2, 1), (3, 2), (999, 2), (-2, 0)])
def test_page_entry_tracks_displayed_page(qt_window, tmp_path, value, expected):
    import pymupdf
    app, window, errors = qt_window
    source = tmp_path / 'pages.pdf'
    with pymupdf.open() as doc:
        for _ in range(3):
            doc.new_page()
        doc.save(source)
    assert window.load_path(source)
    window.cancel()
    window.page_input.setValue(value)
    assert window.page == expected
    assert window.page_input.value() == expected + 1
    assert window.previous.isEnabled() == (expected > 0)
    assert window.next.isEnabled() == (expected < 2)
    assert not errors


def test_qt_cancel_replace_and_invalid_input(qt_window, tmp_path):
    app, window, errors = qt_window
    source = tmp_path / 'score.pdf'
    source.write_bytes(make_pdf())
    window.load_path(source)
    folder = window.job.folder
    window.cancel()
    assert not folder.exists() and window.job is None
    assert window.result is None
    bad = tmp_path / 'bad.pdf'
    bad.write_bytes(b'not a PDF')
    assert not window.load_path(bad)
    assert errors and window.path == source
    assert window.original is not None
    window.process()
    old_job = window.job
    assert window.load_path(source)
    assert old_job.closed and window.job is not None and window.job is not old_job
    finish(app, window)


@pytest.mark.parametrize('prompt', [False, True])
def test_auto_preview_after_password_uses_current_options(qt_window, tmp_path, monkeypatch, prompt):
    import pymupdf
    from PySide6.QtWidgets import QInputDialog
    app, window, errors = qt_window
    source = tmp_path / 'protected.pdf'
    with pymupdf.open(stream=make_pdf(), filetype='pdf') as doc:
        doc.save(source, encryption=pymupdf.PDF_ENCRYPT_AES_256,
                 owner_pw='owner', user_pw='secret', permissions=0)
    monkeypatch.setattr(QInputDialog, 'getText', lambda *args: ('secret', True))
    window.remove.setChecked(False)
    assert window.load_path(source, password=None if prompt else 'secret')
    assert window.job is not None
    finish(app, window)
    assert not errors
    assert window.result.report['removed_count'] == 0
    assert window.save_button.isEnabled()
    assert list(tmp_path.iterdir()) == [source]


def drop_files(target, paths, actions=Qt.DropAction.CopyAction):
    data = QMimeData()
    data.setUrls([p if isinstance(p, QUrl) else QUrl.fromLocalFile(str(p)) for p in paths])
    event = QDropEvent(QPointF(20, 20), actions, data, Qt.MouseButton.LeftButton,
                       Qt.KeyboardModifier.NoModifier)
    target.dropEvent(event)
    if event.isAccepted():
        assert event.dropAction() == Qt.DropAction.CopyAction
    return event.isAccepted()


@pytest.mark.parametrize('mode', ['prepare', 'join'])
def test_external_drop_never_accepts_moving_original(qt_window, tmp_path, mode):
    app, window, errors = qt_window
    target = window if mode == 'prepare' else window.shell.open_tool('join').list
    source = tmp_path / 'original.pdf'
    source.write_bytes(make_pdf())
    assert not drop_files(target, [source], Qt.DropAction.MoveAction)
    assert drop_files(target, [source], Qt.DropAction.CopyAction | Qt.DropAction.MoveAction)
    assert not errors


def test_qt_drop_deferred_and_minimum_layout(qt_window, tmp_path):
    app, window, errors = qt_window
    source = tmp_path / 'score.pdf'
    source.write_bytes(make_pdf())
    assert drop_files(window, [source])
    assert window.path is None  # native drag handling returns before opening PDF
    app.processEvents()
    assert window.path == source and not errors
    assert window.document_info.text().startswith('1 page · ')
    window.resize(1000, 740)
    app.processEvents()
    assert window.process_button.isVisible()
    assert window.panes[0].width() > 250
    assert window.panes[1].width() > 250


def test_drop_multiple_unicode_pdfs_opens_batch_only(qt_window, tmp_path):
    app, window, errors = qt_window
    paths = [tmp_path / 'Thử nghiệm.PDF', tmp_path / 'Second.pdf']
    for path in paths:
        path.write_bytes(make_pdf())
    assert drop_files(window, paths) and not window.shell.dialogs
    app.processEvents()
    batch, = window.shell.dialogs
    assert [row['path'] for row in batch.rows] == [str(p.resolve()) for p in paths]
    assert window.path is None and not errors
    batch.close()


@pytest.mark.parametrize('invalid', ['remote', 'folder'])
def test_mixed_drop_rejects_whole_selection(qt_window, tmp_path, invalid):
    app, window, errors = qt_window
    source = tmp_path / 'valid.pdf'
    source.write_bytes(make_pdf())
    folder = tmp_path / 'folder.pdf'
    folder.mkdir()
    bad = QUrl.fromLocalFile(str(folder)) if invalid == 'folder' else QUrl('https://example.org/other.pdf')
    assert not drop_files(window, [source, bad])
    app.processEvents()
    assert window.path is None and not window.shell.dialogs and not errors


@pytest.mark.parametrize('invalid', ['remote', 'folder', 'image', 'project'])
def test_batch_drop_rejects_incomplete_or_unsupported_selection(qt_window, tmp_path, invalid):
    app, window, errors = qt_window
    batch = window.shell.open_batch()
    valid = tmp_path / 'valid.pdf'
    valid.write_bytes(make_pdf())
    if invalid == 'remote':
        bad = QUrl('https://example.org/score.pdf')
    else:
        other = tmp_path / {'folder': 'folder.pdf', 'image': 'photo.png', 'project': 'set.pcset'}[invalid]
        if invalid == 'folder':
            other.mkdir()
        else:
            other.touch()
        bad = QUrl.fromLocalFile(str(other))
    assert not drop_files(batch.list, [valid, bad])
    app.processEvents()
    assert not batch.rows and not errors


@pytest.mark.parametrize('names,accepted', [
    (['Hát.PDF', 'Scan.JPEG', 'Hình.png'], True),
    (['Dự án.PCSET'], True),
    (['Dự án.pcset', 'Score.pdf'], False),
])
def test_song_list_drop_accepts_music_inputs_and_standalone_projects(qt_window, tmp_path, names, accepted):
    app, window, errors = qt_window
    songs = window.shell.music['service'].tracks
    songs.files.disconnect()
    received = []
    songs.files.connect(received.append)
    paths = [tmp_path / name for name in names]
    for path in paths:
        path.touch()
    assert drop_files(songs, paths) == accepted
    assert not received
    app.processEvents()
    assert not errors
    assert received == ([list(map(str, paths))] if accepted else [])


@pytest.mark.parametrize('mode', ['join', 'batch', 'split', 'practice', 'service'])
def test_busy_file_controls_and_drops_recover_after_cancel(qt_window, tmp_path, mode):
    app, window, errors = qt_window
    shell = window.shell
    first, second = tmp_path / 'first.pdf', tmp_path / 'second.pdf'
    first.write_bytes(make_pdf())
    second.write_bytes(make_pdf())
    if mode == 'batch':
        tool = shell.open_batch([str(first)])
        tool.start(tmp_path)
        target = tool.list
        labels = ['Add PDFs…', 'Clear']
    elif mode in ('join', 'split'):
        tool = shell.open_tool(mode)
        tool.add_paths([str(first)])
        target = tool.list
        labels = ['Add PDFs…']
    else:
        tool = shell.music_for(mode)
        tool.add_paths([str(first)])
        target = tool.tracks
        labels = ['Open project…', 'Open file…' if mode == 'practice' else 'Add files…']
    buttons = {b.text(): b for b in tool.findChildren(QPushButton)}
    try:
        assert all(not buttons[label].isEnabled() for label in labels)
        assert tool.cancel_button.isEnabled()
        assert not drop_files(target, [second])
    finally:
        tool.cancel()
    assert all(buttons[label].isEnabled() for label in labels)
    assert drop_files(target, [second]) and not errors


@pytest.mark.parametrize('mode', ['join', 'service'])
def test_consecutive_drops_reach_one_import_in_order(qt_window, tmp_path, mode):
    app, window, errors = qt_window
    shell = window.shell
    tool = shell.open_tool(mode) if mode == 'join' else shell.music_for(mode)
    target = tool.list if mode == 'join' else tool.tracks
    paths = [tmp_path / name for name in ('B.pdf', 'A.pdf')]
    for path in paths:
        path.write_bytes(make_pdf())
        assert drop_files(target, [path])
    deadline = time.monotonic() + 15
    while time.monotonic() < deadline:
        app.processEvents()
        if not tool.runner.job and target.count():
            break
        time.sleep(.01)
    names = ([Path(row['path']).name for row in tool.rows] if mode == 'join' else
             [track['source_name'] for track in tool.model['tracks']])
    assert names == ['B.pdf', 'A.pdf']
    assert not errors


@pytest.mark.parametrize('mode', ['split', 'practice'])
def test_single_document_target_rejects_extra_files(qt_window, tmp_path, mode):
    app, window, errors = qt_window
    shell = window.shell
    target = shell.open_tool(mode).list if mode == 'split' else shell.music_for(mode).tracks
    paths = [tmp_path / name for name in ('A.pdf', 'B.pdf')]
    for path in paths:
        path.write_bytes(make_pdf())
    assert not drop_files(target, paths)
    assert drop_files(target, paths[:1])
    assert not drop_files(target, paths[1:])
    assert not errors


@pytest.mark.parametrize('names', [('set.PCSET', 'A.pdf'), ('A.pdf', 'set.PCSET')])
def test_pending_project_drop_stays_separate(qt_window, tmp_path, names):
    app, window, errors = qt_window
    target = window.shell.music['service'].tracks
    target.files.disconnect()
    received = []
    target.files.connect(received.append)
    paths = [tmp_path / name for name in names]
    for path in paths:
        path.touch()
    assert drop_files(target, paths[:1])
    assert not drop_files(target, paths[1:])
    app.processEvents()
    assert received == [[str(paths[0])]] and not errors


@pytest.mark.parametrize('mode', ['join', 'split', 'batch'])
def test_pdf_picker_does_not_access_deleted_tool(qt_window, tmp_path, monkeypatch, mode):
    app, window, errors = qt_window
    shell = window.shell
    tool = shell.open_batch() if mode == 'batch' else shell.open_tool(mode)
    source = tmp_path / 'late.pdf'
    source.write_bytes(make_pdf())

    def choose(*args):
        assert tool.close()
        app.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        return (str(source) if mode == 'split' else [str(source)]), ''

    picker = 'getOpenFileName' if mode == 'split' else 'getOpenFileNames'
    monkeypatch.setattr(QFileDialog, picker, choose)
    tool.choose()
    assert tool not in shell.dialogs and not tool.rows and not errors
    assert shell.active_task() is None


@pytest.mark.parametrize('mode', ['join', 'split'])
@pytest.mark.parametrize('stage', ['before', 'destination', 'organize'])
def test_page_tools_keep_pending_drop_before_using_sources(qt_window, tmp_path, monkeypatch, mode, stage):
    app, window, errors = qt_window
    shell = window.shell
    tool = shell.open_tool(mode)
    sources = [tmp_path / name for name in ('first.pdf', 'second.pdf', 'new.pdf')]
    for path in sources:
        path.write_bytes(make_pdf())
    tool.add_paths(sources[:2] if mode == 'join' else sources[:1])
    finish(app, tool.runner)
    output = tmp_path / 'output'
    output.mkdir()
    destination = output / 'joined.pdf' if mode == 'join' else output

    def choose(*args):
        assert drop_files(tool.list, sources[-1:])
        return str(destination)

    if stage == 'destination':
        if mode == 'join':
            monkeypatch.setattr('preview_cleaner.qt_tools.choose_save', choose)
        else:
            monkeypatch.setattr(QFileDialog, 'getExistingDirectory', choose)
        tool.export()
    else:
        assert drop_files(tool.list, sources[-1:])
        if stage == 'organize':
            tool.organize()
        else:
            tool.export(destination)
    app.processEvents()
    try:
        finish(app, tool.runner)
        assert not list(output.iterdir()) and not errors
        assert shell.tabs.currentIndex() == 0 and not shell.music['practice'].runner.job
        expected = sources if mode == 'join' else sources[-1:]
        assert [row['path'] for row in tool.rows] == [str(p.resolve()) for p in expected]
        tool.export(destination)
        finish(app, tool.runner)
        assert len(tool.saved_paths) == 1 and list(output.iterdir()) == [Path(tool.saved_paths[0])]
        if mode == 'split':
            assert Path(tool.saved_paths[0]).name.startswith('new_part')
        else:
            import pymupdf
            with pymupdf.open(destination) as joined:
                assert len(joined) == len(expected)
    finally:
        tool.cancel()
        shell.music['practice'].runner.cancel()


def test_batch_start_includes_drop_waiting_for_dispatch(qt_window, tmp_path):
    app, window, errors = qt_window
    paths = [tmp_path / name for name in ('first.pdf', 'second.pdf')]
    for path in paths:
        path.write_bytes(make_pdf())
    batch = window.shell.open_batch(paths[:1])
    assert drop_files(batch.list, paths[1:])
    batch.start(tmp_path)
    try:
        app.processEvents()
        assert [row['path'] for row in batch.rows] == [str(p.resolve()) for p in paths]
        assert not errors
    finally:
        batch.cancel()


def test_batch_retains_drop_during_folder_selection_for_review(qt_window, tmp_path, monkeypatch):
    app, window, errors = qt_window
    paths = [tmp_path / name for name in ('first.pdf', 'second.pdf')]
    for path in paths:
        path.write_bytes(make_pdf())
    batch = window.shell.open_batch(paths[:1])

    def choose(*args):
        assert drop_files(batch.list, paths[1:])
        return str(tmp_path)

    monkeypatch.setattr(QFileDialog, 'getExistingDirectory', choose)
    batch.start()
    try:
        app.processEvents()
        assert not batch.running and not batch.job and not errors
        assert [row['path'] for row in batch.rows] == [str(p.resolve()) for p in paths]
        assert 'changed' in batch.status.text() and not list(tmp_path.glob('*-printable.pdf'))
    finally:
        batch.cancel()


def test_batch_clear_cancels_pending_drop(qt_window, tmp_path):
    app, window, errors = qt_window
    batch = window.shell.open_batch()
    source = tmp_path / 'score.pdf'
    source.write_bytes(make_pdf())
    assert drop_files(batch.list, [source])
    batch.clear()
    app.processEvents()
    assert not batch.rows and not errors


def test_batch_processes_consecutive_drops_in_order(qt_window, tmp_path):
    app, window, errors = qt_window
    batch = window.shell.open_batch()
    paths = [tmp_path / name for name in ('B.pdf', 'A.pdf')]
    for path in paths:
        path.write_bytes(make_pdf())
        assert drop_files(batch.list, [path]) and not batch.rows
    app.processEvents()
    app.processEvents()
    assert [row['path'] for row in batch.rows] == [str(p.resolve()) for p in paths]
    assert not errors


@pytest.mark.parametrize('mode', ['prepare', 'join', 'split', 'batch', 'service'])
def test_close_before_queued_drop_does_not_import(qt_window, tmp_path, mode):
    app, window, errors = qt_window
    shell = window.shell
    if mode == 'prepare':
        target, owner = window, shell
    elif mode == 'service':
        target = shell.music_for('service').tracks
        owner = shell
    else:
        owner = shell.open_batch() if mode == 'batch' else shell.open_tool(mode)
        target = owner.list
    received = []
    if mode != 'prepare':
        target.files.disconnect()
        target.files.connect(received.append)
    source = tmp_path / 'score.pdf'
    source.write_bytes(make_pdf())
    assert drop_files(target, [source]) and not received
    owner.close()
    app.processEvents()
    assert window.path is None and not received and not errors


def test_qt_entrypoint_exits_cleanly(tmp_path):
    import subprocess
    import sys
    root = Path(__file__).resolve().parents[1]
    for attempt in range(3):
        report = tmp_path / f'ready-{attempt}'
        result = subprocess.run([sys.executable, '-X', 'faulthandler', 'run_app.py',
                                 '--startup-report', str(report), '--exit-after-startup'],
                                cwd=root, capture_output=True, timeout=20)
        assert result.returncode == 0, result.stderr.decode()
        assert report.read_text() == 'ready'


def test_rapid_cancellation_after_qt_initialization(qt_window):
    import signal
    import sys
    from preview_cleaner.jobs import CleaningJob
    app, window, errors = qt_window
    app.processEvents()
    for _ in range(50):
        job = CleaningJob(make_pdf(), 'Preview', '', True)
        job.close()
        expected = (0, 1) if sys.platform == 'win32' else (0, -signal.SIGTERM, -signal.SIGKILL)
        assert job.process.returncode in expected
        assert not job.folder.exists()
    assert not errors
