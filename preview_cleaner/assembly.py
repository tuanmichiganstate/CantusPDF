"""Loss-conscious assembly of verified PDF sources and approved working copies."""
from __future__ import annotations

import base64
from collections import Counter, defaultdict, deque
from contextlib import contextmanager
import io
import json
import os
from pathlib import Path
import re

import pymupdf
from pypdf import PdfReader
from pypdf.generic import ByteStringObject, TextStringObject

from .core import CleanerError, MAX_FILE_BYTES, MAX_PAGES, _signed, encrypted, sha256 as digest
from .import_prepare import checked_bytes, import_snapshot
from .pdf_layout import at_origin, origin_view


def _empty_acroform(data):
    """Some PDF writers leave an empty field list even on ordinary pages."""
    with PdfReader(io.BytesIO(data)) as reader:
        form = reader.trailer['/Root']['/AcroForm']
        # Default appearance and resources alone do not create fields.
        # XFA can carry data without fields. Check page widgets separately.
        return (isinstance(form, dict)
                and form.keys() <= {'/Fields', '/DA', '/DR'}
                and '/Fields' in form and form['/Fields'] == []
                and ('/DA' not in form or isinstance(form['/DA'], (TextStringObject, ByteStringObject)))
                and ('/DR' not in form or isinstance(form['/DR'], dict)))


def open_source(path, expected=None, *, snapshot=None):
    if snapshot:
        if expected is not None and expected != snapshot['source_hash']:
            raise CleanerError('Source changed. Add it again before exporting.')
        checked_bytes(path, snapshot['source_hash'])
        path, expected = snapshot['path'], snapshot['hash']
    data = checked_bytes(path, expected)
    doc = pymupdf.open(stream=data, filetype='pdf')
    try:
        if not doc.is_pdf:
            raise CleanerError("Not a PDF document.")
        if encrypted(doc):
            raise CleanerError("Encrypted PDFs are not supported by Join / Split.")
        if not 0 < len(doc) <= MAX_PAGES:
            raise CleanerError(f"Accepts 1–{MAX_PAGES} pages per source.")
        if _signed(doc):
            raise CleanerError("PDFs with signatures or signature fields are not supported.")
        catalog = doc.pdf_catalog()
        if doc.xref_get_key(catalog, 'AcroForm')[0] != 'null' and not _empty_acroform(data):
            raise CleanerError("Interactive forms are not supported by Join / Split.")
        unsupported = [('OCProperties', 'layers'), ('StructTreeRoot', 'tagged content'),
                       ('Collection', 'portfolios'),
                       ('AF', 'associated files'), ('Names/JavaScript', 'document scripts')]
        for key, label in unsupported:
            if doc.xref_get_key(catalog, key)[0] != 'null':
                raise CleanerError(f"This PDF contains {label}; Join / Split cannot preserve these yet.")
        if doc.embfile_count() or doc.xref_get_key(catalog, 'Names/EmbeddedFiles')[0] != 'null':
            raise CleanerError("PDF attachments are not supported by Join / Split.")
        for page in doc:
            if page.first_widget:
                raise CleanerError("Interactive forms are not supported.")
            if any(a.type[0] == pymupdf.PDF_ANNOT_FILE_ATTACHMENT for a in (page.annots() or [])):
                raise CleanerError("Page attachments are not supported.")
            if any(link['kind'] == pymupdf.LINK_NAMED for link in page.get_links()):
                raise CleanerError("Named actions are not supported by Join / Split.")
        return doc, data
    except Exception:
        doc.close()
        raise


def thumbnail(page):
    scale = min(220 / page.rect.width, 260 / page.rect.height)
    return base64.b64encode(page.get_pixmap(matrix=pymupdf.Matrix(scale, scale), alpha=False).tobytes('png')).decode()


def inspect(path, *, snapshot=None):
    with_source, data = open_source(path, snapshot=snapshot)
    with with_source as doc:
        row = dict(path=str(Path(path).resolve()), hash=digest(data), bytes=len(data),
                   pages=len(doc), thumbnail=thumbnail(doc[0]))
        if snapshot:
            row.update(hash=snapshot['source_hash'], snapshot=snapshot)
        return row


def split_ranges(pages, mode, value=''):
    """Return inclusive zero-based ranges; reject overlaps rather than duplicate pages."""
    if mode == 'Every page':
        return [(p, p) for p in range(pages)]
    if mode == 'Every N pages':
        if not re.fullmatch(r'[0-9]+', str(value).strip()) or int(value) < 1:
            raise ValueError('Enter a positive number of pages per part.')
        n = int(value)
        return [(p, min(p + n - 1, pages - 1)) for p in range(0, pages, n)]
    if mode != 'Custom ranges':
        raise ValueError('Unknown split mode.')
    ranges, seen = [], set()
    for group in str(value).split(';'):
        match = re.fullmatch(r'\s*([0-9]+)\s*(?:[-–]\s*([0-9]+)\s*)?', group)
        if not match:
            raise ValueError('Use ranges separated by ; — for example 1–3; 4–8; 10.')
        first, last = int(match[1]), int(match[2] or match[1])
        if not 1 <= first <= last <= pages:
            raise ValueError(f'Each range must be ascending and within pages 1–{pages}.')
        selected = set(range(first, last + 1))
        if seen & selected:
            raise ValueError('A page cannot appear in more than one part.')
        seen |= selected
        ranges.append((first - 1, last - 1))
    return ranges


def part_name(path, index, first, last):
    return f'{Path(path).stem}_part-{index + 1:03d}_p{first + 1:03d}-{last + 1:03d}.pdf'


def source_bookmarks(doc):
    return [(level, title, page, _destination_view(doc, item) if page > 0 else None)
            for level, title, page, item in doc.get_toc(False)]


def mapped_toc(bookmarks, pages, offset=0, level_offset=0):
    """Keep each bookmark under its nearest surviving ancestor."""
    targets = {page + 1: index for index, page in enumerate(pages, offset + 1)}
    result = []
    ancestors = []
    for level, title, page, view in bookmarks:
        while ancestors and ancestors[-1] >= level:
            ancestors.pop()
        if page in targets:
            ancestors.append(level)
            result.append((level_offset + len(ancestors), title, targets[page], view))
    return result


def _destination_view(doc, item):
    """Keep explicit local view parameters. get_links() alone can lose zoom and nulls."""
    xref = item.get('xref')
    if not xref:
        return None
    kind, value = doc.xref_get_key(xref, 'A/D')
    if kind == 'null':
        kind, value = doc.xref_get_key(xref, 'Dest')
    if kind == 'xref':
        value = doc.xref_object(int(value.split()[0])).strip()
    elif kind != 'array':
        return None
    match = re.fullmatch(r'\[\s*\d+\s+\d+\s+R\s*/([A-Za-z]+)(.*?)\]', value, re.DOTALL)
    if not match:
        return None
    mode, args = match[1], match[2].split()
    counts = {'XYZ': 3, 'Fit': 0, 'FitH': 1, 'FitV': 1, 'FitR': 4,
              'FitB': 0, 'FitBH': 1, 'FitBV': 1}
    if counts.get(mode) != len(args) or any(
            not re.fullmatch(r'null|[+-]?(?:\d+\.?\d*|\.\d+)', arg) for arg in args):
        raise CleanerError('Unsupported PDF destination view.')
    return ' '.join(['/' + mode, *args])


def _set_view(doc, item, target, view):
    if view is not None:
        doc.xref_set_key(item['xref'], 'A/D', f'[{doc[target].xref} 0 R {view}]')


def set_bookmarks(doc, toc):
    """Use the visible origin only for entries without an explicit source view."""
    if not toc:
        return
    doc.set_toc([list(row[:3]) for row in toc])
    for (_, _, page, view), saved in zip(toc, doc.get_toc(False)):
        _set_view(doc, saved[3], page - 1, view or origin_view(doc[page - 1]))


def _verify_bookmarks(doc, toc):
    saved = doc.get_toc(False)
    if len(saved) != len(toc):
        raise CleanerError('Output bookmark verification failed.')
    for expected, actual in zip(toc, saved):
        if tuple(actual[:3]) != expected[:3]:
            raise CleanerError('Output bookmark verification failed.')
        view, item = expected[3], actual[3]
        if view is None:
            valid = at_origin(item) and not item.get('zoom')
        else:
            valid = _destination_view(doc, item) == view
        if not valid:
            raise CleanerError('Output bookmark position verification failed.')


def _bounds(link):
    return tuple(round(value, 2) for value in link['from'])


def _copy_page_groups(result, source, first, last, offset):
    """insert_pdf omits /Group, which can change the page's blending color space."""
    src = pymupdf.mupdf.pdf_document_from_fz_document(source.this)
    dst = pymupdf.mupdf.pdf_document_from_fz_document(result.this)
    # Copy nested references into the destination, sharing profiles across pages.
    graft = dst.pdf_new_graft_map()
    for index in range(first, last + 1):
        group = src.pdf_lookup_page_obj(index).pdf_dict_gets('Group')
        if not group.pdf_is_null():
            page = dst.pdf_lookup_page_obj(offset + index - first)
            page.pdf_dict_puts('Group', graft.pdf_graft_mapped_object(group))


def insert_pages(result, source, first, last):
    """Copy pages, remapping local destinations without changing their view."""
    offset = len(result)
    result.insert_pdf(source, from_page=first, to_page=last, links=True, annots=True)
    _copy_page_groups(result, source, first, last, offset)
    for index in range(first, last + 1):
        views = defaultdict(deque)
        for link in source[index].get_links():
            if link['kind'] == pymupdf.LINK_GOTO and first <= link['page'] <= last:
                target = offset + link['page'] - first
                views[_bounds(link), target].append(_destination_view(source, link))
        if not views:
            continue
        for link in result[offset + index - first].get_links():
            if link['kind'] != pymupdf.LINK_GOTO:
                continue
            pending = views.get((_bounds(link), link['page']))
            if pending:
                _set_view(result, link, link['page'], pending.popleft())


def _page_links(page, targets=None):
    links = Counter()
    for link in page.get_links():
        kind = link['kind']
        if kind == pymupdf.LINK_GOTO:
            destination = link['page']
            if targets is not None:
                if destination not in targets:
                    continue  # Split excludes destinations outside the current part.
                destination = targets[destination]
            destination = (destination, _destination_view(page.parent, link))
        elif kind == pymupdf.LINK_URI:
            destination = link['uri']
        else:
            continue
        links[kind, _bounds(link), destination] += 1
    return links


def verify_pages(output, sources, send, *, offset=0, toc=None):
    """Compare the appended pages with their sources, including links invisible in a render."""
    mappings = []
    for doc, first, last in sources:
        pages = range(first, last + 1)
        targets = {p: i for i, p in enumerate(pages, offset + len(mappings))}
        mappings.extend((doc, p, targets) for p in pages)
    if len(output) != offset + len(mappings) or output.metadata.get('encryption'):
        raise CleanerError('Output structure verification failed.')
    if toc is not None:
        _verify_bookmarks(output, toc)
    for i, (doc, p, targets) in enumerate(mappings, offset):
        before, after = doc[p], output[i]
        if (before.mediabox != after.mediabox or before.cropbox != after.cropbox or
                before.rotation != after.rotation or before.get_text('words') != after.get_text('words')):
            raise CleanerError(f'Page {i + 1}: content or geometry verification failed.')
        if before.get_pixmap(alpha=False).digest != after.get_pixmap(alpha=False).digest:
            raise CleanerError(f'Page {i + 1}: visual verification failed.')
        if _page_links(before, targets) != _page_links(after):
            raise CleanerError(f'Page {i + 1}: link verification failed.')
        send(['progress', 'Verifying pages', i + 1 - offset, len(mappings)])


def remove_staging(root, info):
    """Never unlink a path based on its name alone."""
    path = Path(info['path'])
    if path.name != f'.{root.name}.pdf.tmp':
        return
    try:
        stat = path.lstat()
        if [stat.st_dev, stat.st_ino] == info['inode']:
            path.unlink()
    except FileNotFoundError:
        pass


def _check_output(path, created, size, label, *, modified=None):
    message = f'The {label} file changed while saving. Check the destination folder.'
    try:
        current = path.lstat()
    except OSError as exc:
        raise CleanerError(message) from exc
    if (not os.path.samestat(created, current) or current.st_size != size or
            (modified is not None and current.st_mtime_ns != modified)):
        raise CleanerError(message)
    return current.st_mtime_ns


def _verify_staging(path, created, data, modified):
    # Check the bytes in bounded chunks, including edits that kept the same size.
    _check_output(path, created, len(data), 'temporary', modified=modified)
    expected = memoryview(data)
    chunk = 1024 * 1024
    with path.open('rb') as stream:
        for offset in range(0, len(data), chunk):
            if stream.read(chunk) != expected[offset:offset + chunk]:
                raise CleanerError('The temporary file changed while saving. Try again.')


@contextmanager
def staged_output(data, directory, root, *, project_hash=None):
    """Yield a commit function bound to the file we created and verified."""
    staging = directory / f'.{root.name}.pdf.tmp'
    marker = root / 'staging.json'
    info = None
    try:
        with staging.open('xb') as stream:
            stat = os.fstat(stream.fileno())
            info = dict(path=str(staging), inode=[stat.st_dev, stat.st_ino])
            marker.write_text(json.dumps(info))
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        modified = _check_output(staging, stat, len(data), 'temporary')

        def commit(destination, *, verify_current=None):
            # A stopped worker can leave this marker as the only record of the output.
            pending = dict(path=str(destination), inode=info['inode'], size=len(data), modified=modified)
            if project_hash is not None:
                pending['project_hash'] = project_hash
            (root / 'publishing.json').write_text(json.dumps(pending))
            _verify_staging(staging, stat, data, modified)
            if verify_current is not None:
                verify_current(destination)
            _check_output(staging, stat, len(data), 'temporary', modified=modified)
            if verify_current is None:
                os.link(staging, destination)
            else:
                os.replace(staging, destination)
            _check_output(destination, stat, len(data), 'output', modified=modified)

        yield commit
    finally:
        if info is not None:
            remove_staging(root, info)
            marker.unlink(missing_ok=True)


def publish(data, desired, sources, root, *, project_hash=None):
    """Atomic no-overwrite publication; cancellation removes only our staging file."""
    desired = Path(desired)
    if not desired.parent.is_dir():
        raise CleanerError('Output folder no longer exists.')
    forbidden = {Path(p).resolve() for p in sources}
    with staged_output(data, desired.parent, root, project_hash=project_hash) as commit:
        number = 1
        while True:
            suffix = '' if number == 1 else f' ({number})'
            dest = desired.with_name(desired.stem + suffix + desired.suffix)
            if dest.is_symlink() or dest.exists() or dest.resolve() in forbidden:
                number += 1
                continue
            try:
                commit(dest)
                break
            except FileExistsError:
                number += 1
        with (root / 'saved.jsonl').open('a') as receipts:
            receipts.write(json.dumps(str(dest)) + '\n')
            receipts.flush()
        return str(dest)


def read_labels(doc, data):
    """Read the number tree without converting literal or Unicode prefixes to display strings."""
    if doc.xref_get_key(doc.pdf_catalog(), 'PageLabels')[0] == 'null':
        return []
    with PdfReader(io.BytesIO(data)) as reader:
        return _label_tree(reader.trailer['/Root']['/PageLabels'], len(doc))


def _label_tree(root, pages):
    rules = {}
    pending = [root]
    seen = set()
    while pending:
        node = pending.pop().get_object()
        if id(node) in seen or len(seen) >= 2 * MAX_PAGES:
            raise CleanerError('Invalid page label tree.')
        seen.add(id(node))
        if '/Kids' in node:
            pending.extend(node['/Kids'])
        entries = node['/Nums'] if '/Nums' in node else []
        if len(entries) % 2 or len(entries) > 2 * pages:
            raise CleanerError('Invalid page label rules.')
        for i in range(0, len(entries), 2):
            start, rule = entries[i], entries[i+1].get_object()
            style = str(rule['/S']) if '/S' in rule else ''
            number = rule['/St'] if '/St' in rule else 1
            if (not isinstance(start, int) or not 0 <= start < pages or start in rules or
                    style not in ('', '/D', '/R', '/r', '/A', '/a') or not isinstance(number, int) or number < 1):
                raise CleanerError('Invalid page label range.')
            prefix = rule['/P'] if '/P' in rule else b''
            if isinstance(prefix, (TextStringObject, ByteStringObject)):
                prefix = prefix.original_bytes
            if not isinstance(prefix, bytes):
                raise CleanerError('Invalid page label prefix.')
            rules[int(start)] = dict(startpage=int(start), style=style, firstpagenum=int(number), prefix=prefix)
    return [rules[key] for key in sorted(rules)]


def set_labels(doc, labels):
    if not labels:
        return
    # Hex strings preserve the source encoding and escape PDF delimiters.
    entries = []
    for rule in labels:
        prefix = rule['prefix']
        style = rule['style']
        parts = f'/P <{prefix.hex()}>' if prefix else ''
        if style:
            parts += f'/S {style}'
        if rule['firstpagenum'] != 1:
            parts += f"/St {rule['firstpagenum']}"
        entries.append(f"{rule['startpage']} <<{parts}>>")
    doc.xref_set_key(doc.pdf_catalog(), 'PageLabels', '<</Nums [' + ' '.join(entries) + ']>>')


def verify_labels(doc, data, expected):
    if read_labels(doc, data) != expected:
        raise CleanerError('Output page label verification failed.')


def mapped_labels(total, sources):
    """Keep contiguous source ranges. Unlabelled gaps use physical output numbers."""
    assigned = [None] * total
    for rules, pages, offset in sources:
        if not rules:
            continue
        for index, page in enumerate(pages, offset):
            rule = next((r for r in reversed(rules) if r['startpage'] <= page), None)
            if rule is not None:
                assigned[index] = (rule, page)
    if not any(assigned):
        return []
    labels = []
    for index, entry in enumerate(assigned):
        previous = assigned[index - 1] if index else None
        if entry is None:
            if not index or previous is not None:
                labels.append(dict(startpage=index, style='/D', firstpagenum=index + 1, prefix=b''))
            continue
        rule, page = entry
        if previous and previous[0] is rule and (not rule['style'] or previous[1] + 1 == page):
            continue
        number = rule['firstpagenum']
        if rule['style']:
            number += page - rule['startpage']
        labels.append(dict(rule, startpage=index, firstpagenum=number))
    return labels


def run_request(options, root, send):
    operation = options['operation']
    rows = options.get('sources', [])
    if operation == 'inspect':
        for index, path in enumerate(options['paths']):
            try:
                info = inspect(path, snapshot=import_snapshot(path, options, root, send))
            except Exception as exc:
                info = dict(path=path, error=str(exc))
            send(['inspected', info])
            send(['progress', 'Reading PDFs', index + 1, len(options['paths'])])
        return {'outputs': []}
    docs, sources, label_rules = [], [], []
    total_bytes = 0
    try:
        for row in rows:
            doc, data = open_source(row['path'], row['hash'], snapshot=row.get('snapshot'))
            docs.append(doc)
            total_bytes += len(data)
            if operation == 'join' and (total_bytes > MAX_FILE_BYTES or sum(len(d) for d in docs) > MAX_PAGES):
                raise CleanerError('Join accepts a combined maximum of 300 pages / 100 MB.')
            sources.append(row['path'])
            label_rules.append(read_labels(doc, data))
        if operation == 'join':
            if len(docs) < 2:
                raise CleanerError('Choose at least two PDFs.')
            parts = [([(doc, 0, len(doc) - 1) for doc in docs], options['destination'])]
        elif operation == 'split':
            if len(docs) != 1:
                raise CleanerError('Split accepts one PDF.')
            ranges = split_ranges(len(docs[0]), options['mode'], options.get('value', ''))
            parts = [([(docs[0], first, last)], str(Path(options['destination']) / part_name(sources[0], i, first, last)))
                     for i, (first, last) in enumerate(ranges)]
        else:
            raise CleanerError('Unknown page assembly operation.')
        outlines = [source_bookmarks(doc) for doc in docs]
        outputs = []
        for index, (mapping, destination) in enumerate(parts):
            with pymupdf.open() as result:
                toc, label_sources = [], []
                page_count = sum(last - first + 1 for _, first, last in mapping)
                for source_index, (doc, first, last) in enumerate(mapping):
                    offset = len(result)
                    insert_pages(result, doc, first, last)
                    if operation == 'join':
                        toc.append((1, Path(sources[source_index]).name, offset + 1, None))
                    pages = range(first, last + 1)
                    toc.extend(mapped_toc(outlines[source_index], pages, offset,
                                          1 if operation == 'join' else 0))
                    label_sources.append((label_rules[source_index], pages, offset))
                    send(['progress', 'Copying pages', len(result), page_count])
                set_bookmarks(result, toc)
                labels = mapped_labels(page_count, label_sources)
                set_labels(result, labels)
                metadata = dict(docs[0].metadata)
                if operation == 'join':
                    metadata['title'] = Path(destination).stem
                result.set_metadata(metadata)
                data = result.tobytes(garbage=3, deflate=True)
            with pymupdf.open(stream=data, filetype='pdf') as check:
                verify_pages(check, mapping, send, toc=toc)
                verify_labels(check, data, labels)
            path = publish(data, destination, sources, root)
            outputs.append(path)
            send(['saved', path])
            send(['progress', 'Saving parts', index + 1, len(parts)])
        return dict(operation=operation, sources=sources, outputs=outputs, verified=True)
    finally:
        for doc in docs:
            doc.close()
