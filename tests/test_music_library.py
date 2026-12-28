import io
import json
import os
import zipfile

import pymupdf
import pytest

from preview_cleaner.core import CleanerError
from preview_cleaner.music_library import (NOTE_PREFIX, encode_project, export_pdf,
    import_pdf, load_project, new_set, page_text, save_project, selected_pages)
from preview_cleaner.assembly import digest
from preview_cleaner.assembly_jobs import AssemblyJob
from test_assembly import source, finish


def note(page=0, private=False, scope='song', text='Hát nhẹ — chuyển tông Rê trưởng (+2)'):
    import uuid
    return dict(id=uuid.uuid4().hex, page=page, rect=[.05, .05, .9, .3], size=12, scope=scope, print=not private, text=text)


def project(tmp_path, kind='practice'):
    session = tmp_path / 'session'
    session.mkdir(exist_ok=True)
    path = tmp_path / 'Practice.pdf'
    source(path)
    model = new_set(kind)
    model['tracks'] = [import_pdf(path, session)]
    return model, session, path


def test_large_unicode_project_roundtrips_through_workers(tmp_path):
    from preview_cleaner.music_library import MAX_MANIFEST
    model, session, _ = project(tmp_path, kind='service')
    base = model['tracks'][0]
    model['tracks'] = [
        dict(base, id=str(i), notes=[note(text='áà' * 450) for _ in range(300)])
        for i in range(3)
    ]
    assert len(json.dumps(model).encode()) > 4 * 1024 * 1024
    assert len(json.dumps(model, ensure_ascii=False).encode()) < MAX_MANIFEST
    path = tmp_path / 'Bài hát.pcset'
    save = AssemblyJob(dict(operation='library_save', session=str(session), model=model, destination=str(path)))
    assert finish(save)[-1][0] == 'done'
    with zipfile.ZipFile(path) as archive:
        assert archive.getinfo('manifest.json').file_size <= MAX_MANIFEST
        assert len(archive.namelist()) == 2
    loaded = finish(AssemblyJob(dict(operation='library_open', session=str(session), path=str(path))))[-1]
    assert loaded[0] == 'done' and loaded[1]['model'] == model


def test_manifest_limit_uses_exact_archived_bytes(tmp_path, monkeypatch):
    model, session, _ = project(tmp_path)
    model['title'] = 'Nhập lễ — Hát mừng'
    data = encode_project(model, session)
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        limit = archive.getinfo('manifest.json').file_size
    monkeypatch.setattr('preview_cleaner.music_library.MAX_MANIFEST', limit)
    path = tmp_path / 'exact.pcset'
    path.write_bytes(encode_project(model, session))
    assert load_project(path, session)[0] == model
    monkeypatch.setattr('preview_cleaner.music_library.MAX_MANIFEST', limit - 1)
    with pytest.raises(CleanerError, match='size limit'):
        encode_project(model, session)
    with pytest.raises(CleanerError, match='size limit'):
        load_project(path, session)


def test_archive_contains_only_verified_snapshot_bytes(tmp_path, monkeypatch):
    from preview_cleaner import music_library
    model, session, pdf = project(tmp_path)
    original = pdf.read_bytes()
    open_source = music_library.open_source

    def change_after_read(path, identity):
        verified = open_source(path, identity)
        path.write_bytes(b'changed after verification')
        return verified

    monkeypatch.setattr(music_library, 'open_source', change_after_read)
    data = encode_project(model, session)
    identity = model['tracks'][0]['asset']
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        assert archive.read(f'assets/{identity}.pdf') == original


def test_reimport_preserves_snapshot_and_repairs_partial_copy(tmp_path):
    model, session, source = project(tmp_path)
    identity = model['tracks'][0]['asset']
    asset = session / f'{identity}.pdf'
    os.utime(asset, (1000, 1000))
    assert import_pdf(source, session)['asset'] == identity
    assert asset.stat().st_mtime == 1000
    asset.write_bytes(b'incomplete')
    other = asset.with_suffix('.tmp')
    other.write_bytes(b'unrelated')
    assert import_pdf(source, session)['asset'] == identity
    assert asset.read_bytes() == source.read_bytes()
    assert other.read_bytes() == b'unrelated'


def test_project_portable_after_source_removed_and_private_note_retained(tmp_path):
    model, session, path = project(tmp_path)
    model['tracks'][0]['notes'] = [note(private=True)]
    archive = tmp_path / 'Music.pcset'
    archive.write_bytes(encode_project(model, session))
    path.unlink()
    other = tmp_path / 'other'
    other.mkdir()
    loaded, fingerprint = load_project(archive, other)
    assert loaded == model and fingerprint == digest(archive.read_bytes())
    pdf = export_pdf(loaded, other, lambda _: None)
    with pymupdf.open(stream=pdf, filetype='pdf') as doc:
        assert all(not a.info.get('subject', '').startswith(NOTE_PREFIX) for p in doc for a in (p.annots() or []))


@pytest.mark.parametrize('page', [0, 1, 2])
def test_pdf_notes_round_trip_unicode_rotation_and_removal(tmp_path, page):
    model, session, source_path = project(tmp_path)
    original = source_path.read_bytes()
    model['tracks'][0]['notes'] = [note(page=page)]
    pdf_path = tmp_path / 'Annotated.pdf'
    pdf_path.write_bytes(export_pdf(model, session, lambda _: None))
    imported = import_pdf(pdf_path, session)
    assert len(imported['notes']) == 1
    assert imported['notes'][0]['text'] == note()['text']
    assert imported['notes'][0]['rect'] == pytest.approx(model['tracks'][0]['notes'][0]['rect'], abs=.002)
    assert imported['notes'][0]['page'] == page
    # Delete only our note, preserving pre-existing comments and all music content.
    imported['notes'] = []
    model['tracks'] = [imported]
    pdf = export_pdf(model, session, lambda _: None)
    with pymupdf.open(stream=pdf, filetype='pdf') as clean, pymupdf.open(source_path) as before:
        for a, b in zip(before, clean):
            assert a.get_pixmap().digest == b.get_pixmap().digest
            assert a.get_text() == b.get_text()
            assert len(list(a.annots())) == len(list(b.annots()))
    assert source_path.read_bytes() == original


@pytest.mark.parametrize('flatten', [False, True])
def test_recovered_note_can_be_made_private_without_changing_other_annotations(tmp_path, flatten):
    model, session, _ = project(tmp_path)
    track = model['tracks'][0]
    track['pages'] = [1, 0]
    track['notes'] = [dict(note(page=1, text='Rehearsal only'), rect=[.06, .03, .6, .19])]
    track['page_edits'] = {'1': dict(crop=[.12, .17, .93, .89], rotation=90)}
    printed = tmp_path / 'notes.pdf'
    printed.write_bytes(export_pdf(model, session, lambda _: None))
    restored = import_pdf(printed, session)
    recovered, = restored['notes']
    assert recovered['page'] == 0 and recovered['text'] == 'Rehearsal only'
    recovered['print'] = False
    model['export_options'] = dict(flatten=flatten)
    copy = export_pdf(dict(model, tracks=[restored]), session, lambda _: None)
    track['notes'].clear()
    reference = export_pdf(model, session, lambda _: None)
    with pymupdf.open(stream=copy, filetype='pdf') as result, pymupdf.open(stream=reference, filetype='pdf') as before:
        for page, expected in zip(result, before):
            assert page.get_pixmap().digest == expected.get_pixmap().digest
            assert 'Rehearsal only' not in page.get_text()
            assert [a.info['content'] for a in page.annots()] == [a.info['content'] for a in expected.annots()]
        assert [link['kind'] for link in result[1].get_links()] == [link['kind'] for link in before[1].get_links()]


@pytest.mark.parametrize('metadata_private,flag_private', [(True, False), (False, True), (True, True)])
def test_import_respects_private_metadata_and_pdf_flags(tmp_path, metadata_private, flag_private):
    from preview_cleaner.music_library import add_note
    model, session, original = project(tmp_path)
    path = tmp_path / 'edited.pdf'
    with pymupdf.open(original) as doc:
        page = doc[0]
        annot = add_note(page, note(text='Private rehearsal cue', private=metadata_private))
        annot.set_flags(0 if flag_private else pymupdf.PDF_ANNOT_IS_PRINT)
        doc.save(path)
    track = import_pdf(path, session)
    assert track['notes'][0]['print'] is False
    data = export_pdf(dict(model, tracks=[track]), session, lambda _: None)
    with pymupdf.open(stream=data, filetype='pdf') as output:
        assert [a.info['content'] for a in output[0].annots()] == ['Annotation 0']


@pytest.mark.parametrize('flatten', [False, True])
@pytest.mark.parametrize('ambiguous', [False, True])
def test_private_annotation_in_legacy_snapshot_stays_out_of_export(tmp_path, flatten, ambiguous):
    from preview_cleaner.music_library import add_note, store_asset
    model, session, source_path = project(tmp_path)
    with pymupdf.open(source_path) as doc:
        page = doc[0]
        private = add_note(page, note(text='Do not publish', private=True))
        private.set_flags(pymupdf.PDF_ANNOT_IS_PRINT)
        if ambiguous:
            private.set_info(subject=NOTE_PREFIX + '{"print":false,"print":true}')
        data = doc.tobytes()
    asset = store_asset(session, data)
    model['tracks'][0]['asset'] = asset.stem
    model['export_options'] = dict(flatten=flatten)
    result = export_pdf(model, session, lambda _: None)
    with pymupdf.open(stream=result, filetype='pdf') as output:
        page = output[0]
        assert 'Do not publish' not in page.get_text()
        assert [a.info['content'] for a in page.annots()] == ([] if flatten else ['Annotation 0'])
    assert asset.read_bytes() == data


def test_collection_song_and_service_notes_are_independent(tmp_path):
    model, session, source_path = project(tmp_path)
    track = model['tracks'][0]
    track['notes'] = [note(text='Practice note')]
    practice_pdf = tmp_path / 'Practice annotated.pdf'
    practice_pdf.write_bytes(export_pdf(model, session, lambda _: None))
    before = practice_pdf.read_bytes()
    collection = new_set('service')
    copied = import_pdf(practice_pdf, session)
    copied['section'] = 'Nhập lễ'
    copied['pages'] = [1, 0]
    copied['notes'].append(note(page=1, scope='service', text='Only for this service'))
    collection['tracks'] = [copied]
    exported = export_pdf(collection, session, lambda _: None)
    with pymupdf.open(stream=exported, filetype='pdf') as doc:
        assert len(doc) == 2 and 'page 2' in doc[0].get_text()
        assert doc.get_toc()[0][1] == 'Nhập lễ'
        assert any(a.info['content'] == 'Only for this service' for a in doc[0].annots())
        assert any(a.info['content'] == 'Practice note' for a in doc[1].annots())
    assert practice_pdf.read_bytes() == before


@pytest.mark.parametrize('text', ['0', '4', '2-1', '1,1', '1-2,2', '1,,2', 'abc'])
def test_invalid_page_selection(text):
    with pytest.raises(ValueError):
        selected_pages(text, 3)


def test_page_selection_round_trip():
    pages = selected_pages('3; 1–2, 5', 5)
    assert selected_pages(page_text(pages), 5) == pages
    assert selected_pages('', 3) == [0, 1, 2]


def test_save_updates_only_owned_project_and_detects_external_change(tmp_path):
    model, session, source_path = project(tmp_path)
    root = tmp_path / 'job'; root.mkdir()
    destination = tmp_path / 'test.pcset'
    data = encode_project(model, session)
    saved = save_project(data, destination, None, root)
    model['title'] = 'Later edit'
    changed = encode_project(model, session)
    assert save_project(changed, saved, digest(data), root) == saved
    assert destination.read_bytes() == changed
    with pytest.raises(CleanerError, match='changed outside'):
        save_project(data, saved, digest(data), root)
    assert destination.read_bytes() == changed
    assert not list(tmp_path.glob('.*.tmp'))


@pytest.mark.parametrize('replacement', [None, b'edited elsewhere'])
def test_project_changes_just_before_publish(tmp_path, monkeypatch, replacement):
    root = tmp_path / 'job'
    root.mkdir()
    destination = tmp_path / 'song.pcset'
    destination.write_bytes(b'original')
    write_text = type(root).write_text

    def change_after_receipt(path, *args, **kwargs):
        written = write_text(path, *args, **kwargs)
        if path == root / 'publishing.json':
            if replacement is None:
                destination.unlink()
            else:
                destination.write_bytes(replacement)
        return written

    monkeypatch.setattr(type(root), 'write_text', change_after_receipt)
    with pytest.raises(CleanerError, match='changed outside.*Save As'):
        save_project(b'new', destination, digest(b'original'), root)
    if replacement is None:
        assert not destination.exists()
    else:
        assert destination.read_bytes() == replacement
    assert not list(tmp_path.glob('.*.tmp')) and not (root / 'staging.json').exists()


@pytest.mark.parametrize('overwrite', [True, False])
@pytest.mark.parametrize('change', ['replaced', 'edited', 'removed'])
def test_changed_staging_file_is_never_published(tmp_path, monkeypatch, overwrite, change):
    root = tmp_path / 'job'
    root.mkdir()
    destination = tmp_path / 'song.pcset'
    staging = tmp_path / '.job.pdf.tmp'
    payload = b'x' * (1024 * 1024) + b'new'
    if overwrite:
        destination.write_bytes(b'original')
    write_text = type(root).write_text

    def change_staging(path, *args, **kwargs):
        written = write_text(path, *args, **kwargs)
        if path == root / 'publishing.json':
            if change == 'removed':
                staging.unlink()
            elif change == 'edited':
                # Preserve size and timestamps. Only the final partial chunk changes.
                info = staging.stat()
                with staging.open('r+b') as stream:
                    stream.seek(-3, os.SEEK_END)
                    stream.write(b'bad')
                os.utime(staging, ns=(info.st_atime_ns, info.st_mtime_ns))
            else:
                other = tmp_path / 'other'
                other.write_bytes(payload)
                other.replace(staging)
        return written

    monkeypatch.setattr(type(root), 'write_text', change_staging)
    with pytest.raises(CleanerError, match='temporary'):
        save_project(payload, destination, digest(b'original') if overwrite else None, root)
    if overwrite:
        assert destination.read_bytes() == b'original'
    else:
        assert not destination.exists()
    if change == 'replaced':
        assert staging.read_bytes() == payload
    else:
        assert not staging.exists()
    assert not (root / 'staging.json').exists()
    assert not (root / 'saved.jsonl').exists()


@pytest.mark.parametrize('overwrite', [True, False])
def test_project_replaced_immediately_after_publish_is_not_reported_as_saved(
        tmp_path, monkeypatch, overwrite):
    root = tmp_path / 'job'
    root.mkdir()
    destination = tmp_path / 'song.pcset'
    if overwrite:
        destination.write_bytes(b'original')
    other = tmp_path / 'other'
    other.write_bytes(b'unrelated')
    publish = os.replace if overwrite else os.link
    replace = os.replace

    def change_destination(source, target):
        publish(source, target)
        replace(other, target)

    monkeypatch.setattr(os, 'replace' if overwrite else 'link', change_destination)
    with pytest.raises(CleanerError, match='output'):
        save_project(b'new', destination, digest(b'original') if overwrite else None, root)
    assert destination.read_bytes() == b'unrelated'
    assert not (root / 'saved.jsonl').exists()
    assert not list(tmp_path.glob('.*.tmp'))


def test_oversized_external_project_is_not_read_in_full(tmp_path, monkeypatch):
    destination = tmp_path / 'song.pcset'
    destination.write_bytes(b'oversized')
    monkeypatch.setattr('preview_cleaner.music_library.MAX_FILE_BYTES', 1)
    monkeypatch.setattr('preview_cleaner.music_library.MAX_MANIFEST', 1)
    monkeypatch.setattr(type(destination), 'read_bytes', lambda path: pytest.fail('unbounded read'))
    with pytest.raises(CleanerError, match='size limit'):
        load_project(destination, tmp_path)
    with pytest.raises(CleanerError, match='changed outside'):
        save_project(b'new', destination, digest(b'original'), tmp_path)


@pytest.mark.parametrize('case', ['not_zip', 'missing_manifest', 'invalid_json'])
def test_unreadable_projects_report_a_project_error(tmp_path, case):
    path = tmp_path / 'broken.pcset'
    if case == 'not_zip':
        path.write_bytes(b'corrupted')
    else:
        with zipfile.ZipFile(path, 'w') as archive:
            if case == 'invalid_json':
                archive.writestr('manifest.json', b'{')
    with pytest.raises(CleanerError, match='music-set'):
        load_project(path, tmp_path)


@pytest.mark.parametrize('case', [
    'duplicate_print', 'boolean_version', 'null_options', 'null_asset', 'boolean_rotation',
    'huge_crop', 'huge_size', 'invalid_unicode',
])
def test_bad_manifest_rejected_before_importing_assets(tmp_path, case):
    model, session, pdf = project(tmp_path)
    track = model['tracks'][0]
    track['notes'] = [note(private=True)]
    identity = track['asset']
    if case == 'boolean_version':
        model['version'] = True
    elif case == 'null_options':
        model['export_options'] = None
    elif case == 'null_asset':
        track['asset'] = None
    elif case == 'boolean_rotation':
        track['page_edits'] = {'0': {'rotation': False}}
    elif case == 'huge_crop':
        track['page_edits'] = {'0': {'crop': [0, 0, 10**400, 1]}}
    elif case == 'huge_size':
        track['notes'][0]['size'] = 10**400
    elif case == 'invalid_unicode':
        model['title'] = '\ud800'
    manifest = json.dumps(model)
    if case == 'duplicate_print':
        manifest = manifest.replace('"print": false', '"print": false, "print": true')
    path = tmp_path / 'invalid.pcset'
    with zipfile.ZipFile(path, 'w') as archive:
        archive.writestr('manifest.json', manifest)
        archive.writestr(f'assets/{identity}.pdf', pdf.read_bytes())
    target = tmp_path / 'incoming'
    target.mkdir()
    with pytest.raises(CleanerError):
        load_project(path, target)
    assert not list(target.iterdir())


def test_oversized_worker_request_reports_task_limit(tmp_path):
    with pytest.raises(ValueError, match='4 MB'):
        AssemblyJob(dict(operation='library_import', session=str(tmp_path), paths=['x' * (4 * 1024 * 1024)]))


def test_project_save_preserves_symbolic_link_and_target(tmp_path):
    root = tmp_path / 'job'
    root.mkdir()
    project = tmp_path / 'original.pcset'
    project.write_bytes(b'original')
    link = tmp_path / 'linked.pcset'
    try:
        link.symlink_to(project)
    except (OSError, NotImplementedError):
        pytest.skip('Symbolic links unavailable')
    with pytest.raises(CleanerError, match='Save As'):
        save_project(b'edited', link, digest(b'original'), root)
    assert link.is_symlink() and project.read_bytes() == b'original'
    assert not list(tmp_path.glob('.*.tmp'))


def test_save_keeps_existing_staging_file(tmp_path):
    root = tmp_path / 'job'
    root.mkdir()
    destination = tmp_path / 'song.pcset'
    destination.write_bytes(b'original')
    staging = tmp_path / '.job.pdf.tmp'
    staging.write_bytes(b'unrelated')
    with pytest.raises(FileExistsError):
        save_project(b'new', destination, digest(b'original'), root)
    assert destination.read_bytes() == b'original'
    assert staging.read_bytes() == b'unrelated'


def test_project_rejects_unexpected_paths_corruption_and_future_version(tmp_path):
    model, session, _ = project(tmp_path)
    good = encode_project(model, session)
    for case in ('path', 'version', 'asset'):
        stream = io.BytesIO()
        with zipfile.ZipFile(io.BytesIO(good)) as original, zipfile.ZipFile(stream, 'w') as altered:
            for name in original.namelist():
                data = original.read(name)
                if case == 'version' and name == 'manifest.json':
                    value = json.loads(data); value['version'] = 999; data = json.dumps(value).encode()
                if case == 'asset' and name.endswith('.pdf'):
                    data += b'changed'
                altered.writestr(name, data)
            if case == 'path':
                altered.writestr('../escaped.pdf', b'bad')
        path = tmp_path / f'{case}.pcset'; path.write_bytes(stream.getvalue())
        with pytest.raises(CleanerError):
            load_project(path, session)
    assert not (tmp_path / 'escaped.pdf').exists()


def test_omitted_note_does_not_block_export_or_other_page_previews(tmp_path):
    from preview_cleaner.music_library import run_library
    model, session, _ = project(tmp_path)
    track = model['tracks'][0]
    item = note(page=1, text='Very long note ' * 30)
    item['rect'] = [.1, .1, .1, .03]
    track['notes'] = [item]
    track['pages'] = [2, 0]
    data = export_pdf(model, session, lambda _: None)
    with pymupdf.open(stream=data, filetype='pdf') as output:
        assert len(output) == 2
    base = dict(model=model, session=str(session), track=0)
    for op in ('library_render', 'library_crop_page', 'library_auto_crop', 'library_thumbnails'):
        result = run_library(dict(base, operation=op, page=0, pages=[0]), tmp_path, lambda _: None)
        assert result.get('image') or result.get('images') or result.get('crops')
    archive = tmp_path / 'omitted.pcset'
    archive.write_bytes(encode_project(model, session))
    restored, _ = load_project(archive, session)
    assert restored['tracks'][0]['notes'] == [item]
    restored['tracks'][0]['pages'].append(1)
    with pytest.raises(CleanerError, match='does not fit'):
        export_pdf(restored, session, lambda _: None)


def test_note_overflow_is_rejected_instead_of_silently_truncated(tmp_path):
    model, session, _ = project(tmp_path)
    item = note(text='A very long note ' * 30)
    item['rect'] = [.1, .1, .1, .03]
    model['tracks'][0]['notes'] = [item]
    with pytest.raises(CleanerError, match='does not fit'):
        export_pdf(model, session, lambda _: None)


def test_reopening_project_editing_and_worker_export(tmp_path):
    model, session, _ = project(tmp_path)
    model['tracks'][0]['notes'] = [note()]
    target = tmp_path / 'editable.pcset'
    job = AssemblyJob(dict(operation='library_save', model=model, session=str(session), destination=str(target), expected=None))
    result = finish(job)
    assert result[-1][0] == 'done', result
    assert target.exists()
    job = AssemblyJob(dict(operation='library_open', path=str(target), session=str(session)))
    loaded = finish(job)[-1][1]['model']
    loaded['tracks'][0]['notes'][0]['text'] = 'Edited later'
    output = tmp_path / 'edited.pdf'
    job = AssemblyJob(dict(operation='library_export', model=loaded, session=str(session), destination=str(output)))
    events = finish(job)
    assert events[-1][0] == 'done', events
    assert import_pdf(output, session)['notes'][0]['text'] == 'Edited later'


@pytest.mark.parametrize('rotation', [0, 90, 180, 270])
def test_cropped_rotated_page_notes_remain_removable(tmp_path, rotation):
    session = tmp_path / 'session'; session.mkdir()
    path = tmp_path / 'cropped.pdf'
    with pymupdf.open() as doc:
        page = doc.new_page(width=600, height=800)
        page.insert_text((80, 120), 'Preserve score')
        page.set_cropbox(pymupdf.Rect(40, 60, 550, 750))
        page.set_rotation(rotation)
        doc.save(path)
    model = new_set('practice')
    model['tracks'] = [import_pdf(path, session)]
    model['tracks'][0]['notes'] = [note()]
    annotated = tmp_path / 'annotated.pdf'
    annotated.write_bytes(export_pdf(model, session, lambda _: None))
    track = import_pdf(annotated, session)
    assert track['notes'][0]['rect'] == pytest.approx(model['tracks'][0]['notes'][0]['rect'], abs=.002)
    track['notes'] = []
    model['tracks'] = [track]
    data = export_pdf(model, session, lambda _: None)
    with pymupdf.open(path) as original, pymupdf.open(stream=data, filetype='pdf') as restored:
        assert original[0].get_pixmap().digest == restored[0].get_pixmap().digest
