"""Page-tool worker client, sharing the proven macOS spawn/lifecycle path."""
import json
import re
from pathlib import Path

from .assembly import remove_staging
from .jobs import CleaningJob


class AssemblyJob(CleaningJob):
    def __init__(self, options, timeout=300):
        self.outputs = []
        self.saved_project = None
        super().__init__(b'', '', '', False, timeout, request_options=options)

    def read_result(self):
        return json.loads((self.folder / 'report.json').read_bytes())

    def finalize_outputs(self):
        receipt = self.folder / 'saved.jsonl'
        try:
            with receipt.open('rb') as records:
                for line in records:
                    try:
                        path = json.loads(line)
                    except ValueError:
                        continue  # A killed worker may leave an incomplete final receipt.
                    if isinstance(path, str) and path not in self.outputs:
                        self.outputs.append(path)
        except OSError:
            pass  # The first publication may not have produced a receipt yet.
        pending = self.folder / 'publishing.json'
        if pending.exists():
            try:
                info = json.loads(pending.read_text())
                dest = Path(info['path'])
                stat = dest.lstat()
                if ([stat.st_dev, stat.st_ino] == info['inode']
                        and stat.st_size == info.get('size', stat.st_size)
                        and stat.st_mtime_ns == info.get('modified', stat.st_mtime_ns)):
                    if str(dest) not in self.outputs:
                        self.outputs.append(str(dest))
                    # Only trust the worker's fingerprint for its own published file.
                    fingerprint = info.get('project_hash')
                    if (isinstance(fingerprint, str) and re.fullmatch('[a-f0-9]{64}', fingerprint)
                            and 'size' in info and 'modified' in info):
                        self.saved_project = str(dest), fingerprint
            except (ValueError, KeyError, TypeError, OSError):
                pass

        marker = self.folder / 'staging.json'
        if marker.exists():
            try:
                remove_staging(self.folder, json.loads(marker.read_text()))
            except (OSError, ValueError, KeyError, TypeError):
                pass
