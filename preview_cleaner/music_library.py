"""Portable music sets and editable PDF notes; source assets remain immutable."""
from __future__ import annotations

import base64
import html
import io
import json
import os
from pathlib import Path
import re
import struct
from tempfile import NamedTemporaryFile
import uuid
import zipfile

import pymupdf

from .assembly import (digest, insert_pages, mapped_labels, mapped_toc, open_source, publish,
                       read_labels, set_bookmarks, set_labels, source_bookmarks, staged_output,
                       verify_labels, verify_pages)
from .core import CleanerError, MAX_FILE_BYTES, MAX_PAGES, json_bytes, read_limited
from .import_prepare import import_snapshot
from .pdf_layout import (valid_crop, validate_edits, export_options, apply_geometry, layout_plan,
                         add_front_matter, add_contents_links, add_page_numbers, verify_navigation,
                         prepare_comment_icons)

NOTE_PREFIX = 'PreviewCleanerNote:1:'
FORMAT = 'preview-cleaner-music-set'
MAX_MANIFEST = 2 * 1024 * 1024


def new_set(kind='service'):
    return dict(format=FORMAT, version=2, kind=kind, title='Service collection' if kind == 'service' else 'PDF notes', tracks=[])


def selected_pages(text, count):
    if not text.strip():
        return list(range(count))
    seen, pages = set(), []
    for item in text.replace(';', ',').split(','):
        match = re.fullmatch(r'\s*(\d+)\s*(?:[-–]\s*(\d+)\s*)?', item)
        if not match:
            raise ValueError('Use pages such as 1–3, 5. Leave blank to keep all pages.')
        first, last = int(match[1]), int(match[2] or match[1])
        if not 1 <= first <= last <= count:
            raise ValueError(f'Pages must be within 1–{count}, in ascending ranges.')
        for page in range(first - 1, last):
            if page in seen:
                raise ValueError('A page cannot be included twice in the same song.')
            seen.add(page)
            pages.append(page)
    return pages


def page_text(pages):
    groups = []
    for page in pages:
        if groups and page == groups[-1][1] + 1:
            groups[-1][1] = page
        else:
            groups.append([page, page])
    return ', '.join(str(a + 1) if a == b else f'{a + 1}–{b + 1}' for a, b in groups)


def validate_note(note, count):
    if not isinstance(note, dict) or not isinstance(note.get('id'), str) or len(note['id']) > 80:
        raise CleanerError('Invalid note identity.')
    if type(note.get('page')) is not int or not 0 <= note['page'] < count:
        raise CleanerError('Note page is outside the source PDF.')
    if not isinstance(note.get('text'), str) or not 1 <= len(note['text']) <= 1000:
        raise CleanerError('Notes need 1–1000 characters.')
    if note.get('scope') not in ('song', 'service') or type(note.get('print')) is not bool:
        raise CleanerError('Invalid note scope or print setting.')
    rect = note.get('rect')
    if not isinstance(rect, list) or len(rect) != 4 or any(type(v) not in (int, float) for v in rect):
        raise CleanerError('Invalid note position.')
    x, y, w, h = rect
    if not (0 <= x < 1 and 0 <= y < 1 and .01 <= w <= 1 and .01 <= h <= 1 and x + w <= 1.000001 and y + h <= 1.000001):
        raise CleanerError('The note must fit inside the page.')
    rotation = note.get('rotation', 0)
    if type(rotation) is not int or rotation not in (0, 90, 180, 270):
        raise CleanerError('Invalid note rotation.')
    size = note.get('size')
    if type(size) not in (int, float) or not 8 <= size <= 40:
        raise CleanerError('Note text size must be between 8 and 40 pt.')


def validate_model(model) -> bytes:
    """Validate the project and return the exact manifest bytes allowed in its archive."""
    if (not isinstance(model, dict) or model.get('format') != FORMAT
            or type(model.get('version')) is not int or model['version'] not in (1, 2)):
        raise CleanerError('Unsupported music-set format or version.')
    if model.get('kind') not in ('service', 'practice') or not isinstance(model.get('title'), str) or len(model['title']) > 300:
        raise CleanerError('Invalid music-set details.')
    export_options(model)
    tracks = model.get('tracks')
    if not isinstance(tracks, list) or len(tracks) > 300:
        raise CleanerError('A music set accepts at most 300 songs.')
    if model['kind'] == 'practice' and len(tracks) > 1:
        raise CleanerError('A PDF notes project contains one song.')
    ids, note_ids = set(), set()
    for track in tracks:
        if not isinstance(track, dict) or not isinstance(track.get('id'), str) or track['id'] in ids:
            raise CleanerError('Invalid or duplicate song identity.')
        ids.add(track['id'])
        if not isinstance(track.get('asset'), str) or not re.fullmatch('[a-f0-9]{64}', track['asset']):
            raise CleanerError('Invalid PDF asset identity.')
        for field in ('title', 'section', 'source_name'):
            if not isinstance(track.get(field), str) or len(track[field]) > 300:
                raise CleanerError('Invalid song details.')
        count, pages = track.get('count'), track.get('pages')
        if type(count) is not int or not 1 <= count <= MAX_PAGES:
            raise CleanerError('Invalid song page count.')
        if not isinstance(pages, list) or not pages or any(type(p) is not int or not 0 <= p < count for p in pages) or len(set(pages)) != len(pages):
            raise CleanerError('Invalid selected pages.')
        validate_edits(track)
        notes = track.get('notes')
        if not isinstance(notes, list) or len(notes) > 300:
            raise CleanerError('A song accepts at most 300 notes.')
        for note in notes:
            validate_note(note, count)
            if note['id'] in note_ids:
                raise CleanerError('Duplicate note identity.')
            note_ids.add(note['id'])
    if sum(len(t['pages']) for t in tracks) > MAX_PAGES:
        raise CleanerError('A music set accepts at most 300 selected pages.')
    try:
        manifest = json_bytes(model)
    except (ValueError, TypeError, RecursionError) as exc:
        raise CleanerError('Invalid music-set details.') from exc
    if len(manifest) > MAX_MANIFEST:
        raise CleanerError('Music-set details exceed the size limit.')
    return manifest


def note_rect(page, note):
    x, y, w, h = note['rect']
    box = page.rect
    return pymupdf.Rect(x * box.width, y * box.height, (x + w) * box.width, (y + h) * box.height)


def add_note(page, note):
    visible = note_rect(page, note)
    content = '<p>' + html.escape(note['text']).replace('\n', '<br>') + '</p>'
    css = f'font-family: sans-serif; font-size: {note["size"]}pt; color: #123a56; margin: 0; padding: 0;'
    width, height = (visible.height, visible.width) if note.get('rotation', 0) in (90, 270) else (visible.width, visible.height)
    story = pymupdf.Story(html=content, user_css='p {' + css + '}')
    more, _ = story.place(pymupdf.Rect(0, 0, width - 4, height - 4))
    if more:
        raise CleanerError('Note text does not fit. Increase its width/height or reduce the text size.')
    annot = page.add_freetext_annot(visible * page.derotation_matrix, content, richtext=True, style=css,
                                   fill_color=(1, 1, .85), border_width=0,
                                   border_color=(.5, .5, .3), rotate=(page.rotation + note.get('rotation', 0)) % 360)
    details = {key: note[key] for key in ('id', 'scope', 'size', 'print')}
    details['rotation'] = note.get('rotation', 0)
    annot.set_info(title='Cantus PDF', content=note['text'], subject=NOTE_PREFIX + json.dumps(details))
    annot.set_flags(pymupdf.PDF_ANNOT_IS_PRINT if note['print'] else 0)
    return annot


def _relative_rect(rect, box):
    return [(rect.x0 - box.x0) / box.width, (rect.y0 - box.y0) / box.height,
            rect.width / box.width, rect.height / box.height]


def _recover_note_crop(page, entries, edits):
    """Keep the PDF's visible area as an editable crop around its original notes."""
    visible = page.rect
    box = pymupdf.Rect(visible)
    for _, rect, _ in entries:
        box |= rect
    if box == visible:
        return visible
    x, y, width, height = _relative_rect(visible, box)
    crop = [x, y, min(1, x + width), min(1, y + height)]
    if not valid_crop(crop):
        return visible
    offset = page.cropbox_position
    expanded = box * page.derotation_matrix
    expanded += (offset.x, offset.y, offset.x, offset.y)
    try:
        page.set_cropbox(expanded)
    except ValueError:
        # A foreign or damaged annotation may extend beyond the physical page.
        return visible
    edits[str(page.number)] = dict(crop=crop)
    return box


def _cantus_note(annot):
    if annot.type[0] != pymupdf.PDF_ANNOT_FREE_TEXT:
        return None
    subject = annot.info.get('subject', '')
    if not subject.startswith(NOTE_PREFIX):
        return None
    try:
        details = json.loads(subject[len(NOTE_PREFIX):], object_pairs_hook=_manifest_object)
    except CleanerError:
        # Duplicate fields leave print consent ambiguous. Keep the source intact.
        return {'print': False}
    except (ValueError, RecursionError):
        details = {}
    if not isinstance(details, dict):
        details = {}
    # A private setting in either representation takes precedence.
    details['print'] = details.get('print', True) is True and bool(annot.flags & pymupdf.PDF_ANNOT_IS_PRINT)
    return details


def extract_notes(doc):
    notes = []
    edits = {}
    for page in doc:
        entries = []
        for annot in page.annots() or []:
            details = _cantus_note(annot)
            if details is None:
                continue
            try:
                rect = annot.rect * page.rotation_matrix
                note = dict(id=uuid.uuid4().hex, page=page.number, text=annot.info.get('content', ''),
                            scope=details['scope'], size=details['size'], print=details['print'],
                            rotation=(max(0, annot.rotation) - page.rotation) % 360,
                            rect=_relative_rect(rect, page.rect | rect))
                validate_note(note, len(doc))
            except (ValueError, KeyError, TypeError, CleanerError):
                # Never destroy an annotation that we cannot safely reconstruct.
                continue
            entries.append((annot, rect, note))
        if not entries:
            continue
        box = _recover_note_crop(page, entries, edits)
        for annot, rect, note in entries:
            note['rect'] = _relative_rect(rect, box)
            try:
                validate_note(note, len(doc))
            except CleanerError:
                continue
            notes.append(note)
            page.delete_annot(annot)
    return notes, edits


def asset_path(session, identity):
    if not re.fullmatch('[a-f0-9]{64}', identity):
        raise CleanerError('Invalid asset identity.')
    return Path(session) / f'{identity}.pdf'


def store_asset(session, data, expected=None):
    identity = digest(data)
    if expected is not None and identity != expected:
        raise CleanerError('A saved PDF failed its integrity check.')
    path = asset_path(session, identity)
    if path.is_file() and path.read_bytes() == data:
        return path
    # A cancelled import must never truncate a snapshot already in the project.
    stream = NamedTemporaryFile(dir=session, suffix='.tmp', delete=False)
    temporary = Path(stream.name)
    try:
        with stream:
            stream.write(data)
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)
    return path


def import_pdf(path, session, expected=None, *, snapshot=None):
    doc, data = open_source(path, expected, snapshot=snapshot)
    with doc:
        notes, edits = extract_notes(doc)
        if notes:
            data = doc.tobytes(garbage=3, deflate=True)
        track = imported_track(Path(path), store_asset(session, data), len(doc), notes)
        if edits:
            track['page_edits'] = edits
        return track


def imported_track(source, asset, count, notes):
    return dict(id=uuid.uuid4().hex, title=source.stem, section='', source_name=source.name,
                asset=asset.stem, count=count, pages=list(range(count)), notes=notes)


def _check_assets(model, session, existing_session=None, *, archive=None, collect_labels=False):
    """Validate each distinct PDF once and use those bytes for archiving or label lookup."""
    total, seen, labels = 0, {}, {}
    for track in model['tracks']:
        identity = track['asset']
        if identity not in seen:
            path = asset_path(session, identity)
            if existing_session is not None and not path.is_file():
                path = asset_path(existing_session, identity)
            doc, data = open_source(path, identity)
            with doc:
                total += len(data)
                if total > MAX_FILE_BYTES:
                    raise CleanerError('Embedded PDFs exceed the 100 MB music-set limit.')
                if len(doc) != track['count']:
                    raise CleanerError('PDF page count differs from saved music-set data.')
                if collect_labels:
                    labels[identity] = read_labels(doc, data)
            if archive is not None:
                archive.writestr(f'assets/{identity}.pdf', data)
            seen[identity] = track['count']
        if seen[identity] != track['count']:
            raise CleanerError('Inconsistent page counts for the same PDF asset.')
    return labels


def encode_project(model, session):
    manifest = validate_model(model)
    stream = io.BytesIO()
    with zipfile.ZipFile(stream, 'w', compression=zipfile.ZIP_DEFLATED) as archive:
        archive.writestr('manifest.json', manifest)
        _check_assets(model, session, archive=archive)
    return stream.getvalue()


def _read_project(path):
    return read_limited(path, MAX_FILE_BYTES + 4 * MAX_MANIFEST, 'Music-set archive exceeds the size limit.')


def load_project(path, session):
    data = _read_project(Path(path))
    try:
        model = _decode_project(data, session)
    except (zipfile.BadZipFile, ValueError, RecursionError) as exc:
        raise CleanerError('Invalid or damaged music-set archive.') from exc
    _check_assets(model, session)
    return model, digest(data)


def _manifest_object(pairs):
    # Duplicate keys could silently change the print setting of a private note.
    fields = dict(pairs)
    if len(fields) != len(pairs):
        raise CleanerError('Duplicate field in the music-set manifest.')
    return fields


def _decode_project(data, session):
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        infos = archive.infolist()
        names = {i.filename for i in infos}
        if len(infos) > 301 or len(names) != len(infos):
            raise CleanerError('Invalid or duplicate archive entries.')
        if 'manifest.json' not in names:
            raise CleanerError('Missing music-set manifest.')
        if any(i.flag_bits & 1 for i in infos) or sum(i.file_size for i in infos) > MAX_FILE_BYTES + MAX_MANIFEST:
            raise CleanerError('Encrypted or oversized music-set archive.')
        if archive.getinfo('manifest.json').file_size > MAX_MANIFEST:
            raise CleanerError('Music-set details exceed the size limit.')
        model = json.loads(archive.read('manifest.json'), object_pairs_hook=_manifest_object)
        validate_model(model)
        model['version'] = 2
        expected = {'manifest.json'} | {f'assets/{t["asset"]}.pdf' for t in model['tracks']}
        if names != expected:
            raise CleanerError('Unexpected or missing archive entries.')
        # No extractall: archive paths are never used as filesystem paths.
        for identity in {t['asset'] for t in model['tracks']}:
            pdf = archive.read(f'assets/{identity}.pdf')
            store_asset(session, pdf, identity)
    return model


def _verify_project(destination, expected):
    if destination.is_symlink():
        raise CleanerError('Saving here would replace a symbolic link. Use Save As to create a separate project.')
    message = 'The saved project changed outside the app. Use Save As to keep both versions.'
    try:
        before = destination.lstat()
        actual = digest(_read_project(destination))
        after = destination.lstat()
    except (OSError, CleanerError) as exc:
        raise CleanerError(message) from exc
    if (actual != expected or not os.path.samestat(before, after) or
            before.st_mtime_ns != after.st_mtime_ns or destination.is_symlink()):
        raise CleanerError(message)


def save_project(data, destination, expected, root, *, project_hash=None):
    if expected is None:
        return publish(data, destination, [], root, project_hash=project_hash)
    destination = Path(destination)
    _verify_project(destination, expected)
    with staged_output(data, destination.parent, root, project_hash=project_hash) as commit:
        commit(destination, verify_current=lambda path: _verify_project(path, expected))
    return str(destination)


def _exclude_private_annotations(doc, selected):
    """Older snapshots can contain notes that could not be reconstructed."""
    for index in selected:
        page = doc[index]
        for annot in list(page.annots()):
            details = _cantus_note(annot)
            if details is not None and not details['print']:
                page.delete_annot(annot)


def prepare_track(track, session, private=False, *, pages=None):
    selected = set(track['pages'] if pages is None else pages)
    doc, _ = open_source(asset_path(session, track['asset']), track['asset'])
    try:
        if not private:
            _exclude_private_annotations(doc, selected)
        for note in track['notes']:
            if note['page'] in selected and (private or note['print']):
                add_note(doc[note['page']], note)
        apply_geometry(doc, track, selected)
        return doc
    except Exception:
        doc.close()
        raise


def _export_labels(model, plan, options, source_labels):
    if not options['numbers']:
        sources = ((source_labels[track['asset']], track['pages'], song['start'])
                   for track, song in zip(model['tracks'], plan['songs']))
        return mapped_labels(plan['total'], sources)
    start = options['number_from'] - 1
    labels = []
    if start:
        labels.append(dict(startpage=0, style='/D', firstpagenum=1, prefix=b'PDF '))
    labels.append(dict(startpage=start, style='/D', firstpagenum=options['number_start'], prefix=b''))
    return labels


def export_pdf(model, session, send):
    validate_model(model)
    if not model['tracks']:
        raise CleanerError('Add at least one song.')
    options, plan = export_options(model), layout_plan(model)
    source_labels = _check_assets(model, session, collect_labels=not options['numbers'])
    labels = _export_labels(model, plan, options, source_labels)
    with pymupdf.open() as result:
        add_front_matter(result, model, plan)
        toc, section = [], None
        for index, track in enumerate(model['tracks']):
            offset = plan['songs'][index]['start']
            if track['section'] and track['section'] != section:
                toc.append((1, track['section'], offset + 1, None))
            section = track['section']
            level = 2 if section else 1
            toc.append((level, track['title'] or track['source_name'], offset + 1, None))
            with prepare_track(track, session) as doc:
                toc.extend(mapped_toc(source_bookmarks(doc), track['pages'], offset, level))
                doc.select(track['pages'])
                if plan['songs'][index]['blank']:
                    result.new_page(width=doc[0].rect.width, height=doc[0].rect.height)
                insert_pages(result, doc, 0, len(doc)-1)
                verify_pages(result, [(doc, 0, len(doc)-1)], send, offset=offset)
                if model['kind'] == 'practice':
                    result.set_metadata(doc.metadata)
            send(['progress', 'Preparing songs', index + 1, len(model['tracks'])])
        set_bookmarks(result, toc)
        set_labels(result, labels)
        add_contents_links(result, plan)
        if model['kind'] == 'service':
            result.set_metadata(dict(title=model['title'], creator='Cantus PDF'))
        add_page_numbers(result, options)
        if options['flatten']:
            with pymupdf.open(stream=result.tobytes(), filetype='pdf') as before_doc:
                prepare_comment_icons(result)
                result.bake(annots=True, widgets=False)
                for index, page in enumerate(result):
                    before = before_doc[index].get_pixmap(alpha=False).samples
                    after = page.get_pixmap(alpha=False).samples
                    # Baking FreeText may change edge antialiasing very slightly.
                    if len(after) != len(before) or sum(abs(a-b) for a,b in zip(after,before)) / max(1,len(after)) > .5:
                        raise CleanerError(f'Page {index+1}: print-copy appearance verification failed.')
        if options['image_quality'] != 'Original':
            dpi = 300 if options['image_quality'].startswith('300') else 150
            send(['progress', 'Reducing scan images', 0, 1])
            result.rewrite_images(dpi_threshold=round(dpi*1.25), dpi_target=dpi,
                quality=92 if dpi == 300 else 85, bitonal=False, set_to_gray=False)
        data = result.tobytes(garbage=3, deflate=True)
        if options['optimize']:
            smaller = result.tobytes(garbage=4, deflate=True, deflate_images=True, deflate_fonts=True, use_objstms=1)
            if len(smaller) < len(data):
                data = smaller
        with pymupdf.open(stream=data, filetype='pdf') as check:
            verify_pages(check, [(result, 0, len(result)-1)], send, toc=toc)
            verify_labels(check, data, labels)
            verify_navigation(check, plan, options)
        return data


def image_dimensions(data):
    """Bound PNG/JPEG pixel allocation before handing image bytes to MuPDF."""
    if data.startswith(b'\x89PNG\r\n\x1a\n') and len(data) >= 24 and data[12:16] == b'IHDR':
        return struct.unpack('>II', data[16:24])
    if data.startswith(b'\xff\xd8'):
        offset = 2
        while offset < len(data):
            if data[offset] != 255:
                break
            while offset < len(data) and data[offset] == 255:
                offset += 1
            if offset >= len(data):
                break
            marker = data[offset]; offset += 1
            if marker in (0xd9, 0xda):
                break
            if marker in (0x01, *range(0xd0, 0xd9)):
                continue
            if offset + 2 > len(data):
                break
            length = int.from_bytes(data[offset:offset+2], 'big')
            if length < 2 or offset + length > len(data):
                break
            if marker in (0xc0, 0xc1, 0xc2, 0xc3, 0xc5, 0xc6, 0xc7, 0xc9, 0xca, 0xcb, 0xcd, 0xce, 0xcf) and length >= 7:
                height, width = struct.unpack('>HH', data[offset+3:offset+7])
                return width, height
            offset += length
    raise CleanerError('Invalid PNG or JPEG image.')


def import_image(path, session):
    path = Path(path)
    if path.suffix.lower() not in ('.png', '.jpg', '.jpeg'):
        raise CleanerError('Images must be PNG or JPEG.')
    data = read_limited(path, MAX_FILE_BYTES, 'Image exceeds 100 MB.')
    width, height = image_dimensions(data)
    if width <= 0 or height <= 0 or width * height > 40_000_000:
        raise CleanerError('Invalid image or image exceeds 40 megapixels.')
    with pymupdf.open(stream=data, filetype=path.suffix.lstrip('.')) as image:
        data = image.convert_to_pdf()
    asset = store_asset(session, data)
    doc, _ = open_source(asset, asset.stem)
    with doc:
        return imported_track(path, asset, len(doc), [])


def run_library(options, root, send):
    operation, session = options['operation'], options['session']
    if operation == 'library_import':
        tracks, errors = [], []
        expected = options.get('expected_hash')
        if expected is not None and len(options['paths']) != 1:
            raise CleanerError('A verified transfer requires exactly one PDF.')
        for i, path in enumerate(options['paths']):
            try:
                if expected is None and Path(path).suffix.lower() in ('.png', '.jpg', '.jpeg'):
                    tracks.append(import_image(path, session))
                else:
                    snapshot = import_snapshot(path, options, root, send)
                    tracks.append(import_pdf(path, session, expected, snapshot=snapshot))
            except Exception as exc:
                errors.append(f'{Path(path).name}: {exc}')
            send(['progress', 'Copying PDFs', i + 1, len(options['paths'])])
        if options.get('current_model') is not None:
            candidate = dict(options['current_model'])
            candidate['tracks'] = candidate['tracks'] + tracks
            validate_model(candidate)
            _check_assets(candidate, session, options.get('existing_session'))
        return dict(tracks=tracks, errors=errors, outputs=[])
    if operation == 'library_open':
        model, fingerprint = load_project(options['path'], session)
        return dict(model=model, project_hash=fingerprint, outputs=[])
    if operation == 'library_preview_page':
        path = Path(session) / ('export-original.pdf' if options.get('original') else 'export-preview.pdf')
        with pymupdf.open(path) as doc:
            page = doc[options['page']]
            scale = min(options.get('width', 700)/page.rect.width, options.get('height', 800)/page.rect.height, 4)
            pix = page.get_pixmap(matrix=pymupdf.Matrix(scale, scale), alpha=False)
            return dict(image=base64.b64encode(pix.tobytes('png')).decode(), outputs=[])
    model = options['model']
    if operation in ('library_crop_page', 'library_auto_crop', 'library_thumbnails', 'library_render'):
        validate_model(model)
    if operation in ('library_crop_page', 'library_auto_crop'):
        track = model['tracks'][options['track']]
        # Work in original displayed coordinates, before project crop/rotation.
        original = dict(track, page_edits={})
        pages = [options['page']] if operation == 'library_crop_page' else options['pages']
        with prepare_track(original, session, private=True, pages=pages) as doc:
            if operation == 'library_crop_page':
                page = doc[options['page']]
                scale = min(650/page.rect.width, 650/page.rect.height)
                pix = page.get_pixmap(matrix=pymupdf.Matrix(scale,scale), alpha=False)
                return dict(image=base64.b64encode(pix.tobytes('png')).decode(), outputs=[])
            crops = {}
            for i, index in enumerate(options['pages']):
                page = doc[index]
                scale = min(2, 1500/max(page.rect.width,page.rect.height))
                pix = page.get_pixmap(matrix=pymupdf.Matrix(scale,scale), colorspace=pymupdf.csGRAY, alpha=False)
                samples = pix.samples
                left,top,right,bottom = pix.width,pix.height,-1,-1
                for y in range(pix.height):
                    row = samples[y*pix.stride:y*pix.stride+pix.width]
                    hits = [x for x,value in enumerate(row) if value < 250]
                    if hits:
                        left=min(left,hits[0]);right=max(right,hits[-1]);top=min(top,y);bottom=y
                if right < 0:
                    crop = [0,0,1,1]
                else:
                    pad=max(2,round(12*scale))
                    crop=[max(0,left-pad)/pix.width,max(0,top-pad)/pix.height,
                          min(pix.width,right+pad+1)/pix.width,min(pix.height,bottom+pad+1)/pix.height]
                    if not valid_crop(crop):
                        crop=[0,0,1,1]
                crops[str(index)]=crop
                send(['progress','Finding white margins',i+1,len(options['pages'])])
            return dict(crops=crops, outputs=[])
    if operation == 'library_thumbnails':
        track = model['tracks'][options['track']]
        if options.get('uncropped'):
            track=dict(track,page_edits={key:dict(rotation=edit.get('rotation',0)) for key,edit in track.get('page_edits',{}).items()})
        images = []
        with prepare_track(track, session, private=True, pages=options['pages']) as doc:
            for index in options['pages']:
                page = doc[index]
                scale = min((150 if options.get('uncropped') else 110) / page.rect.width, (200 if options.get('uncropped') else 140) / page.rect.height)
                pix = page.get_pixmap(matrix=pymupdf.Matrix(scale, scale), alpha=False)
                images.append(dict(page=index, image=base64.b64encode(pix.tobytes('png')).decode()))
        return dict(images=images, outputs=[])
    if operation == 'library_preview':
        data = export_pdf(model, session, send)
        folder = Path(options['preview_dir'])
        (folder / 'export-preview.pdf').write_bytes(data)
        original_size = len(data)
        if export_options(model)['image_quality'] != 'Original':
            original = dict(model, export_options=dict(export_options(model), image_quality='Original'))
            baseline = export_pdf(original, session, send)
            (folder / 'export-original.pdf').write_bytes(baseline)
            original_size = len(baseline)
        with pymupdf.open(stream=data, filetype='pdf') as doc:
            return dict(pages=len(doc), size=len(data), original_size=original_size, outputs=[])
    if operation == 'library_render':
        track = model['tracks'][options['track']]
        page_index = options['page']
        with prepare_track(track, session, private=True, pages=[page_index]) as doc:
            page = doc[page_index]
            scale = min(options.get('width', 700) / page.rect.width, options.get('height', 800) / page.rect.height, 2)
            pix = page.get_pixmap(matrix=pymupdf.Matrix(scale, scale), alpha=False)
            return dict(image=base64.b64encode(pix.tobytes('png')).decode(), width=pix.width, height=pix.height, outputs=[])
    if operation == 'library_save':
        data = encode_project(model, session)
        # Cancellation can interrupt publication before report.json is written.
        fingerprint = digest(data)
        path = save_project(data, options['destination'], options.get('expected'), root,
                            project_hash=fingerprint)
        return dict(outputs=[path], project_hash=fingerprint)
    if operation == 'library_export':
        data = export_pdf(model, session, send)
        path = publish(data, options['destination'], [], root)
        return dict(outputs=[path], verified=True)
    raise CleanerError('Unknown music-library operation.')
