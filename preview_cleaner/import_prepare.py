"""Consent-bound Prepare copies for desktop PDF imports, in the worker only."""
from pathlib import Path
from tempfile import NamedTemporaryFile

import pymupdf

from .core import CleanerError, clean, encrypted, read_pdf, sha256


def protected_inputs(options, send):
    """Ask once for the selected PDFs before changing any workspace."""
    pending = {}
    paths = list(dict.fromkeys(options['paths']))
    for i, path in enumerate(paths, 1):
        if Path(path).suffix.lower() in ('.png', '.jpg', '.jpeg'):
            continue
        send(['progress', 'Checking PDF security', i, len(paths)])
        try:
            data = read_pdf(path)
            with pymupdf.open(stream=data, filetype='pdf') as doc:
                if doc.is_pdf and encrypted(doc):
                    pending[path] = dict(hash=sha256(data), needs_password=bool(doc.needs_pass))
        except (OSError, RuntimeError, ValueError, CleanerError):
            # Leave unreadable files to the normal per-file error reporting.
            continue
    return pending


def checked_bytes(path, expected):
    data = read_pdf(path)
    if expected is not None and sha256(data) != expected:
        raise CleanerError('Source changed. Remove it and add it again before exporting.')
    return data


def import_snapshot(path, options, root, send):
    """Keep only the verified copy and hashes. Never put credentials in a row."""
    if options.get('snapshot'):
        return options['snapshot']  # Verified transfer from a page tool to Notes.
    approval = options.get('approvals', {}).get(path)
    if approval is None:
        return None
    data = checked_bytes(path, approval['hash'])
    if options.get('expected_hash') not in (None, approval['hash']):
        raise CleanerError('Source changed. Add it again before preparing.')
    result = clean(data, password=approval['password'], remove_overlays=False, for_import=True,
                   progress=lambda phase, done, total: send(['progress', 'Prepare · ' + phase, done, total]))
    # Music adopts its own immutable asset before the worker directory goes away.
    # Page tools retain a private copy until the row is removed or the tool closes.
    with NamedTemporaryFile(dir=options.get('snapshot_dir', root), suffix='.pdf', delete=False) as file:
        file.write(result.pdf_bytes)
    return dict(path=file.name, hash=result.report['output_sha256'], source_hash=approval['hash'])
