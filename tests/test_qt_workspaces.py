"""End-to-end Qt workspace checks against actual headless PDF workers."""
from copy import deepcopy
from pathlib import Path
import time

import pytest
pytest.importorskip('PySide6')
import pymupdf
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QMessageBox, QDialog
from shiboken6 import delete
from preview_cleaner.qt_app import CantusWindow, configure_appearance
from preview_cleaner.qt_music_dialogs import PageOrganizer, ExportLayout


@pytest.fixture(scope='session')
def application():
    app=QApplication.instance() or QApplication([])
    configure_appearance(app)
    return app


@pytest.fixture
def window(application,monkeypatch):
    errors=[]
    for module in ['preview_cleaner.qt_music','preview_cleaner.qt_music_dialogs','preview_cleaner.qt_tools','preview_cleaner.qt_prepare']:
        monkeypatch.setattr(module+'.warn',lambda parent,text:errors.append(str(text)))
    shell=CantusWindow();shell.show();application.processEvents()
    yield shell,application,errors
    shell.closing=True;shell.close();delete(shell);application.processEvents()


def settle(shell,app,timeout=30):
    deadline=time.monotonic()+timeout
    while time.monotonic()<deadline:
        app.processEvents()
        busy=any(r.job for r in shell.runners) or shell.prepare.job or any(getattr(d,'running',False) for d in shell.dialogs)
        if not busy:
            # Drain callbacks queued after completion, e.g. batch next_file.
            app.processEvents()
            if not any(r.job for r in shell.runners) and not any(getattr(d,'running',False) for d in shell.dialogs):return
        time.sleep(.01)
    raise AssertionError('Worker did not finish')


@pytest.fixture
def score(tmp_path):
    path=tmp_path/'score.pdf'
    with pymupdf.open() as doc:
        for i in range(3):
            page=doc.new_page();page.insert_text((50,50),f'Choir score {i+1}')
        doc.save(path)
    return path


def test_notes_project_roundtrip_and_editable_export(window,score,tmp_path):
    shell,app,errors=window;notes=shell.music_for('practice')
    original=score.read_bytes();notes.add_paths([str(score)]);settle(shell,app)
    assert len(notes.model['tracks'])==1 and not errors
    notes.place_note();notes.page_click(.1,.2);settle(shell,app)
    notes.note_text.setPlainText('Kinh Lạy Cha');assert notes.commit();notes.render();settle(shell,app)
    assert notes.note()['scope']=='song'
    notes.move_note(.05,.02);settle(shell,app)
    assert notes.note()['rect'][0]==pytest.approx(.15)
    project=tmp_path/'music.pcset';assert notes.save_project(project);settle(shell,app)
    assert project.exists() and not notes.dirty
    notes.export(tmp_path/'annotated.pdf');settle(shell,app)
    assert not errors
    with pymupdf.open(tmp_path/'annotated.pdf') as doc:
        assert len(list(doc[0].annots()))==1
    assert score.read_bytes()==original
    notes.note_text.setPlainText('Private rehearsal note');notes.print_note.setChecked(False);assert notes.commit()
    notes.export(tmp_path/'private.pdf');settle(shell,app)
    with pymupdf.open(tmp_path/'private.pdf') as doc:assert not list(doc[0].annots() or [])
    notes.undo()
    settle(shell, app)
    assert not notes.dirty and notes.note()['text'] == 'Kinh Lạy Cha' and notes.note()['print']
    notes.open_project(project);settle(shell,app)
    assert notes.track()['notes'][0]['text']=='Kinh Lạy Cha'
    assert not errors


@pytest.fixture
def songs(tmp_path):
    paths = []
    for name in ('Alpha', 'Beta', 'Gamma'):
        path = tmp_path / f'{name}.pdf'
        with pymupdf.open() as doc:
            doc.new_page().insert_text((40, 50), name)
            doc.save(path)
        paths.append(str(path))
    return paths


@pytest.mark.parametrize('mode', ['join', 'split'])
def test_cancel_notes_handoff_keeps_page_tool_and_selection(window, songs, monkeypatch, mode):
    shell, app, errors = window
    notes = shell.music_for('practice')
    notes.add_paths(songs[:1])
    settle(shell, app)
    tool = shell.open_tool(mode)
    tool.add_paths(songs[1:] if mode == 'join' else songs[2:])
    settle(shell, app)
    tool.list.setCurrentRow(len(tool.rows) - 1)
    before = deepcopy(tool.rows)
    monkeypatch.setattr(QMessageBox, 'question', lambda *_: QMessageBox.StandardButton.Cancel)
    tool.organize()
    settle(shell, app)
    assert tool in shell.dialogs and tool.isVisible()
    assert tool.rows == before and tool.list.currentRow() == len(before) - 1
    assert notes.track()['source_name'] == 'Alpha.pdf'
    monkeypatch.setattr(QMessageBox, 'question', lambda *_: QMessageBox.StandardButton.Discard)
    tool.organize()
    settle(shell, app)
    assert tool not in shell.dialogs
    assert notes.track()['source_name'] == 'Gamma.pdf' and not errors


@pytest.mark.parametrize('action', ['close', 'select', 'cancel'])
def test_join_handoff_respects_changes_during_import(window, songs, action):
    shell, app, errors = window
    tool = shell.open_tool('join')
    tool.add_paths(songs)
    settle(shell, app)
    tool.organize()
    notes = shell.music['practice']
    assert notes.runner.job is not None
    if action == 'close':
        tool.close()
    elif action == 'select':
        tool.list.setCurrentRow(1)
    else:
        notes.cancel()
    settle(shell, app)
    if action == 'cancel':
        assert not notes.model['tracks'] and tool in shell.dialogs
    else:
        assert notes.track()['source_name'] == 'Alpha.pdf'
        if action == 'select':
            assert tool in shell.dialogs and tool.list.currentRow() == 1
        else:
            assert tool not in shell.dialogs
    assert not errors


def test_collection_switch_after_title_edit_keeps_inspector_and_selection_in_sync(window, songs):
    shell, app, errors = window
    service = shell.music_for('service')
    service.add_paths(songs)
    settle(shell, app)
    service.song_title.setText('Nhập lễ')
    service.tracks.setCurrentRow(1)
    settle(shell, app)
    assert service.track_index == service.tracks.currentRow() == 1
    assert service.song_title.text() == 'Beta'
    assert service.tracks.item(0).text().startswith('Nhập lễ\n')
    service.remove_track()
    settle(shell, app)
    assert [track['title'] for track in service.model['tracks']] == ['Nhập lễ', 'Gamma']
    assert not errors


@pytest.mark.parametrize('mode', ['join', 'service'])
def test_reordered_rows_match_export_and_active_document(window, songs, tmp_path, mode):
    shell, app, errors = window
    tool = shell.open_tool('join') if mode == 'join' else shell.music_for('service')
    tool.add_paths(songs)
    settle(shell, app)
    items = tool.list if mode == 'join' else tool.tracks
    items.setCurrentRow(1)
    settle(shell, app)
    # Simulate the final list state after Qt moves the active row to the bottom.
    items.blockSignals(True)
    items.insertItem(2, items.takeItem(1))
    items.setCurrentRow(2)
    items.blockSignals(False)
    items.reordered.emit()
    assert items.currentRow() == 2 and items.currentItem().text().startswith('Beta')
    if mode == 'join':
        assert 'Beta.pdf' in tool.status.text()
    else:
        assert tool.track()['title'] == tool.song_title.text() == 'Beta'
    output = tmp_path / f'{mode}.pdf'
    tool.export(output)
    settle(shell, app)
    with pymupdf.open(output) as pdf:
        assert [page.get_text().strip() for page in pdf] == ['Alpha', 'Gamma', 'Beta']
    if mode == 'service':
        tool.undo()
        settle(shell, app)
        assert items.currentRow() == 1 and tool.song_title.text() == 'Beta'
    assert not errors


@pytest.mark.parametrize('mode', ['join', 'service'])
@pytest.mark.parametrize('broken', ['missing', 'duplicate'])
def test_incomplete_reorder_restores_list_without_losing_rows(window, songs, mode, broken):
    shell, app, errors = window
    tool = shell.open_tool('join') if mode == 'join' else shell.music_for('service')
    tool.add_paths(songs)
    settle(shell, app)
    items = tool.list if mode == 'join' else tool.tracks
    original = [items.item(i).data(Qt.ItemDataRole.UserRole) for i in range(3)]
    rows = tool.rows if mode == 'join' else tool.model['tracks']
    before = deepcopy(rows)
    items.blockSignals(True)
    if broken == 'missing':
        items.takeItem(2)
    else:
        items.item(2).setData(Qt.ItemDataRole.UserRole, original[1])
    items.blockSignals(False)
    items.reordered.emit()
    assert items.count() == 3
    assert [items.item(i).data(Qt.ItemDataRole.UserRole) for i in range(3)] == original
    assert (tool.rows if mode == 'join' else tool.model['tracks']) == before
    assert not errors


def test_join_keeps_selected_pdf_when_adding_and_removing(window, songs):
    shell, app, errors = window
    join = shell.open_tool('join')
    join.add_paths(songs[:2])
    settle(shell, app)
    join.list.setCurrentRow(1)
    join.add_paths(songs[2:])
    settle(shell, app)
    assert join.list.currentRow() == 1 and 'Beta.pdf' in join.status.text()
    join.remove()
    assert join.list.currentRow() == 1 and 'Gamma.pdf' in join.status.text()
    join.remove()
    join.remove()
    assert not join.rows and not join.preview.isVisible()
    assert '.pdf' not in join.status.text() and not errors


def test_invalid_note_retains_draft_and_selection_until_corrected(window, songs):
    shell, app, errors = window
    service = shell.music_for('service')
    service.add_paths(songs[:2])
    settle(shell, app)
    for y in [.1, .5]:
        service.place_note()
        service.page_click(.1, y)
        settle(shell, app)
    active = service.note_id
    service.note_text.setPlainText('   ')
    service.notes.setCurrentRow(0)
    assert service.notes.currentRow() == 1 and service.note_id == active
    service.tracks.setCurrentRow(1)
    assert service.track_index == service.tracks.currentRow() == 0
    assert service.editing and service.note_text.toPlainText() == '   '
    assert len(errors) == 2 and all('characters' in text for text in errors)
    service.note_text.setPlainText('Nhắc riêng')
    service.print_note.setChecked(False)
    service.apply_and_render()
    settle(shell, app)
    assert 'Nhắc riêng · Private' in service.notes.currentItem().text()
    service.notes.setCurrentRow(0)
    settle(shell, app)
    assert service.notes.currentRow() == 0 and service.note_id != active


@pytest.mark.parametrize('switch', ['page', 'song'])
def test_click_while_switching_pages_cannot_annotate_the_wrong_score(window, score, songs, switch):
    from PySide6.QtTest import QTest
    shell, app, errors = window
    workspace = shell.music_for('practice' if switch == 'page' else 'service')
    workspace.add_paths([str(score)] if switch == 'page' else songs[:2])
    settle(shell, app)
    view = workspace.view
    old_point = view.mapFromScene(view.rect.center())
    before = deepcopy(workspace.model)
    workspace.place_note()
    if switch == 'page':
        workspace.go(1)
    else:
        workspace.tracks.setCurrentRow(1)
    job = workspace.runner.job
    assert job and not workspace.placing
    workspace.place_note()
    QTest.mouseClick(view.viewport(), Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, old_point)
    assert workspace.model == before and workspace.runner.job is job
    assert not view.scene().items() and view.rect.isEmpty()
    settle(shell, app)
    assert workspace.placing and not view.rect.isEmpty()
    QTest.mouseClick(view.viewport(), Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier,
                     view.mapFromScene(view.rect.center()))
    settle(shell, app)
    assert workspace.note()['page'] == workspace.page and not workspace.placing
    assert len(workspace.track()['notes']) == 1 and not errors


@pytest.mark.parametrize('action', ['save', 'export', 'cancel', 'failure'])
def test_preview_resumes_after_interrupted_page_load(window, score, tmp_path, action):
    shell, app, errors = window
    notes = shell.music_for('practice')
    notes.add_paths([str(score)])
    settle(shell, app)
    notes.go(1)
    interrupted = notes.runner.job
    if action == 'save':
        assert notes.save_project(tmp_path / 'draft.pcset')
        status = 'Project saved'
    elif action == 'export':
        notes.export(tmp_path / 'copy.pdf')
        status = 'Exported'
    else:
        notes.open_project(tmp_path / 'missing.pcset')
        if action == 'cancel':
            notes.cancel()
            status = 'Cancelled'
    settle(shell, app)
    assert interrupted.closed and notes.page == 1
    assert not notes.view.rect.isEmpty() and len(notes.view.scene().items()) == 1
    if action == 'failure':
        assert len(errors) == 1 and notes.status.text() == errors[0]
    else:
        assert not errors and notes.status.text().startswith(status)


@pytest.mark.parametrize('gesture', ['outside', 'right', 'page_change', 'escape', 'move'])
def test_note_drag_only_commits_a_completed_left_drag(window, score, gesture):
    from PySide6.QtCore import QPoint
    from PySide6.QtTest import QTest
    shell, app, errors = window
    notes = shell.music_for('practice')
    notes.add_paths([str(score)])
    settle(shell, app)
    notes.place_note()
    notes.page_click(.1, .2)
    settle(shell, app)
    before = deepcopy(notes.model)
    view = notes.view
    start = view.mapFromScene(view.outline.rect().center())
    end = view.mapFromScene(view.rect.center())
    left, no_modifier = Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier
    if gesture == 'right':
        QTest.mouseClick(view.viewport(), left, no_modifier, start)
    button = Qt.MouseButton.RightButton if gesture == 'right' else left
    QTest.mousePress(view.viewport(), button, no_modifier, start)
    QTest.mouseMove(view.viewport(), end)
    if gesture == 'page_change':
        notes.go(1)
        assert view.start is None and not view.drag_note
    if gesture == 'escape':
        shell.escape()
    QTest.mouseRelease(view.viewport(), button, no_modifier, QPoint(-20, -20) if gesture == 'outside' else end)
    settle(shell, app)
    if gesture == 'move':
        assert notes.note()['rect'][:2] == pytest.approx([.25, .425], abs=.01)
        assert len(notes.history) == 2
    else:
        assert notes.model == before
    assert not errors
    if gesture != 'page_change':
        assert view.outline.pos().isNull()
    assert not view.drag_note and view.start is None


def test_move_during_page_load_restarts_preview_of_selected_song(window, songs):
    shell, app, errors = window
    service = shell.music_for('service')
    service.add_paths(songs)
    settle(shell, app)
    service.place_note()
    service.tracks.setCurrentRow(1)
    assert not service.placing and service.runner.job
    service.move(1)
    assert service.runner.job and service.runner.rendering
    settle(shell, app)
    assert service.track()['title'] == 'Beta' and service.tracks.currentRow() == 2
    assert not errors


@pytest.mark.parametrize('action', ['empty', 'draft', 'apply', 'move', 'noop'])
def test_undo_preserves_active_note_and_recognizes_saved_project(window, score, tmp_path, monkeypatch, action):
    shell, app, errors = window
    notes = shell.music_for('practice')
    notes.add_paths([str(score)])
    settle(shell, app)
    notes.go(2)
    settle(shell, app)
    notes.place_note()
    notes.page_click(.2, .3)
    settle(shell, app)
    identity = notes.note_id
    project = tmp_path / 'saved.pcset'
    assert notes.save_project(project)
    settle(shell, app)
    original = project.read_bytes()
    notes.open_project(project)
    settle(shell, app)
    notes.notes.setCurrentRow(0)
    settle(shell, app)
    assert notes.page == 2 and not notes.history
    before = deepcopy(notes.model)
    if action == 'draft':
        notes.note_text.setPlainText('   ')
    elif action == 'apply':
        notes.note_text.setPlainText('Thay đổi')
        assert notes.commit()
    elif action == 'move':
        notes.move_note(.1, .1)
        settle(shell, app)
    elif action == 'noop':
        notes.title.setText('Temporary')
        notes.title.setText(before['title'])
        assert notes.commit()
    if action != 'noop':
        notes.undo()
        settle(shell, app)
    assert notes.page == 2 and notes.note_id == identity and notes.notes.currentRow() == 0
    assert notes.note_text.toPlainText() == 'New note' and notes.view.outline is not None
    assert not notes.history and notes.model == before and not errors
    assert not notes.dirty and not notes.editing and notes.saved.text() == 'Saved'
    prompts = []
    monkeypatch.setattr(QMessageBox, 'question', lambda *args: prompts.append(args) or QMessageBox.StandardButton.Cancel)
    assert shell.close() and not prompts
    assert project.read_bytes() == original


def test_undo_differentiates_new_project_and_previous_save(window, tmp_path):
    shell, app, errors = window
    service = shell.music_for('service')
    service.undo()
    assert service.saved.text() == 'New project'
    service.title.setText('Mùa Vọng')
    assert service.commit()
    service.undo()
    assert not service.dirty and service.saved.text() == 'New project'
    for title in ('First', 'Second'):
        service.title.setText(title)
        assert service.save_project(tmp_path / 'collection.pcset')
        settle(shell, app)
    service.title.setText('Third')
    assert service.commit()
    service.undo()
    assert service.model['title'] == 'Second' and not service.dirty
    service.undo()
    assert service.model['title'] == 'First' and service.dirty
    assert service.saved.text() == 'Unsaved changes' and not errors


def test_collection_history_survives_reordering_and_deleting_a_note_or_song(window, score, tmp_path):
    shell, app, errors = window
    service = shell.music_for('service')
    service.add_paths([str(score), str(score)])
    settle(shell, app)
    service.go(1)
    settle(shell, app)
    service.place_note()
    service.page_click(.2, .3)
    settle(shell, app)
    project = tmp_path / 'two-songs.pcset'
    assert service.save_project(project)
    settle(shell, app)
    original = project.read_bytes()
    saved = deepcopy(service.model)
    selected = service.track()['id']
    service.move(1)
    assert service.dirty
    service.move(-1)
    assert service.model == saved and not service.dirty
    service.move(1)
    service.undo()
    settle(shell, app)
    assert service.track()['id'] == selected and service.page == 1 and service.note()
    service.delete_note()
    settle(shell, app)
    assert service.dirty and not service.track()['notes']
    service.undo()
    settle(shell, app)
    assert service.model == saved and service.page == 1 and not service.dirty
    service.remove_track()
    settle(shell, app)
    assert service.dirty and service.track()['id'] != selected
    service.undo()
    settle(shell, app)
    assert service.model == saved and not service.dirty and service.track()['id'] != selected
    assert project.read_bytes() == original and not errors


def test_collection_reordering_crop_undo_and_portability(window,score,tmp_path):
    shell,app,errors=window;collection=shell.music_for('service')
    second=tmp_path/'second.pdf';second.write_bytes(score.read_bytes())
    collection.add_paths([str(score),str(second)]);settle(shell,app)
    assert len(collection.model['tracks'])==2
    collection.track_index=1;collection.refresh_tracks();collection.load_fields();collection.move(-1)
    assert collection.track()['source_name']=='second.pdf'
    organizer=PageOrganizer(collection);organizer.show();settle(shell,app)
    organizer.grid.item(0).setSelected(True);organizer.rotate();settle(shell,app)
    organizer.margins[0].setValue(5);organizer.crop();settle(shell,app)
    organizer.kept={0,2};organizer.apply();app.processEvents()
    assert collection.track()['pages']==[0,2]
    assert collection.track()['page_edits']['0']['rotation']==90
    assert collection.track()['page_edits']['0']['crop'][0]==pytest.approx(.05)
    collection.undo();settle(shell,app)
    assert collection.track()['pages']==[0,1,2]
    project=tmp_path/'service.pcset';collection.save_project(project);settle(shell,app)
    score.unlink();second.unlink()
    collection.open_project(project);settle(shell,app)
    collection.export(tmp_path/'service.pdf');settle(shell,app)
    assert (tmp_path/'service.pdf').exists() and not errors


def test_save_as_preserves_existing_project(window, score, tmp_path):
    shell, app, errors = window
    notes = shell.music_for('practice')
    notes.add_paths([str(score)])
    settle(shell, app)
    project = tmp_path / 'notes.pcset'
    assert notes.save_project(project)
    settle(shell, app)
    original = project.read_bytes()
    notes.title.setText('Another edition')
    assert notes.save_project(project, save_as=True)
    settle(shell, app)
    assert project.read_bytes() == original
    assert Path(notes.project_path) == tmp_path / 'notes (2).pcset'
    assert not errors


@pytest.mark.parametrize('stage', ['prompt', 'destination', 'saving'])
def test_new_project_keeps_edits_since_confirmation(window, score, tmp_path, monkeypatch, stage):
    shell, app, errors = window
    notes = shell.music_for('practice')
    notes.add_paths([str(score)])
    settle(shell, app)
    project = tmp_path / 'notes.pcset'
    notes.title.setText('First draft')

    def answer(*args):
        if stage == 'prompt':
            notes.title.setText('New edit')
            return QMessageBox.StandardButton.Discard
        return QMessageBox.StandardButton.Save

    def choose(*args):
        if stage == 'destination':
            notes.title.setText('New edit')
        return str(project)

    monkeypatch.setattr(QMessageBox, 'question', answer)
    monkeypatch.setattr('preview_cleaner.qt_music.choose_save', choose)
    notes.new()
    if stage == 'saving':
        assert notes.runner.job
        notes.title.setText('New edit')
    settle(shell, app)
    assert notes.editing and notes.title.text() == 'New edit' and notes.track()
    assert project.exists() == (stage == 'saving')
    if stage == 'saving':
        assert notes.saved_model['title'] == 'First draft'
        assert notes.save_project()
        settle(shell, app)
        assert notes.saved_model['title'] == 'New edit' and Path(notes.project_path) == project
    assert not errors


@pytest.mark.parametrize('kind', ['practice', 'service'])
def test_import_keeps_newer_edits_and_releases_staging(window, songs, monkeypatch, kind):
    shell, app, errors = window
    workspace = shell.music_for(kind)
    workspace.add_paths(songs[:1])
    settle(shell, app)
    before = deepcopy(workspace.model)
    assets = set(Path(workspace.session).iterdir())
    accepted = []
    monkeypatch.setattr(QMessageBox, 'question', lambda *a: QMessageBox.StandardButton.Discard)
    workspace.add_paths(songs[1:2], on_imported=lambda: accepted.append(True))
    assert workspace.runner.job
    workspace.title.setText('New edit')
    settle(shell, app)
    assert workspace.model == before and workspace.editing and workspace.title.text() == 'New edit'
    assert set(Path(workspace.session).iterdir()) == assets and not accepted and not errors


@pytest.mark.parametrize('overwrite', [False, True])
def test_cancel_after_project_written_allows_next_save(window, score, tmp_path, overwrite):
    shell, app, errors = window
    notes = shell.music_for('practice')
    notes.add_paths([str(score)])
    settle(shell, app)
    project = tmp_path / 'notes.pcset'
    if overwrite:
        assert notes.save_project(project)
        settle(shell, app)
    notes.title.setText('Published')
    continued = []
    assert notes.save_project(project, after=lambda: continued.append(True))
    assert notes.runner.job.process.wait(timeout=10) == 0
    published = project.read_bytes()
    # Reproduce cancellation between publication and the final worker report.
    (notes.runner.job.folder / 'report.json').unlink()
    notes.cancel()
    assert not continued and not notes.dirty and notes.project_path == str(project)
    assert notes.runner.on_cancel is None
    notes.title.setText('Next save')
    assert notes.save_project()
    settle(shell, app)
    assert not errors and not notes.dirty and project.read_bytes() != published
    assert list(tmp_path.glob('*.pcset')) == [project]


@pytest.mark.parametrize('change', ['replaced', 'missing_receipt', 'truncated_hash'])
def test_cancel_does_not_adopt_uncertain_save_as(window, score, tmp_path, change):
    import json
    shell, app, errors = window
    notes = shell.music_for('practice')
    notes.add_paths([str(score)])
    settle(shell, app)
    project = tmp_path / 'notes.pcset'
    assert notes.save_project(project)
    settle(shell, app)
    baseline = notes.project_path, notes.project_hash, notes.saved_model
    notes.title.setText('Other edition')
    assert notes.save_project(project, save_as=True)
    job = notes.runner.job
    assert job.process.wait(timeout=10) == 0
    other = tmp_path / 'notes (2).pcset'
    marker = job.folder / 'publishing.json'
    if change == 'replaced':
        replacement = tmp_path / 'replacement'
        replacement.write_bytes(b'Externally replaced')
        replacement.replace(other)
    elif change == 'missing_receipt':
        marker.unlink()
    else:
        data = json.loads(marker.read_text())
        data['project_hash'] = data['project_hash'][:8]
        marker.write_text(json.dumps(data))
    before = other.read_bytes()
    notes.cancel()
    assert (notes.project_path, notes.project_hash, notes.saved_model) == baseline
    assert notes.dirty and notes.title.text() == 'Other edition' and not errors
    assert other.read_bytes() == before and not job.folder.exists()


@pytest.mark.parametrize('action', ['move', 'link', 'link_loop'])
def test_save_conflict_preserves_edits_for_save_as(window, score, tmp_path, action):
    shell, app, errors = window
    notes = shell.music_for('practice')
    notes.add_paths([str(score)])
    settle(shell, app)
    project = tmp_path / 'music.pcset'
    assert notes.save_project(project)
    settle(shell, app)
    original = project.read_bytes()
    moved = project.rename(tmp_path / 'moved.pcset')
    if action != 'move':
        try:
            project.symlink_to(moved if action == 'link' else project)
        except (OSError, NotImplementedError):
            pytest.skip('Symbolic links unavailable')
    notes.title.setText('Bản chỉnh sửa')
    continued = []
    notes.save_project(after=lambda: continued.append(True))
    settle(shell, app)
    assert not continued and notes.dirty and notes.title.text() == 'Bản chỉnh sửa'
    assert len(errors) == 1 and 'Save As' in errors[0]
    if action == 'move':
        assert not project.exists()
    else:
        assert project.is_symlink()
    recovered = tmp_path / 'recovered.pcset'
    assert notes.save_project(recovered, save_as=True)
    settle(shell, app)
    assert not notes.dirty and moved.read_bytes() == original
    notes.new()
    notes.open_project(recovered)
    settle(shell, app)
    assert notes.model['title'] == 'Bản chỉnh sửa' and len(errors) == 1


def test_organizer_preserves_selected_order_at_boundaries(window, score):
    shell, app, errors = window
    notes = shell.music_for('practice')
    notes.add_paths([str(score)])
    settle(shell, app)
    dialog = PageOrganizer(notes)
    try:
        dialog.grid.item(0).setSelected(True)
        dialog.grid.item(1).setSelected(True)
        dialog.move(-1)
        assert dialog.order == [0, 1, 2]
        dialog.move(1)
        assert dialog.order == [2, 0, 1]
        dialog.move(1)
        assert dialog.order == [2, 0, 1]
        assert not errors
    finally:
        dialog.reject()


@pytest.fixture
def long_organizer(window, tmp_path):
    shell, app, errors = window
    path = tmp_path / 'long.pdf'
    with pymupdf.open() as doc:
        for index in range(13):
            doc.new_page().insert_text((50, 100), f'Page {index+1}')
        doc.save(path)
    notes = shell.music_for('practice')
    notes.add_paths([str(path)])
    settle(shell, app)
    dialog = PageOrganizer(notes)
    try:
        yield dialog
    finally:
        dialog.reject()


def test_organizer_select_all_survives_edits_across_groups(window, long_organizer):
    dialog = long_organizer
    dialog.select_all()
    dialog.rotate()
    dialog.keep(False)
    assert not dialog.kept
    dialog.keep(True)
    assert len(dialog.kept) == 13 and not window[2]


@pytest.mark.parametrize('direction', [1, -1])
def test_organizer_follows_selected_page_across_groups(long_organizer, direction):
    dialog = long_organizer
    if direction < 0:
        dialog.change_batch(1)
    page = 11 if direction > 0 else 12
    dialog.grid.item(11 if direction > 0 else 0).setSelected(True)
    dialog.move(direction)
    assert dialog.order[11:] == [12, 11]
    assert dialog.batch == (1 if direction > 0 else 0)
    assert dialog.selected() == [page]
    dialog.rotate()
    dialog.keep(False)
    assert dialog.track['page_edits'][str(page)]['rotation'] == 90
    assert dialog.kept == set(range(13)) - {page}
    dialog.move(-direction)
    assert dialog.order == list(range(13)) and dialog.selected() == [page]


def test_organizer_keeps_both_pages_when_move_splits_selection(long_organizer):
    dialog = long_organizer
    for index in (10, 11):
        dialog.grid.item(index).setSelected(True)
    dialog.move(1)
    assert dialog.order[10:] == [12, 10, 11]
    assert set(dialog.targets()) == {10, 11}
    dialog.keep(False)
    assert dialog.kept == set(range(13)) - {10, 11}
    dialog.move(-1)
    assert dialog.order == list(range(13)) and set(dialog.selected()) == {10, 11}


def test_organizer_boundary_navigation_does_not_drop_selection(long_organizer):
    dialog = long_organizer
    dialog.grid.item(2).setSelected(True)
    dialog.change_batch(-1)
    assert dialog.selected() == [2]
    dialog.change_batch(1)
    assert not dialog.targets()
    dialog.grid.item(0).setSelected(True)
    dialog.change_batch(1)
    assert dialog.selected() == [12]


def test_organizer_export_and_undo_across_groups(window, long_organizer, tmp_path):
    shell, app, errors = window
    dialog = long_organizer
    notes = dialog.owner
    before = deepcopy(notes.model)
    dialog.grid.item(11).setSelected(True)
    dialog.move(1)
    dialog.rotate()
    dialog.change_batch(-1)
    dialog.grid.item(0).setSelected(True)
    dialog.keep(False)
    dialog.apply()
    assert notes.track()['pages'] == [*range(1, 11), 12, 11]
    path = tmp_path / 'reordered.pdf'
    notes.export(path)
    settle(shell, app)
    assert not errors
    with pymupdf.open(path) as output:
        assert [p.get_text().strip() for p in output] == [f'Page {i}' for i in [*range(2, 12), 13, 12]]
        assert output[11].rotation == 90 and output[10].rotation == 0
    notes.undo()
    settle(shell, app)
    assert notes.model == before and not errors


@pytest.mark.parametrize('operation', ['reset', 'rotate', 'margins'])
def test_organizer_noop_does_not_dirty_saved_project(window, score, tmp_path, operation):
    shell, app, errors = window
    notes = shell.music_for('practice')
    notes.add_paths([str(score)])
    settle(shell, app)
    notes.save_project(tmp_path / 'clean.pcset')
    settle(shell, app)
    original = deepcopy(notes.model)
    notes.approved_model = deepcopy(original)
    dialog = PageOrganizer(notes)
    dialog.grid.item(0).setSelected(True)
    if operation == 'rotate':
        for _ in range(4):
            dialog.rotate()
    elif operation == 'reset':
        dialog.reset()
    else:
        dialog.crop()
    dialog.apply()
    assert notes.model == original and notes.approved_model == original
    assert not errors and not notes.history and not notes.dirty


def test_organizer_keeps_thumbnail_when_omitting_or_restoring(window, long_organizer):
    shell, app, errors = window
    dialog = long_organizer
    settle(shell, app)
    dialog.grid.item(3).setSelected(True)
    assert not dialog.grid.item(3).icon().isNull()
    for keep in [False, True]:
        dialog.keep(keep)
        assert not dialog.runner.job and not dialog.grid.item(3).icon().isNull()
        assert (3 in dialog.kept) == keep
        assert ('Omitted' in dialog.grid.item(3).text()) != keep
    assert not errors


def test_organizer_resumes_thumbnails_after_early_crop(window, long_organizer):
    shell, app, errors = window
    dialog = long_organizer
    assert dialog.runner.rendering and dialog.runner.job
    dialog.grid.item(0).setSelected(True)
    dialog.auto_crop()
    assert not dialog.apply_button.isEnabled() and not dialog.grid.isEnabled()
    settle(shell, app)
    assert dialog.apply_button.isEnabled() and dialog.grid.isEnabled()
    assert all(not dialog.grid.item(i).icon().isNull() for i in range(12))
    assert not errors


def test_organizer_keeps_thumbnails_when_moving_and_rerenders_only_rotation(window, long_organizer, monkeypatch):
    shell, app, errors = window
    dialog = long_organizer
    settle(shell, app)
    requests = []
    launch = dialog.launch

    def capture(operation, callback, **options):
        requests.append(options['pages'])
        return launch(operation, callback, **options)

    monkeypatch.setattr(dialog, 'launch', capture)
    dialog.grid.item(1).setSelected(True)
    dialog.move(1)
    assert not requests
    dialog.rotate()
    settle(shell, app)
    assert requests == [[1]] and not errors
    assert all(not dialog.grid.item(i).icon().isNull() for i in range(12))


def test_organizer_allows_exact_five_percent_crop(window, long_organizer):
    dialog = long_organizer
    dialog.grid.item(0).setSelected(True)
    dialog.margins[0].setValue(90)
    dialog.margins[2].setValue(5)
    dialog.crop()
    assert not window[2]
    dialog.apply()
    assert not window[2]
    assert dialog.owner.track()['page_edits']['0']['crop'] == pytest.approx([.9, 0, .95, 1])


def test_organizer_revert_cancels_pending_crop(window, long_organizer):
    shell, app, errors = window
    dialog = long_organizer
    before = deepcopy(dialog.owner.model)
    dialog.grid.item(0).setSelected(True)
    dialog.rotate()
    dialog.auto_crop()
    assert dialog.runner.job and not dialog.runner.rendering
    dialog.apply()
    assert dialog.owner.model == before and dialog.runner.job
    dialog.revert()
    settle(shell, app)
    assert dialog.model == before and not errors


def test_organizer_invalid_selection_can_be_corrected_without_mutating_draft(window, long_organizer, monkeypatch):
    import preview_cleaner.music_library as library
    errors = window[2]
    dialog = long_organizer
    original = deepcopy(dialog.model)
    dialog.select_all()
    dialog.keep(False)
    dialog.grid.clearSelection()
    dialog.grid.item(0).setSelected(True)
    dialog.keep(True)
    with monkeypatch.context() as patch:
        patch.setattr(library, 'MAX_MANIFEST', 1)
        dialog.apply()
    assert errors and 'size limit' in errors[-1]
    assert dialog.owner.model == original and dialog.model == original
    assert dialog.kept == {0}
    dialog.apply()
    assert dialog.owner.track()['pages'] == [0]


@pytest.mark.parametrize('options', [None, {'cover': True}, {'numbers': True, 'number_margin': 18.125}])
def test_layout_apply_unchanged_keeps_saved_version(window, score, tmp_path, options):
    shell, app, errors = window
    notes = shell.music_for('practice')
    notes.add_paths([str(score)])
    settle(shell, app)
    if options is not None:
        notes.apply_model(dict(notes.model, export_options=options))
    assert notes.save_project(tmp_path / 'original.pcset')
    settle(shell, app)
    saved, revision, history = deepcopy(notes.model), notes.revision, deepcopy(notes.history)
    layout = ExportLayout(notes)
    layout.fields['flatten'].setChecked(True)
    layout.fields['flatten'].setChecked(False)
    assert layout.apply()
    assert notes.model == saved and notes.history == history
    assert not notes.dirty and notes.revision == revision and not errors


def test_layout_preserves_margin_until_user_changes_it(window, score):
    shell, app, errors = window
    notes = shell.music_for('practice')
    notes.add_paths([str(score)])
    settle(shell, app)
    notes.apply_model(dict(notes.model, export_options={'numbers': True, 'number_margin': 18.125}))
    layout = ExportLayout(notes)
    layout.fields['cover'].setChecked(True)
    assert layout.apply()
    assert notes.model['export_options']['number_margin'] == 18.125
    layout = ExportLayout(notes)
    layout.fields['number_margin'].setValue(25.5)
    assert layout.apply()
    assert notes.model['export_options']['number_margin'] == 25.5 and not errors


@pytest.mark.parametrize('change', ['title', 'quality'])
def test_export_rechecks_project_after_destination_dialog(window, score, tmp_path, monkeypatch, change):
    shell, app, errors = window
    notes = shell.music_for('practice')
    notes.add_paths([str(score)])
    settle(shell, app)
    path = tmp_path / 'export.pdf'

    def choose(*args):
        if change == 'title':
            notes.title.setText('Pending edit')
        else:
            notes.apply_model(dict(notes.model, export_options={'image_quality': '150 dpi · smaller file'}))
        return str(path)

    monkeypatch.setattr('preview_cleaner.qt_music.choose_save', choose)
    notes.export()
    settle(shell, app)
    assert not path.exists() and 'changed' in notes.status.text() and not errors
    if change == 'title':
        assert notes.editing and notes.title.text() == 'Pending edit'
    else:
        assert notes.approved_model is None


@pytest.mark.parametrize('action', ['cancel', 'apply', 'layout'])
def test_open_editor_cannot_overwrite_newer_project_edits(window, score, monkeypatch, action):
    shell, app, errors = window
    notes = shell.music_for('practice')
    notes.add_paths([str(score)])
    settle(shell, app)

    def edit(dialog):
        if action == 'layout':
            dialog.fields['cover'].setChecked(True)
        else:
            dialog.grid.item(0).setSelected(True)
            dialog.rotate()
        notes.title.setText('Newer edit')
        if action != 'cancel':
            assert notes.commit()
            dialog.apply()
            assert dialog.result() != QDialog.DialogCode.Accepted
        dialog.reject()
        return dialog.result()

    monkeypatch.setattr(QDialog, 'exec', edit)
    if action == 'layout':
        notes.export_layout()
    else:
        notes.organize()
    settle(shell, app)
    assert notes.title.text() == 'Newer edit' and notes.editing == (action == 'cancel')
    assert 'page_edits' not in notes.track() and 'export_options' not in notes.model and not errors


def test_export_layout_preview_quality_approval(window,score,tmp_path):
    shell,app,errors=window;notes=shell.music_for('practice');notes.add_paths([str(score)]);settle(shell,app)
    snapshots = set(Path(notes.session).rglob('*.pdf'))
    layout=ExportLayout(notes)
    layout.fields['cover'].setChecked(True);layout.fields['numbers'].setChecked(True)
    layout.fields['image_quality'].setCurrentText('150 dpi · smaller file')
    layout.show();layout.preview();settle(shell,app)
    preview = layout.preview_dialog
    assert preview.count == 4 and preview.approve_button.isEnabled()
    assert len(set(Path(notes.session).rglob('*.pdf')) - snapshots) == 2
    preview.approve_button.click();app.processEvents()
    assert set(Path(notes.session).rglob('*.pdf')) == snapshots
    assert notes.approved_model is None
    assert layout.apply() and notes.approved_model == notes.model
    notes.export(tmp_path/'reviewed.pdf');settle(shell,app)
    assert (tmp_path/'reviewed.pdf').exists() and not errors
    notes.title.setText('Changed');notes.commit();assert notes.approved_model is None


@pytest.mark.parametrize('size, expected', [
    (900, '10.0% smaller'), (1100, '10.0% larger'), (1000, 'same size'),
])
def test_preview_reports_size_change(size, expected):
    from preview_cleaner.qt_music_dialogs import size_summary
    assert expected in size_summary(1000, size)


def test_split_rejects_invalid_replacement_without_losing_plan(window, score, tmp_path):
    shell, app, errors = window
    split = shell.open_tool('split')
    split.add_paths([str(score)])
    settle(shell, app)
    split.split_mode.setCurrentText('Custom ranges')
    split.value.setText('2–3')
    before = deepcopy(split.rows), split.plan.toPlainText()
    bad = tmp_path / 'invalid.pdf'
    bad.write_bytes(b'broken')
    split.add_paths([str(bad)])
    settle(shell, app)
    assert (split.rows, split.plan.toPlainText()) == before
    assert split.list.currentRow() == 0 and split.export_button.isEnabled()
    assert len(errors) == 1 and bad.name in errors[0]
    split.export(tmp_path)
    settle(shell, app)
    with pymupdf.open(tmp_path / 'score_part-001_p002-003.pdf') as doc:
        assert len(doc) == 2 and 'Choir score 2' in doc[0].get_text()


def test_split_keeps_separate_values_for_each_mode(window, score):
    shell, app, errors = window
    split = shell.open_tool('split')
    split.add_paths([str(score)])
    settle(shell, app)
    split.split_mode.setCurrentText('Every N pages')
    split.value.setText('2')
    pairs = split.plan.toPlainText()
    split.split_mode.setCurrentText('Custom ranges')
    assert not split.value.text()
    split.value.setText('3; 1')
    custom = split.plan.toPlainText()
    split.split_mode.setCurrentText('Every page')
    assert not split.value.isVisible() and '0 pages omitted' in split.plan.toPlainText()
    split.split_mode.setCurrentText('Every N pages')
    assert split.value.text() == '2' and split.plan.toPlainText() == pairs
    split.split_mode.setCurrentText('Custom ranges')
    assert split.value.text() == '3; 1' and split.plan.toPlainText() == custom and not errors


def test_split_keeps_new_plan_during_notes_handoff(window, score):
    shell, app, errors = window
    split = shell.open_tool('split')
    split.add_paths([str(score)])
    settle(shell, app)
    split.organize()
    assert shell.music['practice'].runner.job
    split.split_mode.setCurrentText('Custom ranges')
    split.value.setText('2–3')
    settle(shell, app)
    assert split in shell.dialogs and split.value.text() == '2–3'
    assert shell.music['practice'].track()['source_name'] == score.name and not errors


@pytest.mark.parametrize('mode', ['join', 'split', 'batch'])
def test_pdf_picker_does_not_undo_newer_selection(window, songs, monkeypatch, mode):
    shell, app, errors = window
    tool = shell.open_batch() if mode == 'batch' else shell.open_tool(mode)
    tool.add_paths(songs[:1])
    settle(shell, app)

    def choose(*args):
        if mode == 'batch':
            tool.clear()
        elif mode == 'join':
            tool.remove()
        else:
            tool.add_paths(songs[1:2])
            settle(shell, app)
        return (songs[2] if mode == 'split' else songs[2:]), ''

    picker = 'getOpenFileName' if mode == 'split' else 'getOpenFileNames'
    monkeypatch.setattr('preview_cleaner.qt_tools.QFileDialog.' + picker, choose)
    tool.choose()
    settle(shell, app)
    assert [Path(row['path']).name for row in tool.rows] == (['Beta.pdf'] if mode == 'split' else [])
    selection = songs[2] if mode == 'split' else songs[2:]
    monkeypatch.setattr('preview_cleaner.qt_tools.QFileDialog.' + picker, lambda *args: (selection, ''))
    tool.choose()
    settle(shell, app)
    assert [Path(row['path']).name for row in tool.rows] == ['Gamma.pdf']
    assert not errors


@pytest.mark.parametrize('mode', ['join', 'split'])
def test_late_destination_does_not_repeat_completed_export(window, songs, tmp_path, monkeypatch, mode):
    shell, app, errors = window
    tool = shell.open_tool(mode)
    tool.add_paths(songs if mode == 'join' else songs[:1])
    settle(shell, app)
    old, current = tmp_path / 'old', tmp_path / 'current'
    old.mkdir()
    current.mkdir()

    def choose(*args):
        tool.export(current / 'joined.pdf' if mode == 'join' else current)
        settle(shell, app)
        return str(old / 'joined.pdf' if mode == 'join' else old)

    picker = 'choose_save' if mode == 'join' else 'QFileDialog.getExistingDirectory'
    monkeypatch.setattr('preview_cleaner.qt_tools.' + picker, choose)
    tool.export()
    settle(shell, app)
    assert not list(old.iterdir()) and not errors
    assert len(tool.saved_paths) == 1 and list(current.iterdir()) == [Path(tool.saved_paths[0])]


@pytest.mark.parametrize('change', ['order', 'remove', 'mode', 'ranges'])
def test_page_export_rechecks_inputs_after_choosing_destination(window, score, songs, tmp_path, monkeypatch, change):
    shell, app, errors = window
    join = change in ('order', 'remove')
    tool = shell.open_tool('join' if join else 'split')
    tool.add_paths(songs if join else [str(score)])
    settle(shell, app)
    output = tmp_path / 'results'
    output.mkdir()

    def choose(*args):
        if change == 'order':
            tool.move(1)
        elif change == 'remove':
            tool.remove()
        elif change == 'mode':
            tool.split_mode.setCurrentText('Every page')
        else:
            tool.value.setText('3')
        return str(output / 'joined.pdf' if join else output)

    if join:
        monkeypatch.setattr('preview_cleaner.qt_tools.choose_save', choose)
    else:
        tool.split_mode.setCurrentText('Custom ranges')
        tool.value.setText('1–2')
        monkeypatch.setattr('preview_cleaner.qt_tools.QFileDialog.getExistingDirectory', choose)
    tool.export()
    settle(shell, app)
    assert not list(output.iterdir()) and 'changed' in tool.status.text() and not errors
    tool.export(output / 'joined.pdf' if join else output)
    settle(shell, app)
    parts = sorted(output.iterdir())
    assert len(parts) == (3 if change == 'mode' else 1) and not errors
    with pymupdf.open(parts[0]) as doc:
        expected = 'Beta' if join else ('Choir score 3' if change == 'ranges' else 'Choir score 1')
        assert expected in doc[0].get_text()


@pytest.mark.parametrize('finish', ['done', 'cancel', 'abort_close'])
def test_split_lists_actual_saved_paths_after_completion_or_cancel(window, score, tmp_path, monkeypatch, finish):
    shell, app, errors = window
    split = shell.open_tool('split')
    split.add_paths([str(score)])
    settle(shell, app)
    existing = tmp_path / 'score_part-001_p001-001.pdf'
    existing.write_bytes(b'keep')
    split.export(tmp_path)
    if finish == 'done':
        settle(shell, app)
    else:
        assert split.runner.job.process.wait(timeout=10) == 0
        if finish == 'cancel':
            split.cancel()
        else:
            shell.music['practice'].title.setText('Draft')
            answers = iter([QMessageBox.StandardButton.Yes, QMessageBox.StandardButton.Cancel])
            monkeypatch.setattr(QMessageBox, 'question', lambda *a: next(answers))
            assert not shell.close() and split.isVisible()
    assert split.saved_button.isVisible() and '3 files' in split.status.text()
    assert ('Cancelled' in split.status.text()) == (finish != 'done')
    shown = []
    monkeypatch.setattr('preview_cleaner.qt_tools.show_text_details', lambda _, title, text, height: shown.append(text))
    split.saved_button.click()
    paths = [Path(p) for p in shown[0].splitlines()]
    assert paths == sorted(set(tmp_path.glob('score_part*.pdf')) - {existing})
    assert existing.read_bytes() == b'keep' and len(paths) == 3 and not errors
    split.split_mode.setCurrentText('Custom ranges')
    split.value.setText('1')
    split.export(tmp_path)
    assert not split.saved_button.isVisible()
    settle(shell, app)
    assert not split.saved_button.isVisible() and 'score_part-001' in split.status.text()


@pytest.mark.parametrize('completed', [1, 2])
def test_split_failure_keeps_partial_outputs_accessible(window, score, tmp_path, monkeypatch, completed):
    shell, app, errors = window
    split = shell.open_tool('split')
    split.add_paths([str(score)])
    settle(shell, app)
    # Use real output receipts, then simulate a failure before the final report.
    split.split_mode.setCurrentText('Custom ranges')
    split.value.setText('1' if completed == 1 else '1; 2')
    split.export(tmp_path)
    job = split.runner.job
    assert job.process.wait(timeout=10) == 0
    paths = sorted(str(path) for path in tmp_path.glob('score_part*.pdf'))
    before = [Path(path).read_bytes() for path in paths]
    assert len(paths) == completed
    monkeypatch.setattr(job, 'poll', lambda: [('error', 'No space left.')])
    split.runner.poll()
    assert not job.folder.exists()
    assert len(errors) == 1 and all(path in errors[0] for path in paths)
    assert split.saved_button.isVisible() and split.saved_paths == paths
    assert 'No space left.' in split.status.text() and f'{completed} file' in split.status.text()
    assert [Path(path).read_bytes() for path in paths] == before

    def failed_start(options):
        raise OSError('Cannot start the next job.')

    monkeypatch.setattr('preview_cleaner.qt_common.AssemblyJob', failed_start)
    split.export(tmp_path)
    assert not split.saved_button.isVisible() and split.saved_paths == []
    assert split.status.text() == 'Cannot start the next job.'


def test_split_large_results_and_errors_fit_window(window, monkeypatch):
    shell, app, errors = window
    split = shell.open_tool('split')
    paths = [f'/results/part-{i:03}.pdf' for i in range(300)]
    shown = []
    monkeypatch.setattr('preview_cleaner.qt_tools.show_text_details', lambda _, title, text, height: shown.append(text))
    split.report_saved(paths)
    app.processEvents()
    assert split.minimumSizeHint().height() <= split.height()
    split.saved_button.click()
    assert shown[0].splitlines() == paths
    message = 'No space left.\nFiles already saved:\n' + '\n'.join(paths)
    split.failure(message)
    app.processEvents()
    assert shown[-1] == message and 'No space left.' in split.status.text()
    assert '300 files' in split.status.text()
    assert split.minimumSizeHint().height() <= split.height() and not errors


def test_split_retains_previous_input_when_inspection_is_cancelled(window, score, tmp_path):
    shell, app, errors = window
    split = shell.open_tool('split')
    split.add_paths([str(score)])
    settle(shell, app)
    replacement = tmp_path / 'different.pdf'
    replacement.write_bytes(score.read_bytes())
    split.add_paths([str(replacement)])
    # A worker can send inspected before the final done event is available.
    split.runner.event_callback(('inspected', dict(split.rows[0], path=str(replacement))))
    split.cancel()
    assert [row['path'] for row in split.rows] == [str(score.resolve())]
    assert split.list.count() == 1 and split.export_button.isEnabled()
    split.add_paths([str(replacement)])
    settle(shell, app)
    assert [row['path'] for row in split.rows] == [str(replacement.resolve())]
    assert not errors


def test_join_inspects_each_path_once(window, score):
    shell, app, errors = window
    join = shell.open_tool('join')
    join.add_paths([str(score), str(score)])
    settle(shell, app)
    assert len(join.rows) == join.list.count() == 1
    assert not errors


def test_join_split_and_batch_no_overwrite(window,score,tmp_path):
    shell,app,errors=window
    second=tmp_path/'second.pdf';second.write_bytes(score.read_bytes())
    join=shell.open_tool('join');join.add_paths([str(score),str(second)]);settle(shell,app)
    assert len(join.rows)==2 and not errors
    # Inspection images are display-only and can exceed the worker request limit.
    join.rows[0]['thumbnail'] = 'x' * (4 * 1024 * 1024)
    dest=tmp_path/'joined.pdf';join.export(dest);settle(shell,app)
    assert not errors
    with pymupdf.open(dest) as doc:assert len(doc)==6
    split=shell.open_tool('split');split.add_paths([str(dest)]);settle(shell,app)
    split.split_mode.setCurrentText('Custom ranges');split.value.setText('1–3; 4–6')
    parts=tmp_path/'parts';parts.mkdir();split.export(parts);settle(shell,app)
    assert len(list(parts.glob('*.pdf')))==2
    batch=shell.open_batch([str(score),str(second)])
    copies=tmp_path/'copies';copies.mkdir();(copies/'score-printable.pdf').write_bytes(b'existing')
    batch.start(copies);settle(shell,app)
    assert all(r['status'].startswith('Saved') for r in batch.rows)
    assert (copies/'score-printable.pdf').read_bytes()==b'existing'
    assert (copies/'score-printable-1.pdf').exists() and not errors


@pytest.mark.parametrize('action', ['cancel', 'restart', 'close'])
def test_inspection_stops_dispatching_after_cancel(window, songs, action):
    shell, app, errors = window
    tool = shell.open_tool('split')
    runner = tool.runner
    replacements = []

    def interrupt(text):
        runner.progress.disconnect(interrupt)
        tool.cancel()
        if action == 'restart':
            tool.add_paths(songs[1:2])
            replacements.append(runner.job)
        elif action == 'close':
            tool.close()

    runner.progress.connect(interrupt)
    tool.add_paths(songs[:1])
    old = runner.job
    # Deliver progress and done in the same poll, with a real worker report.
    assert old.process.wait(timeout=10) == 0
    try:
        runner.poll()
        assert not tool.rows and not errors and not old.folder.exists()
        if action == 'restart':
            assert runner.job is replacements[0] and runner.timer.isActive()
            settle(shell, app)
            assert [Path(row['path']).name for row in tool.rows] == ['Beta.pdf']
        else:
            assert runner.job is None and not runner.timer.isActive()
        assert (tool in shell.dialogs) == (action != 'close')
    finally:
        for job in replacements:
            job.close()


@pytest.mark.parametrize('replacement', ['same', 'another', 'shutdown'])
def test_render_cancellation_cannot_overwrite_a_new_request(window, score, replacement):
    shell, app, errors = window
    notes = shell.music_for('practice')
    notes.add_paths([str(score)])
    settle(shell, app)
    notes.go(1)
    first = notes.runner.job
    assert first and notes.runner.rendering
    runner = notes.runner if replacement == 'same' else shell.music['service'].runner
    options = dict(operation='inspect', paths=[str(score)])
    jobs, completed = [], []

    def interrupt():
        if notes.runner.job:
            return
        notes.runner.changed.disconnect(interrupt)
        if replacement == 'shutdown':
            runner.shutdown()
        else:
            notes.runner.start(options, completed.append)
            jobs.append(notes.runner.job)

    notes.runner.changed.connect(interrupt)
    try:
        assert not runner.start(options, lambda result: completed.append('obsolete'))
        assert first.closed and not first.folder.exists()
        if replacement == 'shutdown':
            assert runner not in shell.runners and runner.job is None
        else:
            assert jobs and notes.runner.job is jobs[0] and not jobs[0].closed
            settle(shell, app)
            assert completed == [{'outputs': []}] and not jobs[0].folder.exists()
        assert not errors
    finally:
        for job in jobs:
            job.close()
        if runner.job:
            runner.cancel()


def test_completed_project_is_recorded_before_idle_signal(window, score, tmp_path):
    shell, app, errors = window
    notes = shell.music_for('practice')
    notes.add_paths([str(score)])
    settle(shell, app)
    published = tmp_path / 'latest.pcset'
    states = []

    def resume():
        if notes.runner.job is None:
            notes.runner.changed.disconnect(resume)
            states.append((notes.project_path, notes.dirty))
            notes.render()

    notes.runner.changed.connect(resume)
    assert notes.save_project(published)
    settle(shell, app)
    assert states == [(str(published), False)] and not errors
    assert notes.saved_model == notes.model and published.is_file()
    notes.title.setText('After render')
    assert notes.save_project()
    settle(shell, app)
    assert not errors and not notes.dirty and list(tmp_path.glob('*.pcset')) == [published]


def test_worker_callback_failure_leaves_followup_running(window, songs):
    shell, app, errors = window
    runner = shell.music['practice'].runner
    received, cleanup = [], []

    def followup(result):
        runner.start(dict(operation='inspect', paths=songs[1:2]), received.append,
                     cleanup=lambda: cleanup.append('new'))
        raise RuntimeError('First callback failed')

    assert runner.start(dict(operation='inspect', paths=songs[:1]), followup,
                        cleanup=lambda: cleanup.append('old'))
    assert runner.job.process.wait(timeout=10) == 0
    runner.poll()
    assert runner.job and runner.timer.isActive() and cleanup == ['old']
    settle(shell, app)
    assert received == [{'outputs': []}] and cleanup == ['old', 'new']
    assert errors == ['First callback failed']


@pytest.mark.parametrize('owner', ['join', 'split', 'main', 'batch', 'prepare'])
def test_old_close_answer_cannot_cancel_replacement_work(window, songs, tmp_path, monkeypatch, owner):
    shell, app, errors = window
    if owner == 'batch':
        tool = shell.open_batch(songs[:1])
        start = lambda: tool.start(tmp_path)
        runner = tool
    elif owner == 'prepare':
        tool = runner = shell.prepare
        start = lambda: tool.load_path(Path(songs[0]))
    else:
        tool = shell.open_tool('join' if owner == 'main' else owner)
        runner = tool.runner
        start = lambda: tool.add_paths(songs[:1])
    start()
    first = runner.job
    replacement = []

    def answer(*args):
        if not replacement:
            tool.cancel()
            start()
            replacement.append(runner.job)
        return QMessageBox.StandardButton.Yes

    monkeypatch.setattr(QMessageBox, 'question', answer)
    target = tool if owner in ('join', 'split') else shell
    target.close()
    assert first.closed and replacement and runner.job is replacement[0]
    assert target.isVisible() and not shell.closing
    settle(shell, app)
    assert not errors and replacement[0].closed and not replacement[0].folder.exists()
    if owner == 'batch':
        assert tool.rows[0]['status'] == 'Saved'
    elif owner == 'prepare':
        assert tool.result is not None
    else:
        assert len(tool.rows) == 1


def test_close_answer_still_applies_to_next_file_of_same_batch(window, songs, tmp_path, monkeypatch):
    shell, app, errors = window
    batch = shell.open_batch(songs)
    batch.start(tmp_path)
    first = batch.job
    assert first.process.wait(timeout=10) == 0
    jobs = []

    def answer(*args):
        batch.poll()
        batch.next_file()
        jobs.append(batch.job)
        return QMessageBox.StandardButton.Yes

    monkeypatch.setattr(QMessageBox, 'question', answer)
    assert shell.close() and shell.closing
    assert first.closed and len(jobs) == 1 and jobs[0] is not first and jobs[0].closed
    assert [r['status'] for r in batch.rows] == ['Saved', 'Cancelled', 'Cancelled']
    assert [p.name for p in tmp_path.glob('*-printable.pdf')] == ['Alpha-printable.pdf']
    assert not errors


@pytest.mark.parametrize('mode', ['join', 'batch'])
@pytest.mark.parametrize('dismiss', ['close', 'reject'])
def test_tool_close_confirms_and_releases_worker(window, score, tmp_path, monkeypatch, mode, dismiss):
    shell, app, errors = window
    initial = shell.runners[:]
    if mode == 'batch':
        dialog = shell.open_batch([str(score)])
        dialog.start(tmp_path)
        runner = dialog
    else:
        dialog = shell.open_tool(mode)
        dialog.add_paths([str(score)])
        runner = dialog.runner
    assert runner.job
    answers = iter([QMessageBox.StandardButton.No, QMessageBox.StandardButton.Yes])
    monkeypatch.setattr(QMessageBox, 'question', lambda *a, **kw: next(answers))
    try:
        getattr(dialog, dismiss)()
        assert dialog.isVisible() and runner.job and dialog in shell.dialogs
        getattr(dialog, dismiss)()
        assert not dialog.isVisible() and not runner.job
        assert dialog not in shell.dialogs and shell.runners == initial
        assert not errors
    finally:
        monkeypatch.setattr(QMessageBox, 'question', lambda *a, **kw: QMessageBox.StandardButton.Yes)


@pytest.mark.parametrize('change', ['add', 'clear', 'target', 'toggle', 'close', 'busy', 'restart'])
def test_batch_rechecks_request_after_folder_dialog(window, songs, tmp_path, monkeypatch, change):
    shell, app, errors = window
    batch = shell.open_batch(songs[:1])
    batch.remove.setChecked(True)
    batch.target.setText('Preview')
    output = tmp_path / 'stale'
    output.mkdir()

    def choose(*args):
        if change == 'add':
            batch.add_paths(songs[1:2])
        elif change == 'clear':
            batch.clear()
        elif change == 'target':
            batch.target.setText('Draft')
        elif change == 'toggle':
            batch.remove.setChecked(False)
        elif change == 'close':
            batch.close()
        elif change == 'busy':
            shell.open_tool('join').add_paths(songs)
        else:
            batch.start(tmp_path)
            settle(shell, app)
        return str(output)

    monkeypatch.setattr('preview_cleaner.qt_tools.QFileDialog.getExistingDirectory', choose)
    monkeypatch.setattr(QMessageBox, 'question', lambda *a: QMessageBox.StandardButton.Yes)
    try:
        batch.start()
        assert not batch.running and batch.job is None
        assert not list(output.iterdir()) and not errors
        if change == 'restart':
            assert batch.rows[0]['status'] == 'Saved' and '1 saved' in batch.status.text()
            assert (tmp_path / 'Alpha-printable.pdf').exists()
        elif change in ('target', 'toggle', 'add'):
            assert 'changed' in batch.status.text()
            batch.start(output)
            settle(shell, app)
            assert len(list(output.iterdir())) == (2 if change == 'add' else 1)
        elif change == 'busy':
            assert 'Another PDF task' in batch.status.text()
            settle(shell, app)
    finally:
        if batch.running:
            batch.cancel()


@pytest.mark.parametrize('action', ['clear', 'add', 'close', 'options'])
def test_batch_rechecks_request_after_stopping_preview(window, songs, tmp_path, action):
    shell, app, errors = window
    notes = shell.music_for('practice')
    notes.add_paths(songs[:1])
    settle(shell, app)
    notes.render()
    assert notes.runner.job and notes.runner.rendering
    batch = shell.open_batch(songs[:1])

    def interrupt():
        notes.runner.changed.disconnect(interrupt)
        if action == 'add':
            batch.add_paths(songs[1:2])
        elif action == 'options':
            batch.remove.toggle()
        else:
            getattr(batch, action)()

    notes.runner.changed.connect(interrupt)
    try:
        batch.start(tmp_path)
        assert batch.job is None and not batch.running and not batch.timer.isActive()
        assert not list(tmp_path.glob('*-printable.pdf')) and not errors
        if action == 'add':
            assert len(batch.rows) == 2
        if action == 'close':
            assert batch not in shell.dialogs
    finally:
        batch.cancel()


def test_batch_close_confirmation_does_not_cancel_new_run(window, score, tmp_path, monkeypatch):
    shell, app, errors = window
    batch = shell.open_batch([score])
    batch.start(tmp_path)
    first = batch.job

    def answer(*args):
        batch.cancel()
        batch.start(tmp_path)
        return QMessageBox.StandardButton.Yes

    monkeypatch.setattr(QMessageBox, 'question', answer)
    batch.reject()
    assert first.closed and batch.job is not first and batch.running and batch.isVisible()
    settle(shell, app)
    assert batch.rows[0]['status'] == 'Saved' and not errors


def test_batch_invalid_shared_option_does_not_reset_results_or_prompt(window, score, tmp_path, monkeypatch):
    shell, app, errors = window
    batch = shell.open_batch([score])
    batch.start(tmp_path)
    settle(shell, app)
    before = deepcopy(batch.rows)
    prompts = []
    monkeypatch.setattr('preview_cleaner.qt_tools.QFileDialog.getExistingDirectory', lambda *a: prompts.append(a))
    batch.remove.setChecked(True)
    batch.target.setText('x' * 41)
    batch.start()
    assert not prompts and len(errors) == 1 and '1-40' in errors[0]
    assert batch.rows == before and not batch.running


def test_batch_ignores_disabled_overlay_text(window, score, tmp_path):
    shell, app, errors = window
    batch = shell.open_batch([score])
    batch.target.setText('x' * 5000)
    batch.remove.setChecked(False)
    batch.start(tmp_path)
    settle(shell, app)
    assert batch.rows[0]['status'] == 'Saved' and not errors
    assert (tmp_path / 'score-printable.pdf').read_bytes() == score.read_bytes()


@pytest.mark.parametrize('filename', ['score-printable.pdf', 'Score-PRINTABLE.PDF'])
def test_batch_reserves_missing_input_names_and_continues(window, score, tmp_path, filename):
    shell, app, errors = window
    missing = tmp_path / filename
    missing.write_bytes(score.read_bytes())
    other = tmp_path / 'another.pdf'
    other.write_bytes(score.read_bytes())
    batch = shell.open_batch([score, missing, other])
    missing.unlink()
    batch.list.setCurrentRow(1)
    selected = batch.list.currentItem()
    batch.start(tmp_path)
    settle(shell, app)
    assert not missing.exists()
    assert [row['status'] for row in batch.rows] == ['Saved', 'Failed', 'Saved']
    assert batch.list.currentItem() is selected
    assert batch.details.toPlainText() == batch.rows[1]['detail']
    assert '2 saved' in batch.status.text() and '1 failed' in batch.status.text()
    for filename in ('score-printable-1.pdf', 'another-printable.pdf'):
        with pymupdf.open(tmp_path / filename) as doc:
            assert len(doc) == 3
    assert not errors


@pytest.mark.parametrize('when', ['row_update', 'next_scheduled'])
def test_batch_cancel_preserves_finished_copy_and_retry_uses_new_name(window, songs, tmp_path, when):
    shell, app, errors = window
    batch = shell.open_batch(songs)

    def stop_after_first(item):
        if item.text().endswith('Saved'):
            batch.list.itemChanged.disconnect(stop_after_first)
            batch.cancel()

    if when == 'row_update':
        batch.list.itemChanged.connect(stop_after_first)
    batch.start(tmp_path)
    assert batch.job.process.wait(timeout=10) == 0
    batch.poll()
    if when == 'next_scheduled':
        assert batch.next_timer.isActive()
        batch.cancel()
    settle(shell, app)
    assert [row['status'] for row in batch.rows] == ['Saved', 'Cancelled', 'Cancelled']
    assert not batch.next_timer.isActive() and 'cancelled' in batch.status.text()
    first = tmp_path / 'Alpha-printable.pdf'
    saved = first.read_bytes()
    assert not (tmp_path / 'Beta-printable.pdf').exists()
    batch.start(tmp_path)
    settle(shell, app)
    assert first.read_bytes() == saved
    assert [row['status'] for row in batch.rows] == ['Saved'] * 3
    for name in ('Alpha-printable-1', 'Beta-printable', 'Gamma-printable'):
        with pymupdf.open(tmp_path / f'{name}.pdf') as doc:
            assert doc[0].get_text().strip() == name.split('-')[0]
    assert not errors


def test_batch_cancel_during_progress_does_not_export_or_stop_restart(window, songs, tmp_path, monkeypatch):
    shell, app, errors = window
    batch = shell.open_batch(songs[:1])
    batch.start(tmp_path)
    old = batch.job
    assert old.process.wait(timeout=10) == 0
    original = batch.status.setText
    replacements = []

    def restart(text):
        monkeypatch.setattr(batch.status, 'setText', original)
        batch.cancel()
        batch.clear()
        batch.add_paths(songs[1:2])
        batch.start(tmp_path)
        replacements.append(batch.job)

    monkeypatch.setattr(batch.status, 'setText', restart)
    try:
        batch.poll()
        assert not list(tmp_path.glob('*-printable.pdf'))
        assert replacements and batch.job is replacements[0] and batch.timer.isActive()
        settle(shell, app)
        assert [p.name for p in tmp_path.glob('*-printable.pdf')] == ['Beta-printable.pdf']
        assert batch.rows[0]['status'] == 'Saved' and not errors
    finally:
        batch.cancel()
        for job in replacements:
            if job:
                job.close()


@pytest.fixture
def protected_score(score, tmp_path):
    protected = tmp_path / 'locked.pdf'
    with pymupdf.open(score) as doc:
        doc.save(protected, encryption=pymupdf.PDF_ENCRYPT_AES_256,
                 owner_pw='owner', user_pw='secret', permissions=0)
    return protected


@pytest.fixture
def restricted_score(tmp_path):
    path = tmp_path / 'restricted.pdf'
    with pymupdf.open() as doc:
        page = doc.new_page()
        page.insert_text((100, 400), 'Preview', fontsize=72,
                         morph=(pymupdf.Point(100, 400), pymupdf.Matrix(45)))
        doc.save(path, encryption=pymupdf.PDF_ENCRYPT_AES_256, owner_pw='owner', permissions=0)
    return path


def test_prepare_import_dialog_defaults_to_cancel(window, restricted_score, score):
    from PySide6.QtCore import QTimer
    shell, app, errors = window
    join = shell.open_tool('join')
    prompts = []
    def respond():
        box = app.activeModalWidget()
        if isinstance(box, QMessageBox):
            prompts.append((box.defaultButton() == box.button(QMessageBox.StandardButton.Cancel),
                            box.detailedText(), box.informativeText(), box.text()))
            box.defaultButton().click()
    timer = QTimer(join)
    timer.timeout.connect(respond)
    timer.start(20)
    try:
        join.add_paths([str(score), str(restricted_score)])
        settle(shell, app)
    finally:
        timer.stop()
    assert len(prompts) == 1 and prompts[0][:2] == (True, str(restricted_score.resolve()))
    assert 'permission' in prompts[0][2] and 'unencrypted' in prompts[0][2]
    assert 'encrypted PDF' in prompts[0][3]
    assert not join.rows and not errors and not list(Path(join.copies.name).iterdir())


def test_prepare_import_printable_password_pdf(window, score, tmp_path, monkeypatch):
    from preview_cleaner.core import clean
    shell, app, errors = window
    path = tmp_path / 'printable.pdf'
    with pymupdf.open(score) as doc:
        doc.save(path, encryption=pymupdf.PDF_ENCRYPT_AES_256, owner_pw='owner', user_pw='secret',
                 permissions=pymupdf.PDF_PERM_PRINT | pymupdf.PDF_PERM_PRINT_HQ)
    original = path.read_bytes()
    result = clean(original, password='secret', remove_overlays=False)
    assert result.report['encryption_and_permissions_preserved'] and result.pdf_bytes == original
    monkeypatch.setattr('preview_cleaner.qt_common.confirm_prepare', lambda *_: 'prepare')
    monkeypatch.setattr('preview_cleaner.qt_common.QInputDialog.getText', lambda *_: ('secret', True))
    notes = shell.music_for('practice')
    notes.add_paths([str(path)])
    settle(shell, app)
    assert notes.track()['source_name'] == path.name
    assert path.read_bytes() == original and not errors


@pytest.mark.parametrize('tool', ['join', 'split', 'practice', 'service'])
def test_prepare_in_place_import(window, score, restricted_score, protected_score, tmp_path, monkeypatch, tool):
    shell, app, errors = window
    calls = []
    def approve(parent, pending, mixed):
        calls.append((list(pending), mixed))
        return 'prepare'

    monkeypatch.setattr('preview_cleaner.qt_common.confirm_prepare', approve)
    monkeypatch.setattr('preview_cleaner.qt_common.QInputDialog.getText', lambda *_: ('secret', True))
    multiple = tool in ('join', 'service')
    paths = [restricted_score, score, protected_score] if multiple else [restricted_score]
    original = [p.read_bytes() for p in paths]
    workspace = shell.open_tool(tool) if tool in ('join', 'split') else shell.music_for(tool)
    workspace.add_paths([str(p) for p in paths])
    settle(shell, app)
    assert calls == [([str(p.resolve()) for p in paths if p != score], multiple)]
    assert not errors
    if tool in ('join', 'split'):
        assert [Path(row['path']).name for row in workspace.rows] == [p.name for p in paths]
        assert 'secret' not in str(workspace.rows)
        folder = Path(workspace.copies.name)
        assert len(list(folder.glob('*.pdf'))) == len(calls[0][0])
        dest = tmp_path / 'joined.pdf' if multiple else tmp_path
        workspace.export(dest)
        settle(shell, app)
        with pymupdf.open(workspace.saved_paths[0]) as doc:
            assert len(doc) == (7 if multiple else 1)
            assert 'Preview' in doc[0].get_text()
        if multiple:
            workspace.list.setCurrentRow(0)
            workspace.remove()
            assert len(list(folder.glob('*.pdf'))) == 1
            workspace.close()
        else:
            workspace.organize()
            settle(shell, app)
            assert shell.music['practice'].track()['source_name'] == restricted_score.name
            assert len(calls) == 1
        assert not folder.exists()
    else:
        tracks = workspace.model['tracks']
        assert [track['source_name'] for track in tracks] == [p.name for p in paths]
        assert 'secret' not in str(workspace.model)
        with pymupdf.open(Path(workspace.session) / (tracks[0]['asset'] + '.pdf')) as doc:
            assert 'Preview' in doc[0].get_text() and not doc.metadata['encryption']
        assert not list(Path(workspace.session).glob('import-*'))
    assert not errors and original == [p.read_bytes() for p in paths]


@pytest.mark.parametrize('choice', ['skip', 'cancel'])
def test_prepare_import_can_skip_or_cancel(window, score, protected_score, monkeypatch, choice):
    shell, app, errors = window
    monkeypatch.setattr('preview_cleaner.qt_common.confirm_prepare', lambda *_: choice)
    monkeypatch.setattr('preview_cleaner.qt_common.QInputDialog.getText', lambda *_: pytest.fail('password'))
    service = shell.music_for('service')
    service.add_paths([str(protected_score), str(score)])
    settle(shell, app)
    names = [t['source_name'] for t in service.model['tracks']]
    assert names == ([score.name] if choice == 'skip' else [])
    assert not errors and not list(Path(service.session).glob('import-*'))


@pytest.mark.parametrize('case', ['wrong', 'cancel', 'stale', 'changed'])
def test_prepare_import_failure_keeps_split_plan(window, score, protected_score, monkeypatch, case):
    shell, app, errors = window
    split = shell.open_tool('split')
    split.add_paths([str(score)])
    settle(shell, app)
    before = split.export_request()
    monkeypatch.setattr('preview_cleaner.qt_common.confirm_prepare', lambda *_: 'prepare')
    def answer(*_):
        if case == 'stale':
            split.cancel()
        if case == 'changed':
            protected_score.write_bytes(score.read_bytes())
        return ('wrong' if case == 'wrong' else 'secret', case != 'cancel')
    monkeypatch.setattr('preview_cleaner.qt_common.QInputDialog.getText', answer)
    split.add_paths([str(protected_score)])
    settle(shell, app)
    assert split.export_request() == before
    assert not list(Path(split.copies.name).iterdir())
    if case in ('wrong', 'changed'):
        assert ('password' if case == 'wrong' else 'changed') in errors[-1].lower()
    else:
        assert not errors


@pytest.mark.parametrize('replace_original', [False, True])
def test_prepare_import_rechecks_both_files(window, score, restricted_score, tmp_path, monkeypatch, replace_original):
    shell, app, errors = window
    monkeypatch.setattr('preview_cleaner.qt_common.confirm_prepare', lambda *_: 'prepare')
    split = shell.open_tool('split')
    split.add_paths([str(restricted_score)])
    settle(shell, app)
    path = restricted_score if replace_original else Path(split.rows[0]['snapshot']['path'])
    path.write_bytes(score.read_bytes())
    split.export(tmp_path)
    settle(shell, app)
    assert 'changed' in errors[-1].lower() and not split.saved_paths


@pytest.mark.parametrize('answer,status', [(('', False), 'Skipped'), (('wrong', True), 'Failed')])
def test_batch_password_problem_does_not_stop_later_files(
        window, score, protected_score, tmp_path, monkeypatch, answer, status):
    shell, app, errors = window
    batch = shell.open_batch([protected_score, score])
    monkeypatch.setattr('preview_cleaner.qt_tools.QInputDialog.getText', lambda *args: answer)
    batch.start(tmp_path)
    settle(shell, app)
    assert [row['status'] for row in batch.rows] == [status, 'Saved']
    assert f'1 {status.lower()}' in batch.status.text()
    assert not (tmp_path / 'locked-printable.pdf').exists()
    assert (tmp_path / 'score-printable.pdf').exists() and not errors


@pytest.mark.parametrize('restart', [False, True])
def test_password_response_cannot_resume_cancelled_batch(
        window, score, protected_score, tmp_path, monkeypatch, restart):
    shell, app, errors = window
    batch = shell.open_batch([protected_score])
    jobs = []

    class Worker:
        def __init__(self, *args):
            jobs.append(self)

        def close(self):
            pass

    def prompt(*args):
        batch.cancel()
        if restart:
            batch.clear()
            batch.add_paths([score])
            batch.start(tmp_path)
        return 'secret', True

    monkeypatch.setattr('preview_cleaner.qt_tools.CleaningJob', Worker)
    monkeypatch.setattr('preview_cleaner.qt_tools.QInputDialog.getText', prompt)
    batch.start(tmp_path)
    try:
        assert jobs == ([batch.job] if restart else [])
        assert batch.rows[0]['status'] == ('Processing' if restart else 'Cancelled')
        assert not errors
    finally:
        batch.cancel()


@pytest.mark.parametrize('action', ['copy', 'report', 'practice', 'service'])
@pytest.mark.parametrize('change', ['replace', 'options', 'close'])
def test_prepare_ignores_stale_save_dialog(window, score, songs, tmp_path, monkeypatch, action, change):
    shell, app, errors = window
    prepare = shell.prepare
    assert prepare.load_path(score)
    settle(shell, app)
    path = tmp_path / ('old.json' if action == 'report' else 'old.pdf')
    calls = []

    def choose(*args):
        calls.append(args[1])
        if change == 'replace':
            assert prepare.load_path(Path(songs[0]))
            settle(shell, app)
        elif change == 'options':
            prepare.target.setText('Draft')
        else:
            assert shell.close()
        return str(path), ''

    monkeypatch.setattr('preview_cleaner.qt_prepare.QFileDialog.getSaveFileName', choose)
    monkeypatch.setattr(prepare, 'error', lambda title, error: errors.append(str(error)))
    if action == 'report':
        prepare.save_report()
    elif action == 'copy':
        prepare.save()
    else:
        prepare.handoff(action)
    settle(shell, app)
    assert len(calls) == 1 and not path.exists() and not errors
    assert not prepare.saved_copy and shell.tabs.currentIndex() == 0
    assert not any(w.model['tracks'] for w in shell.music.values())
    if change == 'replace':
        assert prepare.path == Path(songs[0]) and prepare.result.report['page_count'] == 1
    elif change == 'close':
        assert prepare.result is None and prepare.data is None and prepare.path is None


@pytest.mark.parametrize('prompt', ['picker', 'password'])
@pytest.mark.parametrize('change', ['replace', 'close'])
def test_prepare_ignores_superseded_open_dialog(window, score, protected_score, monkeypatch, prompt, change):
    shell, app, errors = window
    prepare = shell.prepare
    previous = []

    def respond(*args):
        if change == 'replace':
            assert prepare.load_path(score)
            previous.append(prepare.job)
        else:
            assert shell.close()
        if prompt == 'password':
            return 'secret', True
        return [str(score), str(protected_score)], ''

    if prompt == 'password':
        monkeypatch.setattr('preview_cleaner.qt_prepare.QInputDialog.getText', respond)
        assert not prepare.load_path(protected_score)
    else:
        monkeypatch.setattr('preview_cleaner.qt_prepare.QFileDialog.getOpenFileNames', respond)
        prepare.choose_file()
    assert not shell.dialogs and not errors
    if change == 'replace':
        assert prepare.path == score and prepare.job is previous[0]
        settle(shell, app)
        assert prepare.result is not None
    else:
        assert prepare.job is None and prepare.original is None and not prepare.password


def test_prepare_save_report_and_handoff_use_same_verified_copy(window, score, tmp_path, monkeypatch):
    import hashlib
    import json
    shell, app, errors = window
    prepare = shell.prepare
    original = score.read_bytes()
    assert prepare.load_path(score)
    settle(shell, app)
    verified = prepare.result
    paths = iter(['Bản in', 'Kiểm tra'])

    def choose(*args):
        prepare.go(1)
        return str(tmp_path / next(paths)), ''

    monkeypatch.setattr('preview_cleaner.qt_prepare.QFileDialog.getSaveFileName', choose)
    prepare.handoff()
    settle(shell, app)
    prepare.save_report()
    copy = tmp_path / 'Bản in.pdf'
    report = json.loads((tmp_path / 'Kiểm tra.json').read_bytes())
    assert prepare.result is verified and prepare.page == 2
    assert copy == prepare.saved_copy and copy.read_bytes() == verified.pdf_bytes
    assert score.read_bytes() == original and report == verified.report
    assert report['input_sha256'] == hashlib.sha256(original).hexdigest()
    assert report['output_sha256'] == hashlib.sha256(copy.read_bytes()).hexdigest()
    assert shell.music['practice'].track()['source_name'] == copy.name and not errors


@pytest.mark.parametrize('kind', ['practice', 'service'])
def test_prepare_handoff_preserves_new_destination_project(window, score, tmp_path, monkeypatch, kind):
    shell, app, errors = window
    prepare = shell.prepare
    assert prepare.load_path(score)
    settle(shell, app)
    target = shell.music[kind]
    copy = tmp_path / 'printable.pdf'

    def choose(*args):
        target.new()
        return str(copy), ''

    monkeypatch.setattr('preview_cleaner.qt_prepare.QFileDialog.getSaveFileName', choose)
    prepare.handoff(kind)
    settle(shell, app)
    assert copy.read_bytes() == prepare.result.pdf_bytes and prepare.saved_copy == copy
    assert not target.model['tracks'] and not target.dirty and shell.tabs.currentIndex() == 0
    assert 'changed' in prepare.status.text().lower() and not errors
    prepare.handoff(kind)
    settle(shell, app)
    assert target.track()['source_name'] == copy.name and not errors


def test_prepare_cancelled_handoff_ignores_separate_save(window, score, tmp_path, monkeypatch):
    shell, app, errors = window
    prepare = shell.prepare
    assert prepare.load_path(score)
    settle(shell, app)
    copy = tmp_path / 'separate.pdf'

    def cancel(*args):
        prepare.save_to(copy)
        return '', ''

    monkeypatch.setattr('preview_cleaner.qt_prepare.QFileDialog.getSaveFileName', cancel)
    prepare.handoff('service')
    settle(shell, app)
    assert copy.exists() and prepare.saved_copy == copy
    assert shell.tabs.currentIndex() == 0 and not shell.music['service'].model['tracks'] and not errors


def test_prepare_waits_for_verification_before_handoff(window, score, monkeypatch):
    shell, app, errors = window
    prepare = shell.prepare
    assert prepare.load_path(score)
    job = prepare.job
    monkeypatch.setattr(prepare, 'save', lambda: pytest.fail('Unexpected save during preview'))
    prepare.handoff()
    assert shell.tabs.currentIndex() == 0 and prepare.job is job
    settle(shell, app)
    assert prepare.result is not None and not shell.music['practice'].model['tracks'] and not errors


def test_report_does_not_recreate_removed_source(window, score, monkeypatch):
    shell, app, errors = window
    assert shell.prepare.load_path(score)
    settle(shell, app)
    score.unlink()
    monkeypatch.setattr('preview_cleaner.qt_prepare.choose_save', lambda *args: str(score))
    shell.prepare.save_report()
    assert not score.exists()
    assert len(errors) == 1 and 'original' in errors[0]


def test_cancel_then_restart_batch_does_not_launch_an_extra_worker(window, score, tmp_path, monkeypatch):
    shell, app, errors = window
    batch = shell.open_batch([str(tmp_path / 'missing.pdf')])
    batch.start(tmp_path)
    assert batch.rows[0]['status'] == 'Failed'
    batch.cancel()
    batch.clear()
    batch.add_paths([str(score)])
    jobs = []

    class Worker:
        def __init__(self, *args):
            jobs.append(self)

        def poll(self):
            return []

        def close(self):
            pass

    monkeypatch.setattr('preview_cleaner.qt_tools.CleaningJob', Worker)
    batch.start(tmp_path)
    try:
        app.processEvents()
        assert jobs == [batch.job]
    finally:
        batch.cancel()
    assert batch.rows[0]['status'] == 'Cancelled' and not errors


def test_clear_batch_hides_previous_file_details(window, score):
    shell, app, errors = window
    batch = shell.open_batch([str(score)])
    batch.list.setCurrentRow(0)
    assert str(score) in batch.details.toPlainText()
    batch.clear()
    assert batch.details.isHidden() and not batch.details.toPlainText()


@pytest.mark.parametrize('discard_first', [False, True])
def test_close_rechecks_changes_made_during_another_tabs_save(window, score, tmp_path, monkeypatch, discard_first):
    shell, app, errors = window
    first, second = shell.music.values()
    saving, other = (second, first) if discard_first else (first, second)
    saving.add_paths([str(score)])
    settle(shell, app)
    if discard_first:
        other.title.setText('First draft')
    path = tmp_path / 'saved.pcset'
    monkeypatch.setattr('preview_cleaner.qt_music.choose_save', lambda *a: str(path))
    prompts = []

    def answer(parent, *args):
        prompts.append(parent)
        if parent is saving:
            return QMessageBox.StandardButton.Save
        if discard_first and len(prompts) == 1:
            return QMessageBox.StandardButton.Discard
        return QMessageBox.StandardButton.Cancel

    monkeypatch.setattr(QMessageBox, 'question', answer)
    shell.close()
    if discard_first:
        app.processEvents()
    assert saving.runner.job
    other.title.setText('New edit')
    settle(shell, app)
    assert path.exists() and not saving.dirty and not errors
    assert shell.isVisible() and other.editing and other.title.text() == 'New edit'
    assert prompts == ([other, saving, other] if discard_first else [saving, other])


def test_unsaved_close_cancel_discard_and_tab_state(window,score,monkeypatch):
    shell,app,errors=window;notes=shell.music_for('practice');notes.add_paths([str(score)]);settle(shell,app)
    before=deepcopy(notes.model);shell.tabs.setCurrentIndex(0);shell.tabs.setCurrentIndex(1);settle(shell,app)
    assert notes.model==before
    monkeypatch.setattr(QMessageBox,'question',lambda *a,**k:QMessageBox.StandardButton.Cancel)
    shell.close();assert shell.isVisible()
    monkeypatch.setattr(QMessageBox,'question',lambda *a,**k:QMessageBox.StandardButton.Discard)
    shell.close();app.processEvents();assert not shell.isVisible()


def test_images_auto_crop_and_draw_crop(window,tmp_path):
    from preview_cleaner.qt_music_dialogs import CropDialog
    from PySide6.QtTest import QTest
    shell,app,errors=window
    image=tmp_path/'page.png'
    with pymupdf.open() as doc:
        page=doc.new_page(width=300,height=400)
        page.insert_text((80,180),'Music',fontsize=20)
        page.get_pixmap().save(image)
    notes=shell.music_for('practice');notes.add_paths([str(image)]);settle(shell,app)
    assert notes.track()['count']==1
    organizer=PageOrganizer(notes);organizer.show();settle(shell,app)
    organizer.grid.item(0).setSelected(True);organizer.auto_crop();settle(shell,app)
    assert organizer.track['page_edits']['0']['crop']!=[0,0,1,1]
    result=[];notes.launch('library_crop_page',result.append,model=notes.model,track=0,page=0);settle(shell,app)
    from preview_cleaner.qt_common import image_from_result
    crop=CropDialog(organizer,image_from_result(result[0]));crop.show();app.processEvents()
    view=crop.view;view.fit();app.processEvents()
    a=view.mapFromScene(view.rect.width()*.1,view.rect.height()*.1)
    b=view.mapFromScene(view.rect.width()*.9,view.rect.height()*.9)
    QTest.mousePress(view.viewport(),Qt.MouseButton.LeftButton,Qt.KeyboardModifier.NoModifier,a)
    QTest.mouseMove(view.viewport(),b)
    QTest.mouseRelease(view.viewport(),Qt.MouseButton.LeftButton,Qt.KeyboardModifier.NoModifier,b)
    crop.apply();assert crop.result()==QDialog.DialogCode.Accepted
    assert crop.crop[0]==pytest.approx(.1,abs=.01)
    organizer.reject();assert not errors


def test_processing_gate_and_saved_project_conflict(window,score,tmp_path):
    shell,app,errors=window
    shell.prepare.load_path(score);shell.prepare.process()
    notes=shell.music_for('practice');notes.add_paths([str(score)])
    assert not notes.runner.job and not notes.model['tracks']
    assert not list(Path(notes.session).iterdir())
    settle(shell,app);notes.add_paths([str(score)]);settle(shell,app)
    path=tmp_path/'project.pcset';notes.save_project(path);settle(shell,app)
    path.write_bytes(b'changed by another process')
    notes.title.setText('A new title');notes.save_project();settle(shell,app)
    assert errors and path.read_bytes()==b'changed by another process'
    assert notes.dirty


@pytest.mark.parametrize('origin', ['prepared', 'original', 'split'])
def test_handoff_rejects_replaced_pdf(window, score, tmp_path, origin):
    shell, app, errors = window
    if origin == 'split':
        tool = shell.open_tool('split')
        tool.add_paths([str(score)])
        settle(shell, app)
        transfer = tool.organize
    else:
        shell.prepare.load_path(score)
        settle(shell, app)
        if origin == 'prepared':
            score = tmp_path / 'printed.pdf'
            shell.prepare.save_to(score)
        else:
            shell.prepare.invalidate()
        transfer = shell.prepare.handoff

    with pymupdf.open() as replacement:
        replacement.new_page()
        replacement.save(score)
    transfer()
    settle(shell, app)
    assert not shell.music['practice'].model['tracks']
    assert errors and 'changed' in errors[-1].lower()
    if origin == 'split':
        assert tool in shell.dialogs and tool.isVisible()


@pytest.mark.parametrize('invalid_draft', [True, False])
def test_replacing_practice_file_starts_independent_project(window, score, tmp_path, monkeypatch, invalid_draft):
    shell, app, errors = window
    notes = shell.music_for('practice')
    notes.add_paths([str(score)])
    settle(shell, app)
    notes.model['export_options'] = {'cover': True}
    notes.place_note()
    if invalid_draft:
        notes.pages.setText('999')
    monkeypatch.setattr(QMessageBox, 'question', lambda *a: QMessageBox.StandardButton.Discard)
    new = tmp_path / 'Other.pdf'
    new.write_bytes(score.read_bytes())
    notes.add_paths([str(new)])
    settle(shell, app)
    assert not errors and notes.track()['source_name'] == new.name
    assert not notes.placing and not notes.model.get('export_options')
    assert notes.dirty and not notes.history
    notes.undo()
    settle(shell, app)
    assert notes.track()['source_name'] == new.name


def test_replace_and_new_release_only_obsolete_snapshots(window, score, tmp_path, monkeypatch):
    shell, app, errors = window
    notes = shell.music_for('practice')
    session = Path(notes.session)
    unrelated = [session / name for name in ('other.tmp', 'unrelated.pdf', 'a' * 64 + '.pdf')]
    for path in unrelated:
        path.write_bytes(b'unrelated')
    notes.add_paths([str(score)])
    settle(shell, app)
    old = session / (notes.track()['asset'] + '.pdf')
    assert old.is_file()
    new = tmp_path / 'New.pdf'
    with pymupdf.open() as doc:
        doc.new_page()
        doc.save(new)
    monkeypatch.setattr(QMessageBox, 'question', lambda *a: QMessageBox.StandardButton.Discard)
    notes.add_paths([str(new)])
    settle(shell, app)
    current = session / (notes.track()['asset'] + '.pdf')
    assert current.read_bytes() == new.read_bytes() and not old.exists()
    notes.new()
    assert not current.exists() and not errors
    assert all(p.read_bytes() == b'unrelated' for p in unrelated)
    assert score.is_file() and new.is_file()


def test_reimport_reuses_snapshot_and_repairs_incomplete_file(window, score):
    shell, app, errors = window
    service = shell.music_for('service')
    service.add_paths([str(score)])
    settle(shell, app)
    asset = Path(service.session) / (service.track()['asset'] + '.pdf')
    before = asset.stat()
    service.add_paths([str(score)])
    settle(shell, app)
    assert asset.stat().st_ino == before.st_ino and asset.stat().st_mtime_ns == before.st_mtime_ns
    asset.write_bytes(b'incomplete')
    service.add_paths([str(score)])
    settle(shell, app)
    assert asset.read_bytes() == score.read_bytes() and not errors
    assert len(service.model['tracks']) == 3 and list(Path(service.session).iterdir()) == [asset]


@pytest.mark.parametrize('picker', ['files', 'project'])
def test_music_ignores_picker_after_shutdown(window, score, tmp_path, monkeypatch, picker):
    shell, app, errors = window
    notes = shell.music_for('practice')

    def close(*args):
        assert shell.close()
        return ([str(score)] if picker == 'files' else str(tmp_path / 'old.pcset')), ''

    monkeypatch.setattr('preview_cleaner.qt_music.QFileDialog.getOpenFileNames', close)
    monkeypatch.setattr('preview_cleaner.qt_music.QFileDialog.getOpenFileName', close)
    if picker == 'files':
        notes.choose_pdfs()
    else:
        notes.open_project()
    assert not Path(notes.session).exists() and not notes.runner.job and not errors


@pytest.mark.parametrize('kind', ['practice', 'service'])
def test_music_file_selection_stays_with_original_project(window, score, monkeypatch, kind):
    shell, app, errors = window
    target = shell.music_for(kind)

    def choose(*args):
        target.new()
        return [str(score)], ''

    monkeypatch.setattr('preview_cleaner.qt_music.QFileDialog.getOpenFileNames', choose)
    target.choose_pdfs()
    settle(shell, app)
    assert not target.model['tracks'] and not list(Path(target.session).iterdir())
    assert 'changed' in target.status.text().lower() and not errors


@pytest.mark.parametrize('stage', ['picker', 'worker'])
@pytest.mark.parametrize('kind', ['practice', 'service'])
def test_open_project_preserves_newer_destination_edits(window, score, tmp_path, monkeypatch, kind, stage):
    shell, app, errors = window
    target = shell.music_for(kind)
    target.add_paths([str(score)])
    settle(shell, app)
    archive = tmp_path / 'score.pcset'
    assert target.save_project(archive)
    settle(shell, app)
    target.new()
    notes = shell.music_for('practice')
    prompts = []

    def choose(*args):
        if stage == 'picker':
            target.title.setText('Newer draft')
        return str(archive), ''

    def confirm(*args):
        prompts.append(args[0])
        return QMessageBox.StandardButton.Discard

    monkeypatch.setattr('preview_cleaner.qt_music.QFileDialog.getOpenFileName', choose)
    monkeypatch.setattr(QMessageBox, 'question', confirm)
    notes.open_project()
    if stage == 'worker':
        assert notes.runner.job
        target.title.setText('Newer draft')
    settle(shell, app)
    assert not prompts and target.editing and target.title.text() == 'Newer draft'
    assert not target.model['tracks'] and target.project_path is None
    assert all(not list(Path(w.session).iterdir()) for w in shell.music.values())
    assert shell.tabs.currentWidget() is notes and not errors
    assert 'changed' in notes.status.text().lower()


@pytest.mark.parametrize('edit_during_open', [False, True])
def test_open_collection_from_notes_uses_validated_copy_once(window, score, tmp_path, monkeypatch, edit_during_open):
    shell, app, errors = window
    service = shell.music_for('service')
    service.add_paths([str(score)])
    settle(shell, app)
    project = tmp_path / 'music.pcset'
    service.save_project(project)
    settle(shell, app)
    service.new()
    notes = shell.music_for('practice')
    if not edit_during_open:
        notes.title.setText('Draft in another tab')
    prompts = []

    def cancel(parent, *args):
        prompts.append(parent)
        return QMessageBox.StandardButton.Cancel

    monkeypatch.setattr(QMessageBox, 'question', cancel)
    opened = []
    from preview_cleaner import qt_common
    original = qt_common.AssemblyJob

    def record(options):
        if options['operation'] == 'library_open':
            opened.append(options['path'])
        return original(options)

    monkeypatch.setattr(qt_common, 'AssemblyJob', record)
    notes.open_project(project)
    if edit_during_open:
        notes.title.setText('Draft in another tab')
    settle(shell, app)
    assert opened == [str(project)] and not errors
    assert service.track()['source_name'] == score.name
    assert not prompts and notes.editing and notes.title.text() == 'Draft in another tab'
    assert not list(Path(notes.session).iterdir())
    assert len(list(Path(service.session).iterdir())) == 1


@pytest.mark.parametrize('choice', ['Cancel', 'Save', 'Discard'])
def test_reopen_project_respects_unsaved_title_and_releases_staging(window, score, tmp_path, monkeypatch, choice):
    shell, app, errors = window
    notes = shell.music_for('practice')
    notes.add_paths([str(score)])
    settle(shell, app)
    project = tmp_path / 'notes.pcset'
    notes.save_project(project)
    settle(shell, app)
    baseline = project.read_bytes()
    original = notes.model['title']
    notes.title.setText('Recent edit')
    prompts = []

    def answer(parent, *args):
        prompts.append(parent)
        return getattr(QMessageBox.StandardButton, choice)

    monkeypatch.setattr(QMessageBox, 'question', answer)
    notes.open_project(project)
    settle(shell, app)
    assert prompts == [notes] and not errors
    assert (project.read_bytes() != baseline) == (choice == 'Save')
    assert notes.editing == (choice == 'Cancel')
    assert notes.title.text() == (original if choice == 'Discard' else 'Recent edit')
    assert notes.model['title'] == ('Recent edit' if choice == 'Save' else original)
    assert len(list(Path(notes.session).iterdir())) == 1


def test_cleanup_leaves_externally_replaced_snapshot_alone(window, score, monkeypatch):
    shell, app, errors = window
    notes = shell.music_for('practice')
    notes.add_paths([str(score)])
    settle(shell, app)
    asset = Path(notes.session) / (notes.track()['asset'] + '.pdf')
    other = asset.with_suffix('.other')
    other.write_bytes(b'not the original snapshot')
    other.replace(asset)
    monkeypatch.setattr(QMessageBox, 'question', lambda *a: QMessageBox.StandardButton.Discard)
    notes.new()
    assert asset.read_bytes() == b'not the original snapshot' and not errors


def test_snapshot_lifetime_follows_undo_and_duplicate_tracks(window, score, tmp_path):
    shell, app, errors = window
    service = shell.music_for('service')
    service.add_paths([str(score), str(score)])
    settle(shell, app)
    asset = Path(service.session) / (service.track()['asset'] + '.pdf')
    assert len(service.model['tracks']) == 2
    service.remove_track()
    settle(shell, app)
    service.remove_track()
    assert asset.is_file()
    service.undo()
    settle(shell, app)
    assert asset.is_file() and len(service.model['tracks']) == 1
    output = tmp_path / 'restored.pdf'
    service.export(output)
    settle(shell, app)
    assert output.is_file() and not errors
    service.undo()
    settle(shell, app)
    assert len(service.model['tracks']) == 2 and asset.is_file()
    service.undo()
    assert not service.model['tracks'] and not asset.exists()


def test_snapshot_removed_when_last_undo_entry_expires(window, score):
    shell, app, errors = window
    service = shell.music_for('service')
    service.add_paths([str(score)])
    settle(shell, app)
    asset = Path(service.session) / (service.track()['asset'] + '.pdf')
    service.remove_track()
    for i in range(30):
        assert asset.is_file()
        service.title.setText(f'Service {i}')
        assert service.commit()
    assert not asset.exists() and not errors


@pytest.mark.parametrize('cancel', [False, True])
def test_interrupted_import_releases_unaccepted_snapshots(window, score, tmp_path, cancel):
    shell, app, errors = window
    service = shell.music_for('service')
    service.add_paths([str(score)])
    settle(shell, app)
    original = deepcopy(service.model)
    session = Path(service.session)
    existing = set(session.iterdir())
    extra = tmp_path / 'Extra.pdf'
    with pymupdf.open() as doc:
        doc.new_page()
        doc.save(extra)
    if cancel:
        service.add_paths([str(extra)])
        # The worker has written its output but the UI hasn't consumed it yet.
        service.runner.job.process.wait(timeout=10)
        assert set(session.iterdir()) != existing
        service.cancel()
    else:
        # Exceed the total page limit only after importing the new file.
        with pymupdf.open() as doc:
            for _ in range(298):
                doc.new_page()
            doc.save(extra)
        service.add_paths([str(extra)])
        settle(shell, app)
        assert errors and '300 selected pages' in errors[-1]
    assert service.model == original and set(session.iterdir()) == existing
    assert score.is_file() and extra.is_file()


def test_failed_replacement_preserves_editable_draft(window, score, tmp_path, monkeypatch):
    shell, app, errors = window
    notes = shell.music_for('practice')
    notes.add_paths([str(score)])
    settle(shell, app)
    notes.song_title.setText('Bản nháp')
    original = deepcopy(notes.model)
    monkeypatch.setattr(QMessageBox, 'question', lambda *a: QMessageBox.StandardButton.Discard)
    notes.add_paths([str(tmp_path / 'missing.pdf')])
    settle(shell, app)
    assert errors and notes.model == original
    assert notes.editing and notes.song_title.text() == 'Bản nháp'


def test_new_and_open_reset_note_placement(window, score, tmp_path, monkeypatch):
    shell, app, errors = window
    notes = shell.music_for('practice')
    notes.add_paths([str(score)])
    settle(shell, app)
    saved = tmp_path / 'notes.pcset'
    assert notes.save_project(saved)
    settle(shell, app)
    assert not notes.note_text.isEnabled()
    notes.place_note()
    notes.open_project(saved)
    settle(shell, app)
    assert not notes.placing
    notes.place_note()
    notes.page_click(.2, .2)
    settle(shell, app)
    assert notes.note_text.isEnabled()
    notes.place_note()
    monkeypatch.setattr(QMessageBox, 'question', lambda *a: QMessageBox.StandardButton.Discard)
    notes.new()
    assert not notes.placing and not notes.history and not notes.note_text.isEnabled()
    assert not errors


def test_note_limit_does_not_leave_an_unsavable_project(window, score, tmp_path):
    shell, app, errors = window
    notes = shell.music_for('practice')
    notes.add_paths([str(score)])
    settle(shell, app)
    notes.track()['notes'] = [
        dict(id=str(i), page=1, text='Note', rect=[.1, .1, .5, .15], scope='song', size=14, print=False)
        for i in range(300)
    ]
    previous = deepcopy(notes.model)
    notes.place_note()
    notes.page_click(.2, .2)
    assert notes.model == previous and not notes.history
    assert errors and '300 notes' in errors[-1]
    path = tmp_path / 'still-valid.pcset'
    assert notes.save_project(path)
    settle(shell, app)
    assert path.exists()


def test_note_beyond_crop_can_be_selected_moved_and_made_private(window, score, tmp_path):
    shell, app, errors = window
    notes = shell.music_for('practice')
    notes.add_paths([str(score)])
    settle(shell, app)
    notes.place_note()
    notes.page_click(.1, .05)
    settle(shell, app)
    notes.note_text.setPlainText('Chỉ tập riêng')
    assert notes.commit()
    notes.track()['page_edits'] = {'0': dict(crop=[0, .3, 1, 1], rotation=90)}
    printed = tmp_path / 'cropped.pdf'
    notes.export(printed)
    settle(shell, app)
    session = shell.music_for('service')
    session.add_paths([str(printed)])
    settle(shell, app)
    assert session.notes.count() == 1
    session.notes.setCurrentRow(0)
    settle(shell, app)
    assert session.note_text.toPlainText() == 'Chỉ tập riêng'
    session.move_note(-.6, 0)
    settle(shell, app)
    assert session.view.rect.contains(session.view.outline.rect())
    session.print_note.setChecked(False)
    out = tmp_path / 'private.pdf'
    session.export(out)
    settle(shell, app)
    with pymupdf.open(out) as check:
        assert not list(check[0].annots())
    assert not session.note()['print'] and not errors


def test_move_note_larger_than_crop_stays_inside_original_page(window, score):
    shell, app, errors = window
    notes = shell.music_for('practice')
    notes.add_paths([str(score)])
    settle(shell, app)
    notes.place_note()
    notes.page_click(.35, .1)
    settle(shell, app)
    notes.track()['page_edits'] = {'0': {'crop': [.7, .1, .9, .9]}}
    notes.load_fields()
    notes.move_note(.1, .1)
    settle(shell, app)
    x, y, w, h = notes.note()['rect']
    assert x + w <= 1 and y + h <= 1 and not errors
    assert [x, y] == pytest.approx([.37, .18])
    assert [w, h] == pytest.approx([.5, .15])


def test_renaming_song_does_not_resize_note_outside_crop(window, score):
    shell, app, errors = window
    notes = shell.music_for('practice')
    notes.add_paths([str(score)])
    settle(shell, app)
    notes.place_note()
    notes.page_click(.1, .1)
    settle(shell, app)
    notes.track()['page_edits'] = {'0': {'crop': [.2, .1, .5, .9]}}
    notes.load_fields()
    before = deepcopy(notes.note())
    notes.song_title.setText('Revised')
    assert notes.commit()
    assert not errors and notes.note() == before


@pytest.mark.parametrize('action', ['layout', 'move_note'])
def test_oversized_project_edit_preserves_model_and_undo(window, score, monkeypatch, action):
    from preview_cleaner.music_library import validate_model
    shell, app, errors = window
    notes = shell.music_for('practice')
    notes.add_paths([str(score)])
    settle(shell, app)
    notes.place_note()
    notes.page_click(.1, .1)
    settle(shell, app)
    before, history = deepcopy(notes.model), deepcopy(notes.history)
    monkeypatch.setattr('preview_cleaner.music_library.MAX_MANIFEST', len(validate_model(before)))
    if action == 'layout':
        layout = ExportLayout(notes)
        layout.fields['cover'].setChecked(True)
        assert not layout.apply()
        layout.reject()
    else:
        notes.move_note(.123456, .123456)
    assert notes.model == before and notes.history == history
    assert errors and 'size limit' in errors[-1]


def test_layout_numbering_range_can_be_corrected_before_apply(window, score):
    shell, app, errors = window
    notes = shell.music_for('practice')
    notes.add_paths([str(score)])
    settle(shell, app)
    before = deepcopy(notes.model)
    layout = ExportLayout(notes)
    layout.show()
    layout.fields['numbers'].setChecked(True)
    layout.fields['number_from'].setValue(4)
    assert 'between 1 and 3' in layout.summary.text()
    layout.preview()
    assert not layout.runner.job and not layout.preview_storage
    assert not layout.apply() and notes.model == before
    assert len(errors) == 2 and all('between 1 and 3' in e for e in errors)
    layout.fields['cover'].setChecked(True)
    assert '4 output pages' in layout.summary.text()
    assert layout.apply()
    assert notes.model['export_options']['number_from'] == 4


def test_cancel_layout_after_preview_keeps_project(window, score):
    shell, app, errors = window
    notes = shell.music_for('practice')
    notes.add_paths([str(score)])
    settle(shell, app)
    before = deepcopy(notes.model)
    history = deepcopy(notes.history)
    snapshots = set(Path(notes.session).rglob('*.pdf'))
    layout = ExportLayout(notes)
    layout.fields['cover'].setChecked(True)
    layout.show()
    layout.preview()
    settle(shell, app)
    generated = set(Path(notes.session).rglob('*.pdf')) - snapshots
    layout.preview_dialog.reject()
    assert len(generated) == 1
    assert set(Path(notes.session).rglob('*.pdf')) == snapshots
    layout.reject()
    assert not errors and notes.model == before
    assert notes.history == history


@pytest.mark.parametrize('phase', ['thumbnails', 'auto_crop', 'preview', 'page'])
def test_shutdown_stops_music_dialog_workers_before_removing_project(window, score, monkeypatch, phase):
    shell, app, errors = window
    notes = shell.music_for('practice' if phase in ('thumbnails', 'preview') else 'service')
    notes.add_paths([str(score)])
    settle(shell, app)
    notes.dirty = False
    original = score.read_bytes()
    monkeypatch.setattr(QMessageBox, 'question', lambda *args: QMessageBox.StandardButton.Yes)
    stopped = []
    cleanup = notes.storage.cleanup

    def close_during_edit(dialog):
        dialog.show()
        if phase == 'auto_crop':
            dialog.grid.item(0).setSelected(True)
            dialog.auto_crop()
        elif phase in ('preview', 'page'):
            dialog.preview()
            if phase == 'page':
                settle(shell, app)
                dialog.preview_dialog.go(1)
        runner, = [r for r in shell.runners if r.job]
        job = runner.job

        def remove_project():
            stopped.append(job.closed and job.process.poll() is not None)
            cleanup()

        monkeypatch.setattr(notes.storage, 'cleanup', remove_project)
        try:
            assert shell.close()
            assert stopped == [True] and not Path(notes.session).exists()
            assert not dialog.isVisible() and not shell.dialogs
            assert runner not in shell.runners and runner.job is None
            assert job.closed and job.process.poll() is not None and not job.folder.exists()
            if isinstance(dialog, ExportLayout):
                assert dialog.preview_storage is None and dialog.preview_dialog is None
        finally:
            if dialog.isVisible():
                dialog.reject()

    monkeypatch.setattr(QDialog, 'exec', close_during_edit)
    if phase in ('preview', 'page'):
        notes.export_layout()
    else:
        notes.organize()
    assert notes.runner.job is None and not errors and score.read_bytes() == original


def test_closing_organizer_during_draw_crop_does_not_restart_thumbnails(window, long_organizer, monkeypatch):
    from preview_cleaner.qt_music_dialogs import CropDialog
    dialog = long_organizer
    dialog.show()
    dialog.grid.item(0).setSelected(True)
    before = deepcopy(dialog.owner.model)
    visible = []

    def close_parent(crop):
        crop.show()
        dialog.reject()
        visible.append(crop.isVisible())
        return crop.result()

    monkeypatch.setattr(CropDialog, 'exec', close_parent)
    dialog.draw_crop()
    settle(*window[:2])
    assert visible == [False] and not dialog.runner.job
    assert dialog.owner.model == before and not window[2]


@pytest.mark.parametrize('reduced', [False, True])
def test_preview_page_change_clears_old_images_until_ready(window, score, reduced):
    shell, app, errors = window
    notes = shell.music_for('practice')
    notes.add_paths([str(score)])
    settle(shell, app)
    layout = ExportLayout(notes)
    layout.show()
    if reduced:
        layout.fields['image_quality'].setCurrentText('150 dpi · smaller file')
    try:
        layout.preview()
        settle(shell, app)
        preview = layout.preview_dialog
        assert all(view.scene().items() for view in preview.views)
        preview.go(1)
        first = preview.runner.job
        preview.go(1)
        assert first.closed and preview.number.text() == '3 / 3'
        assert not preview.approve_button.isEnabled()
        assert all(not view.scene().items() for view in preview.views)
        settle(shell, app)
        assert preview.approve_button.isEnabled() and not errors
        assert all(len(view.scene().items()) == 1 for view in preview.views)
    finally:
        layout.reject()


def test_aborted_shutdown_releases_cancelled_preview_but_keeps_draft(window, score, monkeypatch):
    shell, app, errors = window
    notes = shell.music_for('practice')
    notes.add_paths([str(score)])
    settle(shell, app)
    layout = ExportLayout(notes)
    layout.show()
    layout.fields['cover'].setChecked(True)
    layout.preview()
    folder = Path(layout.preview_storage.name)
    answers = iter([QMessageBox.StandardButton.Yes, QMessageBox.StandardButton.Cancel])
    monkeypatch.setattr(QMessageBox, 'question', lambda *args: next(answers))
    try:
        assert not shell.close()
        assert layout.isVisible() and layout.runner.job is None and not folder.exists()
        assert layout.preview_storage is None and layout.fields['cover'].isChecked()
        assert notes.dirty and Path(notes.session).exists()
        layout.preview()
        settle(shell, app)
        assert layout.preview_dialog.count == 4 and not errors
    finally:
        layout.reject()


@pytest.mark.parametrize('action', ['cancel', 'edit', 'close_parent'])
def test_interrupted_preview_removes_only_its_own_files(window, score, action):
    shell, app, errors = window
    notes = shell.music_for('practice')
    notes.add_paths([str(score)])
    settle(shell, app)
    snapshots = set(Path(notes.session).iterdir())
    runners = shell.runners[:]
    layout = ExportLayout(notes)
    layout.show()
    layout.preview()
    assert layout.runner.job
    if action == 'edit':
        layout.fields['cover'].setChecked(True)
        settle(shell, app)
        assert not layout.preview_dialog
    elif action == 'close_parent':
        settle(shell, app)
        layout.preview_dialog.go(1)
    layout.reject()
    assert set(Path(notes.session).iterdir()) == snapshots
    assert shell.runners == runners and not errors


@pytest.mark.parametrize('stage', ['rendering', 'reviewing', 'page_loading', 'layout_changed'])
def test_incomplete_or_outdated_preview_cannot_approve_quality(window, score, stage):
    shell, app, errors = window
    notes = shell.music_for('practice')
    notes.add_paths([str(score)])
    settle(shell, app)
    snapshots = set(Path(notes.session).iterdir())
    layout = ExportLayout(notes)
    layout.fields['image_quality'].setCurrentText('150 dpi · smaller file')
    layout.show()
    layout.preview()
    if stage == 'rendering':
        notes.title.setText('Newer title')
    settle(shell, app)
    if stage != 'rendering':
        preview = layout.preview_dialog
        assert preview.approve_button.isEnabled()
        if stage == 'page_loading':
            preview.go(1)
            assert not preview.approve_button.isEnabled()
            preview.accept()
        else:
            if stage == 'reviewing':
                notes.title.setText('Newer title')
            else:
                layout.fields['cover'].setChecked(True)
            preview.approve_button.click()
    assert layout.preview_dialog is None and layout.approved_draft is None
    assert set(Path(notes.session).iterdir()) == snapshots
    if stage in ('rendering', 'reviewing'):
        assert not layout.apply() and notes.editing and notes.title.text() == 'Newer title'
        layout.reject()
    else:
        assert layout.apply()
    assert notes.approved_model is None and not errors


def test_layout_change_discards_draft_approval(window, score):
    shell, app, errors = window
    notes = shell.music_for('practice')
    notes.add_paths([str(score)])
    settle(shell, app)
    layout = ExportLayout(notes)
    layout.fields['image_quality'].setCurrentText('150 dpi · smaller file')
    layout.show()
    layout.preview()
    settle(shell, app)
    layout.preview_dialog.approve_button.click()
    assert layout.approved_draft is not None
    layout.fields['cover'].setChecked(True)
    assert layout.apply()
    assert notes.approved_model is None and not errors


def test_prepared_handoff_uses_saved_copy_and_respects_cancel(window,score,tmp_path,monkeypatch):
    shell,app,errors=window
    prepare=shell.prepare
    prepare.load_path(score);prepare.process();settle(shell,app)
    monkeypatch.setattr(prepare,'save',lambda:None)
    prepare.handoff()
    assert not shell.music['practice'].model['tracks']
    target=tmp_path/'prepared.pdf';prepare.save_to(target)
    prepare.handoff();settle(shell,app)
    assert shell.music['practice'].track()['source_name']=='prepared.pdf'
    prepare.handoff('service');settle(shell,app)
    assert shell.music['service'].track()['source_name']=='prepared.pdf'
    assert not errors
