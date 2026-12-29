"""Feature detection on synthetic documents, including direct and indirect objects."""
import json

import pymupdf
import pytest

from preview_cleaner.assembly import inspect
from preview_cleaner.core import CleanerError, analyze, clean
from preview_cleaner.music_library import export_pdf, import_pdf, new_set
from preview_cleaner.pdf_features import State, detect_features
from test_assembly import execute, source


def put(doc, value):
    xref = doc.get_new_xref()
    doc.update_object(xref, value)
    return f'{xref} 0 R'


def sample(tmp_path, entries, *, indirect=False, edit=None):
    path = tmp_path / 'Features.pdf'
    with pymupdf.open() as doc:
        doc.new_page().insert_text((45, 90), 'Test page')
        for key, value in entries.items():
            if indirect:
                if value != '[]' and '[]' in value:
                    value = value.replace('[]', put(doc, '[]'))
                value = put(doc, value)
            doc.xref_set_key(doc.pdf_catalog(), key, value)
        if edit:
            edit(doc)
        doc.save(path)
    return path


EMPTY = {
    'AcroForm': '<< /Fields [] /NeedAppearances false /CO [] /SigFlags 0 /DA () /DR << >> >>',
    'Names': '<< /JavaScript << /Names [] >> /EmbeddedFiles << /Kids [<< /Names [] >>] >> >>',
    'OCProperties': '<< /OCGs [] /D << /Order [] /ON [] /OFF [] >> >>',
    'StructTreeRoot': '<< /Type /StructTreeRoot /K [] >>',
    'AF': '[]',
    'Extra': '<< /ByteRange [] >>',
}


@pytest.mark.parametrize('indirect', [False, True])
def test_inert_declarations_survive_all_workflows(tmp_path, indirect):
    path = sample(tmp_path, EMPTY, indirect=indirect)
    original = path.read_bytes()
    report = json.loads(json.dumps(analyze(original)))
    assert set(report['features'].values()) == {'empty'}
    assert not report['signed_or_signature_fields']
    assert clean(original, remove_overlays=False).pdf_bytes == original
    row = inspect(path)
    other = source(tmp_path / 'Other.pdf', pages=1)
    assert execute(tmp_path, 'split', [row], mode='Every page')['verified']
    assert execute(tmp_path, 'join', [other, row])['verified']
    for kind in ('service', 'practice'):
        model = new_set(kind)
        model['tracks'] = [import_pdf(path, tmp_path)]
        data = export_pdf(model, tmp_path, lambda _: None)
        with pymupdf.open(stream=data, filetype='pdf') as doc:
            assert doc[0].get_text().strip() == 'Test page'
    assert path.read_bytes() == original


@pytest.mark.parametrize('feature,key,value', [
    ('forms', 'AcroForm', '<< /Fields [] /XFA (data) >>'),
    ('forms', 'AcroForm', '<< /Fields [<< /FT /Tx >>] /SigFlags 0 >>'),
    ('attachments', 'Names', '<< /EmbeddedFiles << /Names [(f) << /Type /Filespec >>] >> >>'),
    ('scripts', 'Names', '<< /JavaScript << /Kids [<< /Names [] >> << /Names [(x) << /S /JavaScript >>] >>] >> >>'),
    ('layers', 'OCProperties', '<< /OCGs [<< /Type /OCG >>] /D << /Order [] >> >>'),
    ('tags', 'StructTreeRoot', '<< /Type /StructTreeRoot /K [<< /Type /StructElem >>] >>'),
    ('associated', 'AF', '[<< /Type /Filespec /F (sample.txt) >>]'),
    ('portfolio', 'Collection', '<< /Type /Collection >>'),
])
def test_active_features_block_assembly_and_music(tmp_path, feature, key, value):
    path = sample(tmp_path, {key: value})
    assert analyze(path.read_bytes())['features'][feature] == State.ACTIVE
    with pytest.raises(CleanerError, match='contains'):
        inspect(path)
    with pytest.raises(CleanerError, match='contains'):
        import_pdf(path, tmp_path)


@pytest.mark.parametrize('feature,key,value', [
    ('forms', 'AcroForm', '<< /Fields [] /NeedAppearances true >>'),
    ('forms', 'AcroForm', '<< /Fields [] /NeedAppearances 0 >>'),
    ('forms', 'AcroForm', '<< /Fields [] /CO () >>'),
    ('forms', 'AcroForm', '<< /Fields [] /Extra [] >>'),
    ('associated', 'AF', '(bad)'),
    ('attachments', 'Names', '<< /EmbeddedFiles << /Names [] /Kids [] >> >>'),
    ('scripts', 'Names', '<< /JavaScript << /Names [(odd)] >> >>'),
    ('tags', 'StructTreeRoot', '<< /Type /StructTreeRoot /K [] /ParentTree << /Nums [] >> >>'),
    ('tags', 'StructTreeRoot', '<< /Type /StructTreeRoot >>'),
    ('layers', 'OCProperties', '<< /OCGs [] /D << /Order [(custom)] >> >>'),
    ('layers', 'OCProperties', '<< /OCGs [] /Configs [<< /Name (custom) >>] >>'),
])
def test_ambiguous_declarations_fail_closed(tmp_path, feature, key, value):
    path = sample(tmp_path, {key: value})
    assert analyze(path.read_bytes())['features'][feature] == State.UNKNOWN
    with pytest.raises(CleanerError, match='Cannot verify'):
        inspect(path)


def test_name_tree_cycle_is_not_an_empty_list(tmp_path):
    def cycle(doc):
        ref = doc.get_new_xref()
        doc.update_object(ref, f'<< /Kids [{ref} 0 R] >>')
        doc.xref_set_key(doc.pdf_catalog(), 'Names', f'<< /EmbeddedFiles {ref} 0 R >>')
    path = sample(tmp_path, {}, edit=cycle)
    with pytest.raises(CleanerError, match='Cannot verify.*attachments'):
        inspect(path)


@pytest.mark.parametrize('feature,key,value', [
    ('layers', 'Resources', '<< /Properties << /Layer << /Type /OCG >> >> >>'),
    ('tags', 'StructParents', '0'),
    ('attachments', 'Annots', '[<< /Type /Annot /Subtype /FileAttachment /Rect [0 0 10 10] >>]'),
    ('scripts', 'AA', '<< /O << /S /JavaScript >> >>'),
    ('associated', 'AF', '[<< /Type /Filespec >>]'),
])
def test_page_evidence_overrides_empty_catalog(tmp_path, feature, key, value):
    path = sample(tmp_path, EMPTY, edit=lambda doc: doc.xref_set_key(doc[0].xref, key, value))
    with pymupdf.open(path) as doc:
        assert detect_features(doc)[feature] != State.EMPTY
    with pytest.raises(CleanerError):
        inspect(path)


def test_only_disconnected_unsigned_signature_field_is_ignored(tmp_path):
    path = sample(tmp_path, EMPTY, edit=lambda doc: put(doc, '<< /FT /Sig /T (unused) >>'))
    with pymupdf.open(path) as doc:
        assert doc.xref_get_key(doc.xref_length() - 1, 'FT') == ('name', '/Sig')
    assert inspect(path)['pages'] == 1
    assert clean(path.read_bytes()).pdf_bytes == path.read_bytes()


def test_deleted_object_slot_is_not_a_failed_signature_scan(tmp_path):
    def leave_gap(doc):
        doc.get_new_xref()
        doc.new_page()
    path = sample(tmp_path, {}, edit=leave_gap)
    assert inspect(path)['pages'] == 2


def test_disconnected_signature_data_is_not_an_unused_field(tmp_path):
    path = sample(tmp_path, {}, edit=lambda doc: put(doc, '<< /ByteRange [0 42 100 200] >>'))
    report = analyze(path.read_bytes())
    assert report['features']['signatures'] == State.UNKNOWN
    assert report['signed_or_signature_fields']
    with pytest.raises(CleanerError, match='Cannot verify.*signature'):
        clean(path.read_bytes())


def test_encrypted_pdf_is_checked_after_authentication(tmp_path):
    path = sample(tmp_path, EMPTY)
    with pymupdf.open(path) as doc:
        data = doc.tobytes(encryption=pymupdf.PDF_ENCRYPT_AES_256, owner_pw='owner',
                           user_pw='open', permissions=0)
    assert set(analyze(data, password='open')['features'].values()) == {State.EMPTY}
    with pymupdf.open(path) as doc:
        doc.xref_set_key(doc.pdf_catalog(), 'Extra', '<< /FT /Sig >>')
        data = doc.tobytes(encryption=pymupdf.PDF_ENCRYPT_AES_256, owner_pw='owner',
                           user_pw='open', permissions=0)
    with pytest.raises(CleanerError, match='signature fields'):
        clean(data, password='open', remove_overlays=False, for_import=True)


@pytest.mark.parametrize('entry,state', [
    ('<< /FT /Sig >>', State.ACTIVE),
    ('<< /Type /Sig /ByteRange [] >>', State.ACTIVE),
    ('<< /Type /DocTimeStamp >>', State.ACTIVE),
    ('<< /ByteRange [] /Contents (data) >>', State.UNKNOWN),
    ('<< /ByteRange [0 42 100 200] >>', State.UNKNOWN),
    ('<< /ByteRange (malformed) >>', State.UNKNOWN),
])
def test_signature_evidence_blocks_edits(tmp_path, entry, state):
    path = sample(tmp_path, {'Extra': entry}, indirect=True)
    assert analyze(path.read_bytes())['features']['signatures'] == state
    with pytest.raises(CleanerError, match='signature'):
        inspect(path)
    with pytest.raises(CleanerError, match='signature'):
        clean(path.read_bytes(), remove_overlays=False)
