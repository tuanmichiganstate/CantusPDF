from copy import deepcopy
import uuid
import pymupdf
import pytest
from preview_cleaner.core import CleanerError
from preview_cleaner.music_library import new_set, import_pdf, import_image, export_pdf, prepare_track, encode_project, load_project, run_library
from preview_cleaner.pdf_layout import map_rect, layout_plan, export_options, validate_edits


def project(tmp_path, rotation=0):
    session=tmp_path/'assets';session.mkdir(exist_ok=True)
    path=tmp_path/'Score.pdf'
    with pymupdf.open() as doc:
        for i in range(2):
            page=doc.new_page(width=600,height=800)
            page.insert_text((100,200),f'Score {i+1}',fontsize=16)
            for y in range(260,500,60):
                for row in range(5):page.draw_line((100,y+row*7),(500,y+row*7))
            page.set_cropbox(pymupdf.Rect(20,30,580,770))
            page.set_rotation(rotation)
        doc.save(path)
    model=new_set('service');model['title']='Chúa nhật - bộ nhạc';model['tracks']=[import_pdf(path,session)]
    return model,session,path


@pytest.mark.parametrize('rotation',[0,90,180,270])
def test_crop_rotate_restore_and_project_round_trip(tmp_path,rotation):
    model,session,path=project(tmp_path,rotation)
    original=path.read_bytes();track=model['tracks'][0]
    track['page_edits']={'0':dict(crop=[.1,.1,.9,.9],rotation=90)}
    track['pages']=[1,0]
    with prepare_track(track,session) as prepared, pymupdf.open(stream=export_pdf(model,session,lambda _:None),filetype='pdf') as out:
        assert out[1].rotation==(rotation+90)%360
        assert out[1].get_pixmap().digest==prepared[0].get_pixmap().digest
        assert out[0].get_pixmap().digest==prepared[1].get_pixmap().digest
    saved=tmp_path/'Music.pcset';saved.write_bytes(encode_project(model,session))
    restored,_=load_project(saved,session);assert restored==model
    restored['tracks'][0]['page_edits']={};restored['tracks'][0]['pages']=[0,1]
    with pymupdf.open(path) as before,pymupdf.open(stream=export_pdf(restored,session,lambda _:None),filetype='pdf') as after:
        assert [p.get_pixmap().digest for p in before]==[p.get_pixmap().digest for p in after]
    assert path.read_bytes()==original


@pytest.mark.parametrize('angle',[0,90,180,270])
def test_normalized_note_mapping_is_reversible(angle):
    edit=dict(crop=[.1,.2,.9,.8],rotation=angle)
    rect=[.2,.3,.3,.15]
    assert map_rect(map_rect(rect,edit),edit,inverse=True)==pytest.approx(rect)


@pytest.mark.parametrize('flatten', [False, True])
def test_reordered_pages_preserve_outline_hierarchy_and_link_targets(tmp_path, flatten):
    from test_assembly import nested_source
    path = tmp_path / 'Nested.pdf'
    nested_source(path)
    original = path.read_bytes()
    session = tmp_path / 'assets'
    session.mkdir()
    track = import_pdf(path, session)
    track.update(title='Chương I', section='Nhập lễ', pages=[4, 0, 2, 3])
    model = new_set()
    model['tracks'] = [track]
    model['export_options'] = dict(cover=True, contents=True, odd_starts=True, flatten=flatten)
    data = export_pdf(model, session, lambda _: None)
    with pymupdf.open(stream=data, filetype='pdf') as output:
        assert output.get_toc() == [
            [1, 'Nhập lễ', 3], [2, 'Chương I', 3], [3, 'A', 4],
            [3, 'B1', 5], [3, 'B2', 6], [4, 'B2.1', 3],
        ]
        assert [output[i].get_text().strip() for i in range(2, 6)] == [
            'Score 5', 'Score 1', 'Score 3', 'Score 4']
        assert [link['page'] for page in output for link in page.get_links()
                if link['kind'] == pymupdf.LINK_GOTO] == [2, 3, 5, 2]
        assert output[3].get_links()[0]['uri'] == 'https://example.org'
    assert path.read_bytes() == original


def refrain_project(tmp_path, kind='service', rotation=0):
    path = tmp_path / 'Refrain.pdf'
    with pymupdf.open() as doc:
        for i in range(3):
            doc.new_page(width=500, height=700).insert_text((100, 200), f'Page {i + 1}')
        doc[0].insert_link({'kind': pymupdf.LINK_GOTO, 'page': 2, 'to': pymupdf.Point(123, 234),
                            'zoom': 1.3, 'from': pymupdf.Rect(60, 80, 90, 110)})
        doc.set_toc([[1, 'Omitted', 2], [2, 'Refrain', 3], [2, 'Verse', 1]])
        for row, index, view in zip(doc.get_toc(False)[1:], [2, 0], ['/XYZ 123 466 1.3', '/FitH 420']):
            doc.xref_set_key(row[3]['xref'], 'A/D', f'[{doc[index].xref} 0 R {view}]')
        doc.save(path)
    session = tmp_path / 'assets'
    session.mkdir()
    track = import_pdf(path, session)
    track.update(pages=[2, 0], section='Nhập lễ', title='Bài hát',
                 page_edits={'2': dict(crop=[.1, .1, .9, .9], rotation=rotation)})
    model = new_set(kind)
    model.update(tracks=[track], export_options=dict(contents=True, odd_starts=True, flatten=kind == 'service'))
    return model, session


@pytest.mark.parametrize('kind', ['practice', 'service'])
@pytest.mark.parametrize('rotation', [0, 90, 180, 270])
def test_export_keeps_source_views_separate_from_song_bookmarks(tmp_path, kind, rotation):
    model, session = refrain_project(tmp_path, kind, rotation)
    with pymupdf.open(stream=export_pdf(model, session, lambda _: None), filetype='pdf') as doc:
        assert doc.get_toc() == [[1, 'Nhập lễ', 3], [2, 'Bài hát', 3],
                                 [3, 'Refrain', 3], [3, 'Verse', 4]]
        section, song, refrain, verse = [row[3] for row in doc.get_toc(False)]
        for generated in (section, song, doc[0].get_links()[0]):
            assert tuple(generated['to']) == pytest.approx((0, 0), abs=.01)
        link, = doc[3].get_links()
        for item in (link, refrain):
            assert doc.xref_get_key(item['xref'], 'A/D')[1] == f'[{doc[2].xref} 0 R/XYZ 123 466 1.3]'
        assert doc.xref_get_key(verse['xref'], 'A/D')[1] == f'[{doc[3].xref} 0 R/FitH 420]'


def test_repeated_song_bookmarks_follow_each_copy_after_reordering(tmp_path):
    model, session = refrain_project(tmp_path)
    model['tracks'].append(dict(model['tracks'][0], id=str(uuid.uuid4()), pages=[0, 2]))
    with pymupdf.open(stream=export_pdf(model, session, lambda _: None), filetype='pdf') as doc:
        assert [row[2] for row in doc.get_toc()] == [3, 3, 3, 4, 5, 6, 5]
        for row, source, target in [(2, 3, 2), (5, 4, 5)]:
            bookmark = doc.get_toc(False)[row][3]
            link, = doc[source].get_links()
            for item in (bookmark, link):
                assert doc.xref_get_key(item['xref'], 'A/D')[1] == f'[{doc[target].xref} 0 R/XYZ 123 466 1.3]'


@pytest.mark.parametrize('view', ['/XYZ 123 466 0', '/XYZ 123 480 1.3', '/Fit'])
def test_music_export_rejects_changed_source_bookmark(tmp_path, monkeypatch, view):
    from preview_cleaner import music_library
    model, session = refrain_project(tmp_path)
    write_bookmarks = music_library.set_bookmarks

    def change_view(doc, toc):
        write_bookmarks(doc, toc)
        item = doc.get_toc(False)[2][3]
        doc.xref_set_key(item['xref'], 'A/D', f'[{doc[2].xref} 0 R {view}]')

    monkeypatch.setattr(music_library, 'set_bookmarks', change_view)
    path = tmp_path / 'invalid.pdf'
    request = dict(operation='library_export', model=model, session=str(session), destination=str(path))
    with pytest.raises(CleanerError, match='bookmark position verification failed'):
        run_library(request, tmp_path, lambda _: None)
    assert not path.exists()


@pytest.mark.parametrize('fault', ['missing', 'wrong_page', 'wrong_position'])
def test_export_rejects_incorrect_contents_links_before_writing(tmp_path, monkeypatch, fault):
    model, session, _ = project(tmp_path)
    model['export_options'] = dict(cover=True, contents=True)

    def bad_links(doc, plan):
        if fault != 'missing':
            doc[1].insert_link({'kind': pymupdf.LINK_GOTO, 'from': pymupdf.Rect(42, 100, 553, 146),
                                'page': 0 if fault == 'wrong_page' else 2, 'to': pymupdf.Point(0, 120)})

    monkeypatch.setattr('preview_cleaner.music_library.add_contents_links', bad_links)
    output = tmp_path / 'incomplete.pdf'
    request = dict(operation='library_export', model=model, session=str(session), destination=str(output))
    with pytest.raises(CleanerError, match='link'):
        run_library(request, tmp_path, lambda _: None)
    assert not output.exists()


@pytest.mark.parametrize('rotation', [0, 90, 180, 270])
def test_contents_and_bookmarks_land_at_visible_origin(tmp_path, rotation):
    model, session, path = project(tmp_path, rotation)
    with pymupdf.open(path) as source:
        source.xref_set_key(source[1].xref, 'MediaBox', '[-30 -70 620 820]')
        shifted = tmp_path / 'offset.pdf'
        source.save(shifted)
    track = import_pdf(shifted, session)
    track.update(section='Kết lễ', pages=[1, 0],
                 page_edits={'1': dict(crop=[.12, .13, .91, .97])})
    model.update(tracks=[track], export_options=dict(contents=True, odd_starts=True))
    data = export_pdf(model, session, lambda _: None)
    with pymupdf.open(stream=data, filetype='pdf') as output:
        link, = output[0].get_links()
        assert link['page'] == 2 and 'Score 2' in output[2].get_text()
        assert tuple(link['to']) == pytest.approx((0, 0), abs=.01)
        bookmarks = output.get_toc(False)
        assert [row[2] for row in bookmarks] == [3, 3]
        for row in bookmarks:
            assert tuple(row[3]['to']) == pytest.approx((0, 0), abs=.01)


def labelled_project(tmp_path, kind):
    path = tmp_path / 'parts.pdf'
    with pymupdf.open() as doc:
        for _ in range(6):
            doc.new_page()
        doc.set_page_labels([dict(startpage=0, prefix='Intro ', style='r', firstpagenum=1),
                             dict(startpage=3, prefix='Part ', style='D', firstpagenum=7)])
        doc.save(path)
    session = tmp_path / 'assets'
    session.mkdir()
    model = new_set(kind)
    model['tracks'] = [dict(import_pdf(path, session), pages=[5, 1, 2, 3, 4])]
    return model, session


@pytest.mark.parametrize('kind', ['practice', 'service'])
def test_reordered_labels_keep_ranges_and_skip_front_matter_and_blanks(tmp_path, kind):
    model, session = labelled_project(tmp_path, kind)
    model['export_options'] = dict(contents=True, odd_starts=True, flatten=kind == 'service')
    expected = ['1', '2', 'Part 9', 'Intro ii', 'Intro iii', 'Part 7', 'Part 8']
    starts = [0, 2, 3, 5]
    if kind == 'service':
        model['tracks'].append(dict(model['tracks'][0], id='repeat', pages=[2, 0]))
        expected.extend(['8', 'Intro iii', 'Intro i'])
        starts.extend([7, 8, 9])
    with pymupdf.open(stream=export_pdf(model, session, lambda _: None), filetype='pdf') as doc:
        assert [page.get_label() for page in doc] == expected
        assert [rule['startpage'] for rule in doc.get_page_labels()] == starts


def test_export_numbering_overrides_source_labels(tmp_path):
    model, session = labelled_project(tmp_path, 'practice')
    model['export_options'] = dict(numbers=True, number_start=15)
    with pymupdf.open(stream=export_pdf(model, session, lambda _: None), filetype='pdf') as doc:
        assert [page.get_label() for page in doc] == ['15', '16', '17', '18', '19']


def test_music_labels_preserve_literal_and_unicode_prefixes_through_project(tmp_path):
    from io import BytesIO
    from pypdf import PdfReader
    prefix = 'Bài hát (A/B) '
    encoded = b'\xfe\xff' + prefix.encode('utf-16-be')
    path = tmp_path / 'score.pdf'
    with pymupdf.open() as doc:
        for _ in range(5):
            doc.new_page()
        doc.xref_set_key(doc.pdf_catalog(), 'PageLabels',
                         f'<</Nums[0<</P <{encoded.hex()}> /S/R>> 3<</P (Coda)>>]>>')
        doc.save(path)
    model = new_set('practice')
    model['tracks'] = [dict(import_pdf(path, tmp_path), pages=[4, 3, 1, 2])]
    project_path = tmp_path / 'labels.pcset'
    project_path.write_bytes(encode_project(model, tmp_path))
    session = tmp_path / 'reopened'
    session.mkdir()
    restored, _ = load_project(project_path, session)
    data = export_pdf(restored, session, lambda _: None)
    with PdfReader(BytesIO(data)) as reader:
        first, fixed, second, numbered = reader.trailer['/Root']['/PageLabels']['/Nums']
        assert first == 0 and fixed['/P'] == 'Coda' and '/S' not in fixed
        assert second == 2 and numbered['/P'] == prefix
        assert numbered['/St'] == 2 and numbered['/S'] == '/R'


@pytest.mark.parametrize('numbers', [False, True])
def test_missing_music_labels_block_publication(tmp_path, monkeypatch, numbers):
    model, session = labelled_project(tmp_path, 'service')
    model['export_options'] = dict(numbers=numbers, number_start=30)
    monkeypatch.setattr('preview_cleaner.music_library.set_labels', lambda doc, labels: None)
    path = tmp_path / 'invalid.pdf'
    request = dict(operation='library_export', model=model, session=str(session), destination=str(path))
    with pytest.raises(CleanerError, match='page label verification failed'):
        run_library(request, tmp_path, lambda _: None)
    assert not path.exists()


@pytest.mark.parametrize('flatten', [False, True])
@pytest.mark.parametrize('start,labels', [(3, ['12', '14']), (5, ['PDF 3', '12'])])
def test_contents_show_printed_numbers_but_link_to_physical_pages(tmp_path, flatten, start, labels):
    model, session, _ = project(tmp_path)
    track = model['tracks'][0]
    model['tracks'] = [dict(track, title='First', pages=[1]),
                       dict(track, title='Second', id='another', pages=[0])]
    model['export_options'] = dict(cover=True, contents=True, odd_starts=True,
                                   numbers=True, number_from=start, number_start=12, flatten=flatten)
    data = export_pdf(model, session, lambda _: None)
    with pymupdf.open(stream=data, filetype='pdf') as doc:
        assert len(doc) == 5
        assert [link['page'] for link in doc[1].get_links()] == [2, 4]
        assert doc[1].get_text().splitlines() == ['Mục lục', 'First', labels[0], 'Second', labels[1]]
        assert [page.get_label() for page in doc] == [
            f'PDF {n}' if n < start else str(12 + n - start) for n in range(1, 6)]
        for index in range(start - 1, len(doc)):
            page = doc[index]
            expected = str(12 + index - (start - 1))
            if flatten:
                assert expected in page.get_text().splitlines()
            else:
                assert [a.info['content'] for a in page.annots()] == [expected]


def test_numbering_cannot_start_past_end_of_layout(tmp_path):
    model, session, _ = project(tmp_path)
    model['export_options'] = dict(numbers=True, number_from=3)
    with pytest.raises(CleanerError, match='output page'):
        export_pdf(model, session, lambda _: None)
    model['export_options']['cover'] = True
    assert layout_plan(model)['total'] == 3
    model['export_options'] = dict(numbers=False, number_from=99)
    assert layout_plan(model)['total'] == 2


def test_numbering_cannot_cover_contents_link(tmp_path):
    model, session, _ = project(tmp_path)
    model['export_options'] = dict(numbers=True, contents=True, number_position='Top center', number_margin=100)
    with pytest.raises(CleanerError, match='overlaps'):
        export_pdf(model, session, lambda _: None)


@pytest.mark.parametrize('fault', ['missing_number', 'wrong_label', 'wrong_bookmark'])
def test_export_checks_final_numbers_and_bookmark_positions(tmp_path, monkeypatch, fault):
    from preview_cleaner import music_library
    model, session, _ = project(tmp_path)
    model['export_options'] = dict(contents=True, numbers=True, number_from=2, number_start=27)
    if fault == 'missing_number':
        monkeypatch.setattr(music_library, 'add_page_numbers', lambda *args: None)
    elif fault == 'wrong_label':
        original = music_library.add_front_matter

        def wrong_label(doc, model, plan):
            changed = deepcopy(model)
            changed['export_options']['number_start'] = 51
            original(doc, changed, plan)

        monkeypatch.setattr(music_library, 'add_front_matter', wrong_label)
    else:
        monkeypatch.setattr(music_library, 'set_bookmarks',
                            lambda doc, toc: doc.set_toc([list(row[:3]) for row in toc]))
    path = tmp_path / 'invalid.pdf'
    request = dict(operation='library_export', model=model, session=str(session), destination=str(path))
    with pytest.raises(CleanerError, match='verification failed'):
        run_library(request, tmp_path, lambda _: None)
    assert not path.exists()


def test_cover_contents_odd_starts_numbering_links(tmp_path):
    model,session,_=project(tmp_path)
    first=model['tracks'][0];first.update(title='Bài ca nhập lễ',section='Nhập lễ',pages=[0])
    second=deepcopy(first);second.update(id=uuid.uuid4().hex,title='Bài ca hiệp lễ',section='Hiệp lễ')
    model['tracks'].append(second)
    model['export_options']=dict(cover=True,contents=True,odd_starts=True,numbers=True)
    plan=layout_plan(model)
    assert plan['total']==5 and [s['start'] for s in plan['songs']]==[2,4]
    data=export_pdf(model,session,lambda _:None)
    with pymupdf.open(stream=data,filetype='pdf') as doc:
        assert len(doc)==5
        assert 'Chúa nhật' in doc[0].get_text()
        assert 'Bài ca nhập lễ' in doc[1].get_text()
        assert [link['page'] for link in doc[1].get_links()]==[2,4]
        assert 'Score' in doc[2].get_text() and 'Score' in doc[4].get_text()
        assert 'Score' not in doc[3].get_text()
        assert [list(p.annots())[-1].info['content'] for p in doc]==['1','2','3','4','5']
        assert doc.get_toc()[0][2]==3


@pytest.mark.parametrize('rotation',[0,90,180,270])
def test_numbering_on_rotated_crop_and_collision(tmp_path,rotation):
    model,session,_=project(tmp_path,rotation)
    model['export_options']=dict(numbers=True,number_start=9,number_from=2)
    with pymupdf.open(stream=export_pdf(model,session,lambda _:None),filetype='pdf') as out:
        assert not list(out[0].annots())
        assert list(out[1].annots())[-1].info['content']=='9'
    model['tracks'][0]['notes']=[dict(id='note',page=0,text='BOTTOM CONTENT',rect=[.1,.8,.8,.18],scope='song',size=14,print=True)]
    model['export_options']=dict(numbers=True,number_margin=30)
    # Yellow note background occupies the number box.
    with pytest.raises(CleanerError,match='overlaps'):
        export_pdf(model,session,lambda _:None)


@pytest.mark.parametrize('rotation', [0, 90, 180, 270])
def test_reimport_clipped_notes_preserves_view_and_allows_removal(tmp_path, rotation):
    model, session, source = project(tmp_path, rotation)
    original = source.read_bytes()
    track = model['tracks'][0]
    track['pages'] = [1, 0]
    edit = dict(crop=[.11, .14, .88, .91], rotation=90)
    track['page_edits'] = {'0': edit}
    track['notes'] = [
        dict(id=text, text=text, page=0, rect=rect, scope='song', size=12, print=visible)
        for text, rect, visible in [
            ('Trên', [.10, .05, .4, .12], True),
            ('Giữa', [.24, .48, .45, .12], True),
            ('Dưới', [.1, .92, .45, .08], True),
            ('Private', [.2, .2, .45, .15], False),
        ]
    ]
    annotated = tmp_path / 'Cropped.pdf'
    annotated.write_bytes(export_pdf(model, session, lambda _: None))
    restored = import_pdf(annotated, session)
    assert [n['text'] for n in restored['notes']] == ['Trên', 'Giữa', 'Dưới']
    assert all(n['page'] == 1 for n in restored['notes'])
    for actual, expected in zip(restored['notes'], track['notes']):
        assert map_rect(actual['rect'], restored['page_edits']['1']) == pytest.approx(
            map_rect(expected['rect'], edit), abs=.00001)
    copy = dict(model, tracks=[restored])
    archive = tmp_path / 'Cropped.pcset'
    archive.write_bytes(encode_project(copy, session))
    copy, _ = load_project(archive, session)
    repeated = export_pdf(copy, session, lambda _: None)
    with pymupdf.open(annotated) as before, pymupdf.open(stream=repeated, filetype='pdf') as after:
        assert before[1].cropbox == after[1].cropbox
        assert before[1].get_pixmap().digest == after[1].get_pixmap().digest
    copy['tracks'][0]['notes'].clear()
    clean = export_pdf(copy, session, lambda _: None)
    with pymupdf.open(stream=clean, filetype='pdf') as result:
        assert not list(result[1].annots())
        assert 'Score 2' in result[0].get_text()
    assert source.read_bytes() == original


def test_flatten_private_notes_and_foreign_annotation(tmp_path):
    model,session,path=project(tmp_path)
    model['tracks'][0]['notes']=[dict(id='a',page=0,text='Hát nhẹ',rect=[.1,.05,.8,.1],scope='song',size=14,print=True),dict(id='b',page=0,text='PRIVATE',rect=[.1,.7,.8,.1],scope='service',size=14,print=False)]
    model['export_options']=dict(flatten=True)
    with pymupdf.open(stream=export_pdf(model,session,lambda _:None),filetype='pdf') as out:
        assert not list(out[0].annots())
        assert 'Hát nhẹ' in out[0].get_text()
        assert 'PRIVATE' not in out[0].get_text()
    assert len(model['tracks'][0]['notes'])==2


def test_image_import_is_lossless_and_portable(tmp_path):
    session=tmp_path/'session';session.mkdir()
    image=tmp_path/'Bài hát.png'
    with pymupdf.open() as d:
        page=d.new_page(width=300,height=400);page.insert_text((50,100),'Image score');pix=page.get_pixmap();pix.save(image)
    original=image.read_bytes();track=import_image(image,session)
    model=new_set('practice');model['tracks']=[track]
    with pymupdf.open(stream=export_pdf(model,session,lambda _:None),filetype='pdf') as out:
        assert len(out)==1 and out[0].get_images()
    assert image.read_bytes()==original and track['source_name']=='Bài hát.png'
    bad=tmp_path/'bad.png';bad.write_text('not an image')
    with pytest.raises(Exception):import_image(bad,session)


def test_limits_and_invalid_crop_options(tmp_path):
    model,session,_=project(tmp_path)
    for crop in ([0,0,.01,1],[-.1,0,1,1],[0,0,float('nan'),1]):
        model['tracks'][0]['page_edits']={'0':dict(crop=crop)}
        with pytest.raises(CleanerError):validate_edits(model['tracks'][0])
    model['tracks'][0]['page_edits']={}
    for options in (dict(number_margin=0),dict(number_from=0),dict(flatten='yes'),dict(number_position='middle')):
        model['export_options']=options
        with pytest.raises(CleanerError):export_options(model)
    model['export_options']=dict(cover=True)
    model['tracks']=[dict(pages=list(range(300)))]
    with pytest.raises(CleanerError,match='300'):layout_plan(model)


def test_worker_thumbnail_preview_and_lossless_optimization(tmp_path):
    model,session,_=project(tmp_path)
    root=tmp_path/'job';root.mkdir()
    base=dict(model=model,session=str(session))
    result=run_library(dict(base,operation='library_thumbnails',track=0,pages=[1,0]),root,lambda _:None)
    assert [p['page'] for p in result['images']]==[1,0]
    assert run_library(dict(base,operation='library_preview',preview_dir=str(root)),root,lambda _:None)['pages']==2
    assert run_library(dict(session=str(root),operation='library_preview_page',page=1),root,lambda _:None)['image']
    model['export_options']=dict(optimize=False);normal=export_pdf(model,session,lambda _:None)
    model['export_options']['optimize']=True;optimized=export_pdf(model,session,lambda _:None)
    assert len(optimized)<=len(normal)
    with pymupdf.open(stream=normal,filetype='pdf') as a,pymupdf.open(stream=optimized,filetype='pdf') as b:
        assert [p.get_pixmap().digest for p in a]==[p.get_pixmap().digest for p in b]


def test_jpeg_import_and_oversized_header_rejection(tmp_path):
    import struct
    session=tmp_path/'assets';session.mkdir()
    path=tmp_path/'Photo.jpg'
    with pymupdf.open() as doc:
        page=doc.new_page(width=200,height=300);page.insert_text((30,50),'JPEG score')
        path.write_bytes(page.get_pixmap().tobytes('jpeg'))
    assert import_image(path,session)['count']==1
    huge=tmp_path/'huge.png'
    huge.write_bytes(b'\x89PNG\r\n\x1a\n'+struct.pack('>I',13)+b'IHDR'+struct.pack('>II',100000,100000))
    with pytest.raises(CleanerError,match='40 megapixels'):import_image(huge,session)


@pytest.mark.parametrize('numbered', [False, True])
def test_long_contents_multiple_pages_and_legacy_project(tmp_path, numbered):
    model,session,_=project(tmp_path)
    track=model['tracks'][0];track['pages']=[0]
    model['tracks']=[dict(deepcopy(track),id=uuid.uuid4().hex,title=f'Bài hát {i+1}') for i in range(15)]
    model['export_options'] = dict(contents=True, cover=numbered, odd_starts=numbered,
                                   numbers=numbered, number_from=5, number_start=9)
    assert layout_plan(model)['contents_pages']==2
    with pymupdf.open(stream=export_pdf(model,session,lambda _:None),filetype='pdf') as output:
        first = 1 if numbered else 0
        assert len(output) == (33 if numbered else 17)
        assert len(output[first].get_links()) == 14
        last = output[first + 1]
        assert last.get_links()[0]['page'] == len(output) - 1
        assert last.get_text().splitlines()[-2:] == ['Bài hát 15', '37' if numbered else '17']
    model['version']=1;model.pop('export_options')
    old=tmp_path/'old.pcset';old.write_bytes(encode_project(model,session))
    loaded,_=load_project(old,session)
    assert loaded['version']==2 and loaded['tracks']==model['tracks']


@pytest.mark.parametrize('rotation', [0, 90, 180, 270])
def test_flatten_foreign_comments_preserves_appearance(tmp_path, rotation):
    model,session,path=project(tmp_path)
    with pymupdf.open(path) as doc:
        page = doc[0]
        comment = page.add_text_annot((100,600),'Foreign comment')
        # The same appearance can also be used on an unrotated page.
        other_page = doc[1]
        second = other_page.add_text_annot((200,600),'Another comment')
        doc.xref_set_key(second.xref, 'AP/N', doc.xref_get_key(comment.xref, 'AP/N')[1])
        other=tmp_path/'With comment.pdf';doc.save(other)
    model['tracks']=[import_pdf(other,session)]
    model['tracks'][0]['page_edits'] = {'0': dict(rotation=rotation, crop=[.05,.1,.93,.95])}
    editable=export_pdf(model,session,lambda _:None)
    model['export_options']=dict(flatten=True)
    flattened=export_pdf(model,session,lambda _:None)
    with pymupdf.open(stream=editable,filetype='pdf') as a,pymupdf.open(stream=flattened,filetype='pdf') as b:
        for original, printed in zip(a, b):
            assert list(original.annots()) and not list(printed.annots())
            assert original.get_pixmap().digest == printed.get_pixmap().digest


@pytest.mark.parametrize('rotation',[0,90,180,270])
def test_auto_crop_original_coordinates_and_immutable_source(tmp_path,rotation):
    model,session,path=project(tmp_path,rotation)
    before=path.read_bytes()
    track=model['tracks'][0]
    track['page_edits']={'0':dict(crop=[.1,.1,.9,.9],rotation=90)}
    result=run_library(dict(operation='library_auto_crop',model=model,session=str(session),track=0,pages=[0,1]),tmp_path,lambda _:None)
    for crop in result['crops'].values():
        assert 0<crop[0]<crop[2]<1 and 0<crop[1]<crop[3]<1
    track['page_edits']={'0':dict(crop=result['crops']['0'])}
    with prepare_track(track,session) as doc:
        assert 'Score 1' in doc[0].get_text()
        assert len(doc[0].get_drawings())==20
    assert path.read_bytes()==before


def test_auto_crop_blank_and_faint_edge_content(tmp_path):
    session=tmp_path/'assets';session.mkdir()
    path=tmp_path/'Faint.pdf'
    with pymupdf.open() as doc:
        doc.new_page(width=300,height=400)
        page=doc.new_page(width=300,height=400)
        page.draw_rect((2,2,298,398),color=(.95,.95,.95),width=2)
        doc.save(path)
    model=new_set();model['tracks']=[import_pdf(path,session)]
    result=run_library(dict(operation='library_auto_crop',model=model,session=str(session),track=0,pages=[0,1]),tmp_path,lambda _:None)
    assert result['crops']=={'0':[0,0,1,1],'1':[0,0,1,1]}


def test_reduced_images_preserve_vectors_notes_and_preview_comparison(tmp_path):
    session=tmp_path/'assets';session.mkdir()
    path=tmp_path/'Scan.pdf'
    with pymupdf.open() as source:
        page=source.new_page(width=200,height=200)
        page.draw_rect((0,0,200,200),color=None,fill=(.96,.94,.9))
        for y in range(20,180,7):page.draw_line((10,y),(190,y),width=.4)
        image=page.get_pixmap(matrix=pymupdf.Matrix(5,5)).tobytes('png')
    with pymupdf.open() as doc:
        page=doc.new_page(width=300,height=400)
        page.insert_image((30,100,230,300),stream=image)
        page.insert_text((30,30),'Vector text stays sharp')
        page.draw_line((30,50),(250,50))
        doc.save(path)
    original=path.read_bytes()
    model=new_set('practice');model['tracks']=[import_pdf(path,session)]
    model['tracks'][0]['notes']=[dict(id='a',page=0,text='Sing softly',rect=[.1,.8,.8,.1],scope='song',size=14,print=True)]
    base=export_pdf(model,session,lambda _:None)
    model['export_options']=dict(image_quality='150 dpi · smaller file')
    reduced=export_pdf(model,session,lambda _:None)
    with pymupdf.open(stream=base,filetype='pdf') as a,pymupdf.open(stream=reduced,filetype='pdf') as b:
        assert a[0].get_text()==b[0].get_text()
        assert a[0].get_drawings()==b[0].get_drawings()
        assert list(b[0].annots())[0].info['content']=='Sing softly'
        assert b[0].get_images()[0][2]<a[0].get_images()[0][2]
    result=run_library(dict(operation='library_preview',model=model,session=str(session),preview_dir=str(tmp_path)),tmp_path,lambda _:None)
    # Independent PDF serializations can differ in length. The displayed sizes
    # must match the actual files used by the two preview panes.
    for original_view, name, size, exported in (
        (True, 'export-original.pdf', 'original_size', base),
        (False, 'export-preview.pdf', 'size', reduced),
    ):
        preview = tmp_path / name
        assert result[size] == preview.stat().st_size
        with pymupdf.open(preview) as actual, pymupdf.open(stream=exported, filetype='pdf') as expected:
            assert len(actual) == len(expected) == result['pages']
            assert actual[0].get_images()[0][2:4] == expected[0].get_images()[0][2:4]
            assert actual[0].get_pixmap().digest == expected[0].get_pixmap().digest
        assert run_library(dict(operation='library_preview_page',session=str(tmp_path),page=0,original=original_view),tmp_path,lambda _:None)['image']
    assert path.read_bytes()==original
    model['export_options']['image_quality']='bad'
    with pytest.raises(CleanerError):export_options(model)
