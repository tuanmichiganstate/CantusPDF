import json
import time
from pathlib import Path

import pymupdf
import pytest

from preview_cleaner.assembly import inspect, run_request, split_ranges, verify_pages
from preview_cleaner.assembly_jobs import AssemblyJob
from preview_cleaner.core import CleanerError


def source(path, prefix='Document', pages=3):
    with pymupdf.open() as doc:
        for i in range(pages):
            page = doc.new_page(width=300 + i * 20, height=440)
            page.insert_text((30, 50), f'{prefix} page {i + 1} Preview')
            page.draw_rect((30, 80, 130, 140), color=(0, .5, .2), fill=(.1, .2, .8))
            page.add_text_annot((150, 90), f'Annotation {i}')
            page.set_rotation(90 if i == 1 else 0)
        if pages > 1:
            doc[0].insert_link({'kind': pymupdf.LINK_GOTO, 'from': pymupdf.Rect(20, 160, 60, 180), 'page': 1})
        doc[0].insert_link({'kind': pymupdf.LINK_URI, 'from': pymupdf.Rect(20, 190, 60, 210), 'uri': 'https://example.org'})
        doc.set_metadata(dict(title=prefix, author='Synthetic tester'))
        doc.set_toc([[1, f'{prefix} start', 1], [2, 'Last page', pages]])
        doc.set_page_labels([dict(startpage=0, prefix=prefix + '-', style='D', firstpagenum=1)])
        doc.save(path)
    return inspect(path)


def nested_source(path):
    with pymupdf.open() as doc:
        for i in range(5):
            doc.new_page(width=300, height=500).insert_text((40, 100), f'Score {i + 1}')
        for i in range(5):
            doc[i].insert_link({'kind': pymupdf.LINK_GOTO, 'page': (i + 1) % 5,
                                'from': pymupdf.Rect(20, 20, 50, 50)})
        doc[0].insert_link({'kind': pymupdf.LINK_URI, 'from': pymupdf.Rect(60, 60, 90, 90),
                            'uri': 'https://example.org'})
        doc[0].set_rotation(90)
        doc.set_toc([[1, 'A', 1], [1, 'B', 2], [2, 'B1', 3], [2, 'B2', 4], [3, 'B2.1', 5]])
        doc.save(path)
    return inspect(path)


def execute(tmp_path, operation, rows, **kwargs):
    root = tmp_path / 'private'
    root.mkdir(exist_ok=True)
    folder = tmp_path / 'outputs'
    folder.mkdir(exist_ok=True)
    destination = folder / 'Joined.pdf' if operation == 'join' else folder
    return run_request(dict(operation=operation, sources=rows, destination=str(destination), **kwargs), root, lambda _: None)


def test_join_and_split_preserve_transparency_groups_and_shared_color_space(tmp_path):
    path = tmp_path / 'Transparency.pdf'
    with pymupdf.open() as doc:
        space = doc.get_new_xref()
        doc.update_object(space, '[/CalGray << /WhitePoint [0.9505 1 1.089] >>]')
        group = f'<< /S /Transparency /CS {space} 0 R /I true >>'
        ref = doc.get_new_xref()
        doc.update_object(ref, group)
        for value in (group, f'{ref} 0 R'):
            page = doc.new_page()
            page.draw_rect((40, 40, 90, 90), fill=(1, 0, 0))
            doc.xref_set_key(page.xref, 'Group', value)
        doc.save(path)

    def color_space(doc, index):
        page = doc[index]
        assert doc.xref_get_key(page.xref, 'Group/S') == ('name', '/Transparency')
        assert doc.xref_get_key(page.xref, 'Group/I') == ('bool', 'true')
        kind, value = doc.xref_get_key(page.xref, 'Group/CS')
        assert kind == 'xref'
        assert '/CalGray' in doc.xref_object(int(value.split()[0]))
        return value

    row = inspect(path)
    other = source(tmp_path / 'Other.pdf', pages=1)
    joined = execute(tmp_path, 'join', [other, row])
    with pymupdf.open(joined['outputs'][0]) as doc:
        assert doc.xref_get_key(doc[0].xref, 'Group')[0] == 'null'
        assert color_space(doc, 1) == color_space(doc, 2)
    parts = execute(tmp_path, 'split', [row], mode='Every page')
    assert len(parts['outputs']) == 2
    for part in parts['outputs']:
        with pymupdf.open(part) as doc:
            color_space(doc, 0)


def test_join_keeps_order_content_annotations_labels_bookmarks_and_originals(tmp_path):
    a = source(tmp_path / 'Thử nghiệm.pdf', 'First')
    b = source(tmp_path / 'Second.pdf', 'Second', 2)
    before = {r['path']: Path(r['path']).read_bytes() for r in (a, b)}
    result = execute(tmp_path, 'join', [b, a])
    with pymupdf.open(result['outputs'][0]) as doc:
        assert len(doc) == 5
        assert 'Second page 1 Preview' in doc[0].get_text()
        assert 'First page 1 Preview' in doc[2].get_text()
        assert doc[1].rotation == 90
        assert len(list(doc[0].annots())) == 1
        assert next(l for l in doc[2].get_links() if l['kind'] == pymupdf.LINK_GOTO)['page'] == 3
        assert doc[2].get_label() == 'First-1'
        assert [t[1] for t in doc.get_toc() if t[0] == 1] == ['Second.pdf', 'Thử nghiệm.pdf']
        assert doc.metadata['title'] == 'Joined'
    assert all(Path(p).read_bytes() == data for p, data in before.items())


@pytest.mark.parametrize('mode,value,counts', [('Every page', '', [1, 1, 1]), ('Every N pages', '2', [2, 1]), ('Custom ranges', '3; 1–2', [1, 2])])
def test_split_modes_preserve_pages_and_metadata(tmp_path, mode, value, counts):
    row = source(tmp_path / 'Source.pdf')
    result = execute(tmp_path, 'split', [row], mode=mode, value=value)
    assert len(result['outputs']) == len(counts)
    for path, count in zip(result['outputs'], counts):
        with pymupdf.open(path) as doc:
            assert len(doc) == count
            assert doc.metadata['author'] == 'Synthetic tester'
            assert 'Preview' in doc[0].get_text()
            assert doc[0].get_label().startswith('Document-')


def test_split_keeps_siblings_when_parent_is_omitted(tmp_path):
    row = nested_source(tmp_path / 'Nested.pdf')
    result = execute(tmp_path, 'split', [row], mode='Custom ranges', value='3-5')
    with pymupdf.open(result['outputs'][0]) as doc:
        assert doc.get_toc() == [[1, 'B1', 1], [1, 'B2', 2], [2, 'B2.1', 3]]
        assert [link['page'] for page in doc for link in page.get_links()] == [1, 2]


@pytest.mark.parametrize('operation', ['join', 'split'])
@pytest.mark.parametrize('rotation', [0, 90, 180, 270])
def test_assembly_keeps_destination_position_zoom_and_page_labels(tmp_path, operation, rotation):
    path = tmp_path / 'score.pdf'
    with pymupdf.open() as doc:
        for _ in range(4):
            doc.new_page(width=500, height=700)
        doc[1].insert_link({'kind': pymupdf.LINK_GOTO, 'from': pymupdf.Rect(60, 80, 90, 110),
                            'page': 2, 'to': pymupdf.Point(123, 234), 'zoom': 1.3})
        doc.set_toc([[1, 'Refrain', 3, dict(kind=pymupdf.LINK_GOTO, page=2,
                                              to=pymupdf.Point(123, 234), zoom=1.3)]])
        for p in doc:
            p.set_cropbox(pymupdf.Rect(30, 40, 420, 590))
            p.set_rotation(rotation)
        doc.set_page_labels([dict(startpage=0, prefix='Intro ', style='r', firstpagenum=1),
                             dict(startpage=3, prefix='Song-', style='D', firstpagenum=40)])
        doc.save(path)
    original = path.read_bytes()
    row = inspect(path)
    if operation == 'join':
        result = execute(tmp_path, operation, [source(tmp_path / 'a.pdf', pages=1), row])
        start = 2
    else:
        result = execute(tmp_path, operation, [row], mode='Custom ranges', value='2-4')
        start = 0
    with pymupdf.open(path) as before, pymupdf.open(result['outputs'][0]) as after:
        bookmark = after.get_toc(False)[-1]
        target = before.get_toc(False)[0][-1]
        assert bookmark[2] == start + 2
        assert tuple(bookmark[-1]['to']) == pytest.approx(tuple(target['to']))
        assert bookmark[-1]['zoom'] == pytest.approx(1.3)
        link, = after[start].get_links()
        assert link['page'] == start + 1
        assert tuple(link['to']) == pytest.approx(tuple(target['to']))
        assert after.xref_get_key(link['xref'], 'A/D')[1].endswith('/XYZ 123 466 1.3]')
        assert [after[start+i].get_label() for i in range(3)] == ['Intro ii', 'Intro iii', 'Song-40']
        rules = after.get_page_labels()
        assert [rule.get('style') for rule in rules[-2:]] == ['r', 'D']
        assert rules[-2]['firstpagenum'] == (2 if operation == 'split' else 1)
    assert path.read_bytes() == original


@pytest.mark.parametrize('operation', ['join', 'split'])
def test_plain_pdfs_use_output_page_numbers_without_synthetic_labels(tmp_path, operation):
    rows = [nested_source(tmp_path / 'one.pdf')]
    if operation == 'join':
        rows.append(nested_source(tmp_path / 'two.pdf'))
    result = execute(tmp_path, operation, rows, mode='Custom ranges', value='3-4')
    with pymupdf.open(result['outputs'][0]) as doc:
        assert doc.get_page_labels() == []


def test_join_resumes_physical_numbering_around_labelled_pdf(tmp_path):
    rows = [nested_source(tmp_path / 'one.pdf'), source(tmp_path / 'two.pdf', 'Act', 2),
            nested_source(tmp_path / 'three.pdf')]
    result = execute(tmp_path, 'join', rows)
    with pymupdf.open(result['outputs'][0]) as doc:
        assert [p.get_label() for p in doc] == [
            '1', '2', '3', '4', '5', 'Act-1', 'Act-2', '8', '9', '10', '11', '12']


@pytest.mark.parametrize('prefix', ['Bài hát ', 'Verse / refrain ', 'Part (A) ', 'A\\B '])
def test_split_preserves_label_prefix_bytes(tmp_path, prefix):
    from io import BytesIO
    from pypdf.generic import read_object
    path = tmp_path / 'labels.pdf'
    data = prefix.encode('ascii') if prefix.isascii() else b'\xfe\xff' + prefix.encode('utf-16-be')
    with pymupdf.open() as doc:
        doc.new_page()
        doc.new_page()
        doc.xref_set_key(doc.pdf_catalog(), 'PageLabels', f'<</Nums[0<</P <{data.hex()}> /S/D>>]>>')
        doc.save(path)
    result = execute(tmp_path, 'split', [inspect(path)], mode='Custom ranges', value='2')
    with pymupdf.open(result['outputs'][0]) as output:
        _, array = output.xref_get_key(output.pdf_catalog(), 'PageLabels/Nums')
        start, label = read_object(BytesIO(array.encode()), None)
        assert start == 0 and label['/P'] == prefix and label['/St'] == 2


@pytest.mark.parametrize('view', ['/XYZ null 420 null', '/Fit', '/FitH 420', '/FitR 10 20 100 110'])
def test_split_keeps_view_modes_and_null_coordinates(tmp_path, view):
    path = tmp_path / 'song.pdf'
    source(tmp_path / 'base.pdf')
    with pymupdf.open(tmp_path / 'base.pdf') as doc:
        for item in (doc[0].get_links()[0], doc.get_toc(False)[-1][-1]):
            doc.xref_set_key(item['xref'], 'A/D', f'[{doc[1].xref} 0 R {view}]')
        doc.save(path)
    result = execute(tmp_path, 'split', [inspect(path)], mode='Custom ranges', value='1-2')
    with pymupdf.open(result['outputs'][0]) as output:
        for item in (output[0].get_links()[0], output.get_toc(False)[-1][-1]):
            assert output.xref_get_key(item['xref'], 'A/D')[1] == f'[{output[1].xref} 0 R{view}]'


def test_join_generated_bookmark_opens_at_cropped_top_left(tmp_path):
    path = tmp_path / 'cropped.pdf'
    with pymupdf.open() as doc:
        page = doc.new_page(width=460, height=700)
        page.set_cropbox(pymupdf.Rect(70, 85, 430, 610))
        page.set_rotation(270)
        doc.save(path)
    result = execute(tmp_path, 'join', [source(tmp_path / 'first.pdf'), inspect(path)])
    with pymupdf.open(result['outputs'][0]) as output:
        level, title, page, item = output.get_toc(False)[-1]
        assert (level, title, page) == (1, 'cropped.pdf', 4)
        assert tuple(item['to']) == pytest.approx((0, 0), abs=.01)


def test_split_rebases_nested_page_label_tree(tmp_path):
    path = tmp_path / 'tree.pdf'
    with pymupdf.open() as doc:
        for _ in range(4):
            doc.new_page()
        first = doc.get_new_xref()
        doc.update_object(first, '<</Nums [0 <</S/r>>] /Limits [0 0]>>')
        second = doc.get_new_xref()
        doc.update_object(second, '<</Nums [2 <</P (Index)/St 5>>] /Limits [2 2]>>')
        children = doc.get_new_xref()
        doc.update_object(children, f'[{first} 0 R {second} 0 R]')
        doc.xref_set_key(doc.pdf_catalog(), 'PageLabels', f'<</Kids {children} 0 R>>')
        doc.save(path)
    out = execute(tmp_path, 'split', [inspect(path)], mode='Custom ranges', value='2-4')
    with pymupdf.open(out['outputs'][0]) as result:
        assert [page.get_label() for page in result] == ['ii', 'Index', 'Index']


@pytest.mark.parametrize('fault', ['labels', 'bookmark'])
def test_export_rejects_wrong_label_or_bookmark_before_publication(tmp_path, monkeypatch, fault):
    from preview_cleaner import assembly
    row = source(tmp_path / 'Source.pdf')
    if fault == 'labels':
        monkeypatch.setattr(assembly, 'set_labels', lambda doc, rules: None)
    else:
        apply_view = assembly._set_view

        def move_bookmark(doc, item, target, view):
            if 'from' not in item:
                view = '/XYZ 100 200 2'
            apply_view(doc, item, target, view)

        monkeypatch.setattr(assembly, '_set_view', move_bookmark)
    with pytest.raises(CleanerError, match='verification failed'):
        execute(tmp_path, 'split', [row], mode='Custom ranges', value='1-3')
    assert not list((tmp_path / 'outputs').iterdir())


@pytest.mark.parametrize('change', ['wrong_page', 'missing_uri', 'swapped', 'position', 'zoom'])
def test_verification_detects_invisible_link_changes(change):
    def linked_pdf(changed):
        with pymupdf.open() as doc:
            for _ in range(3):
                doc.new_page()
            pages = [1, 2]
            if changed and change == 'wrong_page':
                pages[0] = 2
            if changed and change == 'swapped':
                pages.reverse()
            for y, target in zip([20, 80], pages):
                doc[0].insert_link({'kind': pymupdf.LINK_GOTO, 'from': pymupdf.Rect(20, y, 50, y+20),
                                    'page': target,
                                    'to': pymupdf.Point(0, 50 if changed and change == 'position' else 0),
                                    'zoom': 2 if changed and change == 'zoom' else 1})
            if not changed or change != 'missing_uri':
                doc[0].insert_link({'kind': pymupdf.LINK_URI, 'from': pymupdf.Rect(20, 140, 50, 160),
                                    'uri': 'https://example.org'})
            return doc.tobytes()

    with pymupdf.open(stream=linked_pdf(False), filetype='pdf') as original, \
            pymupdf.open(stream=linked_pdf(True), filetype='pdf') as changed:
        assert original[0].get_pixmap().digest == changed[0].get_pixmap().digest
        with pytest.raises(CleanerError, match='link'):
            verify_pages(changed, [(original, 0, 2)], lambda _: None)


def test_split_rejects_lost_bookmarks_before_writing(tmp_path, monkeypatch):
    row = nested_source(tmp_path / 'Nested.pdf')
    monkeypatch.setattr(pymupdf.Document, 'set_toc', lambda *args: None)
    with pytest.raises(CleanerError, match='bookmark'):
        execute(tmp_path, 'split', [row], mode='Custom ranges', value='3-5')
    assert not list((tmp_path / 'outputs').iterdir())


def test_split_remaps_bookmarks_and_drops_external_part_links(tmp_path):
    row = source(tmp_path / 'Source.pdf')
    result = execute(tmp_path, 'split', [row], mode='Custom ranges', value='1; 2-3')
    with pymupdf.open(result['outputs'][0]) as doc:
        assert [l['kind'] for l in doc[0].get_links()] == [pymupdf.LINK_URI]
        assert doc.get_toc() == [[1, 'Document start', 1]]
    with pymupdf.open(result['outputs'][1]) as doc:
        assert doc.get_toc() == [[1, 'Last page', 2]]


@pytest.mark.parametrize('value', ['', '0', '4', '3-1', '1-2; 2-3', '1;;2', '1,2', 'one', '-1', '1-'])
def test_invalid_ranges(value):
    with pytest.raises(ValueError):
        split_ranges(3, 'Custom ranges', value)


@pytest.mark.parametrize('value', ['0', '-1', '1.5', '', 'abc'])
def test_invalid_chunk_size(value):
    with pytest.raises(ValueError):
        split_ranges(3, 'Every N pages', value)


def test_ranges_allow_omissions_and_large_chunk():
    assert split_ranges(10, 'Custom ranges', ' 1–3 ; 10 ') == [(0, 2), (9, 9)]
    assert split_ranges(3, 'Every N pages', '10') == [(0, 2)]


@pytest.mark.parametrize('password', ['', 'secret'])
def test_encrypted_inputs_blocked_even_without_opening_password(tmp_path, password):
    path = tmp_path / 'encrypted.pdf'
    with pymupdf.open() as doc:
        doc.new_page()
        doc.save(path, encryption=pymupdf.PDF_ENCRYPT_AES_256, owner_pw='owner', user_pw=password, permissions=0)
    with pytest.raises(CleanerError, match='Encrypted'):
        inspect(path)


@pytest.mark.parametrize('storage', ['direct', 'form_reference', 'fields_reference', 'defaults'])
def test_empty_acroform_allows_split_and_join(tmp_path, storage):
    path = tmp_path / 'Empty form.pdf'
    with pymupdf.open() as doc:
        for text in ('First', 'Second'):
            doc.new_page().insert_text((50, 60), text)
        fields = '[]'
        if storage in ('fields_reference', 'defaults'):
            ref = doc.get_new_xref()
            doc.update_object(ref, fields)
            fields = f'{ref} 0 R'
        defaults = ''
        if storage == 'defaults':
            defaults = ('/DA (/Helv 0 Tf 0 g) /DR << /Font << /Helv '
                        '<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >> >> >>')
        form = f'<< /Fields {fields} {defaults} >>'
        if storage in ('form_reference', 'defaults'):
            ref = doc.get_new_xref()
            doc.update_object(ref, form)
            form = f'{ref} 0 R'
        doc.xref_set_key(doc.pdf_catalog(), 'AcroForm', form)
        doc.save(path)
    before = path.read_bytes()
    row = inspect(path)
    parts = execute(tmp_path, 'split', [row], mode='Every page')
    assert len(parts['outputs']) == 2
    other = source(tmp_path / 'Other.pdf', pages=1)
    joined = execute(tmp_path, 'join', [row, other])
    with pymupdf.open(joined['outputs'][0]) as result:
        assert len(result) == 3
        assert [result[i].get_text().strip() for i in range(2)] == ['First', 'Second']
    assert path.read_bytes() == before


@pytest.mark.parametrize('form', [
    '<< /Fields [] /XFA (data) >>',
    '<< /Fields [] /DA () /DR << >> /XFA (data) >>',
    '<< /Fields [] /DA 42 >>',
    '<< /Fields [] /DR (invalid) >>',
    '<< /DA () /DR << >> >>',
    '<< /Fields [<< /FT /Tx /T (hidden) >>] >>',
    '<< /Fields () >>',
    '<< /Fields [] /SigFlags 3 >>',
    '<< >>',
])
def test_incomplete_or_active_acroform_stays_blocked(tmp_path, form):
    path = tmp_path / 'Form.pdf'
    with pymupdf.open() as doc:
        doc.new_page()
        doc.xref_set_key(doc.pdf_catalog(), 'AcroForm', form)
        doc.save(path)
    with pytest.raises(CleanerError, match='forms|signature'):
        inspect(path)


def test_widget_with_empty_field_list_stays_blocked(tmp_path):
    path = tmp_path / 'Widget.pdf'
    with pymupdf.open() as doc:
        page = doc.new_page()
        widget = pymupdf.Widget()
        widget.field_name = 'visible'
        widget.field_type = pymupdf.PDF_WIDGET_TYPE_TEXT
        widget.rect = pymupdf.Rect(20, 20, 100, 50)
        page.add_widget(widget)
        doc.xref_set_key(doc.pdf_catalog(), 'AcroForm', '<< /Fields [] >>')
        doc.save(path)
    with pytest.raises(CleanerError, match='forms'):
        inspect(path)


@pytest.mark.parametrize('feature', ['form', 'signature', 'attachment', 'layers', 'tagged'])
def test_unsupported_document_features_blocked(tmp_path, feature):
    path = tmp_path / 'unsupported.pdf'
    with pymupdf.open() as doc:
        page = doc.new_page()
        if feature in ('form', 'signature'):
            widget = pymupdf.Widget()
            widget.field_name = 'test'
            widget.field_type = pymupdf.PDF_WIDGET_TYPE_SIGNATURE if feature == 'signature' else pymupdf.PDF_WIDGET_TYPE_TEXT
            widget.rect = pymupdf.Rect(20, 20, 100, 50)
            page.add_widget(widget)
        elif feature == 'attachment':
            doc.embfile_add('test.txt', b'synthetic')
        elif feature == 'layers':
            doc.add_ocg('Layer')
        else:
            doc.xref_set_key(doc.pdf_catalog(), 'StructTreeRoot', '<< /Type /StructTreeRoot >>')
        doc.save(path)
    with pytest.raises(CleanerError):
        inspect(path)


def test_changed_source_and_no_overwrite(tmp_path):
    row = source(tmp_path / 'Source.pdf')
    first = execute(tmp_path, 'split', [row], mode='Every page')
    original_outputs = [Path(p).read_bytes() for p in first['outputs']]
    second = execute(tmp_path, 'split', [row], mode='Every page')
    assert all('(2)' in p for p in second['outputs'])
    assert [Path(p).read_bytes() for p in first['outputs']] == original_outputs
    Path(row['path']).write_bytes(b'changed')
    with pytest.raises(CleanerError, match='Source changed'):
        execute(tmp_path, 'split', [row], mode='Every page')


def finish(job):
    events = []
    end = time.monotonic() + 30
    while time.monotonic() < end:
        events.extend(job.poll())
        if any(e[0] in ('done', 'error') for e in events):
            return events
        time.sleep(.01)
    job.close()
    raise AssertionError('Worker timed out')


def test_worker_inspection_reports_each_file_and_keeps_running(tmp_path):
    row = source(tmp_path / 'source.pdf')
    bad = tmp_path / 'bad.pdf'
    bad.write_bytes(b'not PDF')
    job = AssemblyJob(dict(operation='inspect', paths=[str(bad), row['path']]))
    events = finish(job)
    results = [e[1] for e in events if e[0] == 'inspected']
    assert 'error' in results[0] and results[1]['pages'] == 3
    assert set(results[1]) == {'path', 'hash', 'bytes', 'pages', 'thumbnail'}
    assert events[-1][0] == 'done' and not job.folder.exists()


def test_worker_exports_and_recovers_completed_outputs(tmp_path):
    row = source(tmp_path / 'source.pdf')
    job = AssemblyJob(dict(operation='split', sources=[row], mode='Every page', destination=str(tmp_path)))
    events = finish(job)
    assert events[-1][0] == 'done'
    assert len(job.outputs) == 3
    assert all(Path(p).is_file() for p in job.outputs)
    assert not list(tmp_path.glob('.*.tmp'))


def test_interrupted_receipts_keep_completed_paths_and_release_worker(tmp_path):
    job = AssemblyJob(dict(operation='inspect', paths=[]))
    completed = tmp_path / 'Bài hát.pdf'
    completed.write_bytes(b'completed')
    receipt = json.dumps(str(completed)).encode()
    (job.folder / 'saved.jsonl').write_bytes(receipt + b'\nnull\n"partial\xff')
    (job.folder / 'publishing.json').write_text('null')
    job.close()
    job.close()
    assert job.outputs == [str(completed)]
    assert job.process.poll() is not None and job.receiver.closed
    assert not job.folder.exists() and completed.read_bytes() == b'completed'


def test_cancel_removes_staging_but_recovers_published_file(tmp_path):
    # Model the exact interrupted state after link(), before receipt emission.
    job = AssemblyJob(dict(operation='inspect', paths=[]))
    job.process.terminate()
    job.process.wait()
    staging = tmp_path / f'.{job.folder.name}.pdf.tmp'
    staging.write_bytes(b'complete synthetic file')
    dest = tmp_path / 'complete.pdf'
    import os
    os.link(staging, dest)
    stat = staging.stat()
    (job.folder / 'staging.json').write_text(json.dumps(dict(path=str(staging), inode=[stat.st_dev, stat.st_ino])))
    (job.folder / 'publishing.json').write_text(json.dumps(dict(path=str(dest), inode=[stat.st_dev, stat.st_ino])))
    job.close()
    assert job.outputs == [str(dest)] and dest.exists() and not staging.exists()


@pytest.mark.parametrize('change', ['link', 'size'])
def test_cancel_does_not_report_changed_pending_output(tmp_path, change):
    dest = tmp_path / 'result.pdf'
    dest.write_bytes(b'complete')
    stat = dest.stat()
    if change == 'link':
        moved = dest.rename(tmp_path / 'moved.pdf')
        try:
            dest.symlink_to(moved)
        except (OSError, NotImplementedError):
            pytest.skip('Symbolic links unavailable')
    else:
        dest.write_bytes(b'truncated')
    job = AssemblyJob(dict(operation='inspect', paths=[]))
    info = dict(path=str(dest), inode=[stat.st_dev, stat.st_ino], size=stat.st_size)
    (job.folder / 'publishing.json').write_text(json.dumps(info))
    job.close()
    assert job.outputs == [] and dest.exists()


@pytest.mark.parametrize('name_only', [True, False])
def test_close_keeps_unowned_staging_file(tmp_path, name_only):
    job = AssemblyJob(dict(operation='inspect', paths=[]))
    staging = tmp_path / f'.{job.folder.name}.pdf.tmp'
    staging.write_bytes(b'unrelated')
    marker = str(staging) if name_only else dict(path=str(staging), inode=[-1, -1])
    (job.folder / 'staging.json').write_text(json.dumps(marker))
    job.close()
    assert staging.read_bytes() == b'unrelated'


def test_no_cleaning_pipeline_invoked(tmp_path, monkeypatch):
    from preview_cleaner import core
    monkeypatch.setattr(core, 'clean', lambda *a, **k: pytest.fail('Clean must not run'))
    row = source(tmp_path / 'source.pdf')
    execute(tmp_path, 'split', [row], mode='Every page')


def test_publication_failure_cleans_staging(tmp_path, monkeypatch):
    from preview_cleaner import assembly
    row = source(tmp_path / 'source.pdf')
    def fail(*args):
        raise OSError('Synthetic disk full')
    monkeypatch.setattr(assembly.os, 'link', fail)
    with pytest.raises(OSError, match='disk full'):
        execute(tmp_path, 'split', [row], mode='Every page')
    assert not list((tmp_path / 'outputs').iterdir())


def test_multi_producer_and_raster_corpus_preserved(tmp_path):
    fixtures = Path(__file__).parent / 'fixtures'
    names = ['reportlab-supported.pdf', 'fpdf2-supported.pdf', 'mupdf-nested-form.pdf', 'mupdf-raster.pdf']
    rows = [inspect(fixtures / name) for name in names]
    result = execute(tmp_path, 'join', rows)
    with pymupdf.open(result['outputs'][0]) as joined:
        offset = 0
        for row in rows:
            with pymupdf.open(row['path']) as original:
                for page in original:
                    assert page.get_pixmap().digest == joined[offset].get_pixmap().digest
                    offset += 1


def test_actual_combined_limits_and_worker_failure(tmp_path, monkeypatch):
    from preview_cleaner import assembly
    a = source(tmp_path / 'a.pdf')
    b = source(tmp_path / 'b.pdf')
    monkeypatch.setattr(assembly, 'MAX_PAGES', 5)
    with pytest.raises(CleanerError, match='combined maximum'):
        execute(tmp_path, 'join', [a, b])
    job = AssemblyJob(dict(operation='split', sources=[a], mode='Every page', destination=str(tmp_path)))
    job.process.kill()
    job.process.wait()
    assert finish(job)[-1][0] == 'error'
    assert not job.folder.exists()


def test_worker_timeout_cleans_private_storage():
    job = AssemblyJob(dict(operation='inspect', paths=[]), timeout=0)
    assert job.poll()[0][0] == 'error'
    assert not job.folder.exists()


def test_disk_flush_failure_leaves_no_partial_output(tmp_path, monkeypatch):
    from preview_cleaner import assembly
    row = source(tmp_path / 'source.pdf')
    def fail(*args):
        raise OSError('Synthetic disk full')
    monkeypatch.setattr(assembly.os, 'fsync', fail)
    with pytest.raises(OSError, match='disk full'):
        execute(tmp_path, 'split', [row], mode='Every page')
    assert not list((tmp_path / 'outputs').iterdir())
