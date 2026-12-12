"""Reject mixed-version updates before serving the web application."""
import hashlib
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
VERSION = '0.1.40'


def verify_release(root=ROOT):
    manifest = json.loads((root / 'WEB-RELEASE.json').read_text(encoding='utf-8'))
    if manifest.get('version') != VERSION:
        raise RuntimeError('Versionsmanifest passt nicht zum Startskript.')
    bad = []
    for name, digest in manifest['files'].items():
        p = root / name
        # Hash LF-normalized source files, including Windows CRLF extraction.
        if not p.is_file() or hashlib.sha256(p.read_bytes().replace(b'\r\n', b'\n')).hexdigest() != digest:
            bad.append(name)
    if bad:
        raise RuntimeError('Unvollstaendiges Update: '+', '.join(bad)+'\nKumulatives Update direkt in den App-Ordner entpacken und Dateien ueberschreiben.')
    print('Versionspruefung '+VERSION+' erfolgreich.', flush=True)


if __name__ == '__main__':
    verify_release()
