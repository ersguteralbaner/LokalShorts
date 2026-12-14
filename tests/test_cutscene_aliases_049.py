import runpy
from pathlib import Path
from tempfile import TemporaryDirectory

from video_editor import cutscenes


def test_favorite_is_saved_under_each_comma_separated_keyword():
    helper = runpy.run_path(str(Path(__file__).with_name("test_context_selection_038.py")))
    with TemporaryDirectory() as directory:
        root = Path(directory)
        _, db, client = helper["_setup"](root)
        try:
            asset = "video-pixabay-7"
            path = cutscenes.path_for(root, asset)
            path.parent.mkdir()
            path.touch()
            endpoint = "/cutscenes/favorites"
            keywords = "Dienstag, Mittwoch, Donnerstag, mittwoch, "
            reply = client.post(endpoint, json={"id": asset, "keyword": keywords, "query": "calendar"})
            assert reply.status_code == 200
            assert {item["keyword"] for item in client.get(endpoint).json()} == {"Dienstag", "Mittwoch", "Donnerstag"}
            assert all(item["id"] == asset for item in reply.json())
            assert client.post(endpoint, json={"id": asset, "keyword": ", ,"}).status_code == 422
            scenes = cutscenes.normalize(root,[{"id":asset,"start":1,"end":2,"keyword":keywords}],3)
            assert scenes[0]["keyword"] == "Dienstag, Mittwoch, Donnerstag"
        finally:
            db.close()
