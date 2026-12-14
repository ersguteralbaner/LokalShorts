from fastapi import HTTPException, Request
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field
from starlette.concurrency import run_in_threadpool
import json
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
from uuid import uuid4
import requests

from core import secrets
from core.binaries import ffmpeg
from core.models import Segment
from video_editor import cutscenes

VIDEO_FORMATS = {".mp4", ".mov", ".m4v", ".webm", ".mkv", ".avi", ".mpeg", ".mpg"}
MAX_UPLOAD = 250 * 1024 * 1024


def _convert_upload(source, output):
    result = subprocess.run([
        ffmpeg(), "-v", "error", "-y", "-protocol_whitelist", "file,pipe",
        "-format_whitelist", "mov,matroska,webm,avi,mpeg",
        "-i", str(source), "-map", "0:V:0", "-an", "-map_metadata", "-1",
        "-vf", "scale='min(iw,1920)':'min(ih,1920)':force_original_aspect_ratio=decrease:force_divisible_by=2,setsar=1",
        "-c:v", "libx264", "-preset", "veryfast", "-pix_fmt", "yuv420p",
        "-movflags", "+faststart", str(output),
    ], capture_output=True, timeout=180)
    if result.returncode or not output.is_file() or not output.stat().st_size:
        raise ValueError("Keine lesbare Videospur.")


class KeyIn(BaseModel):
    key: str = Field(max_length=250)


class FavoriteIn(BaseModel):
    id: str
    keyword: str = Field(max_length=2000)
    query: str = Field(default="", max_length=100)


def install(app, data_dir, db, config):
    @app.get("/cutscenes/favorites")
    def favorites():
        return cutscenes.favorites(data_dir)

    @app.post("/cutscenes/favorites")
    def save_favorite(body: FavoriteIn):
        keywords = cutscenes.split_keywords(body.keyword)
        if not keywords:
            raise HTTPException(422, "Bitte ein Stichwort eintragen.")
        try:
            cutscenes.save_favorite(data_dir, body.id, keywords, body.query)
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
        return cutscenes.favorites(data_dir)

    @app.get("/cutscenes/provider")
    def provider():
        return {"configured":bool(cutscenes.api_key(data_dir))}

    @app.post("/cutscenes/provider")
    def configure(body:KeyIn):
        key = body.key.strip()
        if key and (not key.isascii() or any(c.isspace() for c in key)):
            raise HTTPException(400,"Ungültiger Pixabay-Schlüssel.")
        if key:
            secrets.save(data_dir,"pixabay",{"key":key})
        else:
            secrets.wipe(data_dir,"pixabay")
        return provider()

    @app.get("/cutscenes/search")
    def stock(query:str, kind:str="video", landscape:bool=False):
        try:
            return cutscenes.search(data_dir,query,kind,landscape)
        except ValueError as exc:
            raise HTTPException(400,str(exc)) from exc
        except (OSError, requests.RequestException) as exc:
            raise HTTPException(502,"Pixabay konnte nicht erreicht werden.") from exc

    @app.post("/cutscenes/assets/{asset}")
    def import_asset(asset:str):
        try:
            return cutscenes.download(data_dir,asset)
        except ValueError as exc:
            raise HTTPException(400,str(exc)) from exc
        except (OSError, requests.RequestException) as exc:
            raise HTTPException(502,"Stock-Medium konnte nicht geladen werden.") from exc

    @app.get("/cutscenes/uploads")
    def uploads():
        folder = data_dir / "stock-cutscenes"
        found = []
        for path in folder.glob("video-local-*.mp4"):
            try:
                item = json.loads(path.with_suffix(".json").read_text(encoding="utf-8"))
                found.append((path.stat().st_mtime, cutscenes.public(item)))
            except (OSError, ValueError, KeyError):
                continue
        return [item for _, item in sorted(found, key=lambda pair: pair[0], reverse=True)]

    @app.post("/cutscenes/uploads")
    async def upload(request: Request, name: str):
        name = Path(name).name
        extension = Path(name).suffix.lower()
        if extension not in VIDEO_FORMATS:
            raise HTTPException(415, "Bitte MP4, MOV, M4V, WebM, MKV, AVI oder MPEG auswählen.")
        asset = f"video-local-{uuid4().hex}"
        path = cutscenes.path_for(data_dir, asset)
        path.parent.mkdir(parents=True, exist_ok=True)
        item = {"id":asset, "thumb":None, "author":Path(name).stem[:160], "page":""}
        with TemporaryDirectory(dir=path.parent) as temp:
            source = Path(temp) / ("upload" + extension)
            output = Path(temp) / "ready.mp4"
            size = 0
            with source.open("wb") as file:
                async for block in request.stream():
                    size += len(block)
                    if size > MAX_UPLOAD:
                        raise HTTPException(413, "Die Videodatei ist größer als 250 MB.")
                    file.write(block)
            try:
                await run_in_threadpool(_convert_upload, source, output)
            except (ValueError, subprocess.TimeoutExpired) as exc:
                raise HTTPException(422, "Die Videodatei konnte nicht verarbeitet werden.") from exc
            cutscenes._atomic_json(path.with_suffix(".json"), item)
            output.replace(path)
        return cutscenes.public(item)

    @app.get("/cutscenes/assets/{asset}")
    def asset_info(asset:str):
        try:
            meta = cutscenes.path_for(data_dir,asset).with_suffix(".json")
            return cutscenes.public(json.loads(meta.read_text(encoding="utf-8")))
        except (OSError,ValueError,KeyError) as exc:
            raise HTTPException(404,"Stock-Medium nicht gefunden.") from exc

    @app.get("/cutscenes/assets/{asset}/media")
    @app.get("/cutscenes/assets/{asset}/preview")
    def asset_media(request: Request, asset:str):
        try:
            path = cutscenes.path_for(data_dir,asset)
        except ValueError as exc:
            raise HTTPException(404,"Stock-Medium nicht gefunden.") from exc
        if not path.is_file():
            if not request.url.path.endswith("/preview"):
                raise HTTPException(404,"Stock-Medium nicht gefunden.")
            import_asset(asset)
        return FileResponse(path)

    @app.get("/cutscenes/assets/{asset}/thumbnail")
    def thumbnail(asset:str):
        from fastapi.responses import Response
        try:
            meta = cutscenes.path_for(data_dir,asset).with_suffix(".json")
            url = json.loads(meta.read_text(encoding="utf-8")).get("thumb")
            if not cutscenes._cdn(url):
                raise ValueError()
            with requests.get(url,timeout=(4,8),stream=True,allow_redirects=False) as reply:
                body = reply.raw.read(2*1024*1024+1)
                mime = reply.headers.get("content-type","").split(";")[0]
                if reply.status_code!=200 or len(body)>2*1024*1024 or mime not in ("image/jpeg","image/png","image/webp"):
                    raise ValueError()
            return Response(body,media_type=mime,headers={"Cache-Control":"private, max-age=86400"})
        except (OSError,ValueError,requests.RequestException) as exc:
            raise HTTPException(404,"Vorschaubild nicht verfügbar.") from exc

    @app.post("/clips/{clip_id}/cutscenes/suggestions")
    def suggest(clip_id:int):
        from core.paths import safe_name
        from core.pipeline import _with_usable_model
        from llm.registry import create_backend
        from llm.providers.base import LLMError

        conn = db()
        try:
            row = conn.get_clip(clip_id)
        finally:
            conn.close()
        if row is None or not safe_name(row["video_id"]):
            raise HTTPException(404,"Clip nicht gefunden.")
        transcript = data_dir/"transcripts"/f"{row['video_id']}.json"
        if not transcript.is_file():
            return []
        segments = [Segment(**item) for item in json.loads(transcript.read_text(encoding="utf-8"))["segments"]]
        try:
            backend = create_backend(_with_usable_model(config["llm"]))
            return cutscenes.propose(backend,segments,row["start_s"],row["end_s"])
        except (LLMError,requests.RequestException,ValueError) as exc:
            raise HTTPException(503,"Das eingestellte KI-Modell konnte keine Vorschläge liefern.") from exc
