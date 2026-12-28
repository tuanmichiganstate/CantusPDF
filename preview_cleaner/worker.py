"""Headless worker entry point. Never initialize a graphical UI in this process."""
import json
import os
from pathlib import Path


def run(folder):
    root = Path(folder)
    with (root / 'events.jsonl').open('a', encoding='utf-8') as events:
        def send(message):
            events.write(json.dumps(message) + '\n')
            events.flush()
        try:
            # fd 0 also works in a windowed PyInstaller executable (sys.stdin is None).
            with os.fdopen(0, 'r', encoding='utf-8') as request:
                options = json.load(request)
            from .core import clean, json_bytes, read_pdf
            operation = options.get('operation', '')
            pending = None
            if operation in ('inspect', 'library_import') and options.get('check_encryption'):
                from .import_prepare import protected_inputs
                pending = protected_inputs(options, send)
            if pending:
                report = dict(prepare_required=pending, outputs=[])
            elif operation.startswith('library_'):
                from .music_library import run_library
                report = run_library(options, root, send)
            elif operation in ('inspect', 'join', 'split'):
                from .assembly import run_request
                report = run_request(options, root, send)
            else:
                result = clean(read_pdf(root / 'input.pdf'), options['target'], options['password'],
                               remove_overlays=options['remove_overlays'],
                               progress=lambda phase, done, total: send(['progress', phase, done, total]))
                (root / 'output.pdf').write_bytes(result.pdf_bytes)
                report = result.report
            (root / 'report.json').write_bytes(json_bytes(report))
            send(['done'])
            return 0
        except Exception as exc:
            send(['error', str(exc)])
            return 1


if __name__ == '__main__':
    import sys
    raise SystemExit(run(sys.argv[1]))
