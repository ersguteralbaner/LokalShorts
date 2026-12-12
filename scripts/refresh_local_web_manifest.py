"""Refresh version checksums after intentional edits in a local checkout."""
import hashlib
import json

from scripts.check_web_release import ROOT, VERSION, verify_release


def main():
    path = ROOT / "WEB-RELEASE.json"
    manifest = json.loads(path.read_text(encoding="utf-8"))
    if manifest.get("version") != VERSION:
        raise SystemExit("Das Manifest und das Startskript verwenden unterschiedliche Versionen.")

    frontend = ROOT / "ui" / "webdist"
    if not (frontend / "index.html").is_file():
        raise SystemExit("Das gebaute Web-Frontend fehlt. Zuerst npm.cmd run build:web ausführen.")
    names = {name for name in manifest["files"] if not name.startswith("ui/webdist/")}
    names.update(p.relative_to(ROOT).as_posix() for p in frontend.rglob("*") if p.is_file())
    hashes = {}
    for name in sorted(names):
        source = (ROOT / name).resolve()
        if ROOT not in source.parents or not source.is_file():
            raise SystemExit(f"Geprüfte Datei fehlt oder liegt außerhalb des App-Ordners: {name}")
        hashes[name] = hashlib.sha256(source.read_bytes().replace(b"\r\n", b"\n")).hexdigest()

    temporary = path.with_suffix(".json.tmp")
    temporary.write_text(json.dumps({**manifest, "files": hashes}, indent=2, ensure_ascii=False) + "\n",
                         encoding="utf-8", newline="\n")
    temporary.replace(path)
    verify_release()


if __name__ == "__main__":
    main()
