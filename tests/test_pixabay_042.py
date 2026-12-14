from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from video_editor import cutscenes


def test_pixabay_photo_search_cache_and_legacy_ids():
    with TemporaryDirectory() as directory:
        root = Path(directory)
        hit = {
            "id": 789,
            "pageURL": "https://pixabay.com/photos/flowers-789/",
            "largeImageURL": "https://pixabay.com/get/test.jpg",
            "previewURL": "https://cdn.pixabay.com/photo/test.jpg",
            "imageWidth": 640,
            "imageHeight": 960,
            "user": "Photographer",
        }
        with patch.object(cutscenes, "api_key", return_value="example"), \
                patch.object(cutscenes, "_json", return_value={"hits": [hit]}) as request:
            results = cutscenes.search(root, "flowers", "photo")
            assert results == cutscenes.search(root, "flowers", "photo")
        request.assert_called_once_with(cutscenes.API, "example", {
            "q": "flowers", "per_page": 8, "safesearch": "true",
            "image_type": "photo", "orientation": "vertical",
        })
        assert results[0]["id"] == "photo-pixabay-789"
        assert results[0]["provider"] == "Pixabay"
        assert cutscenes.path_for(root, "photo-789") != cutscenes.path_for(root, results[0]["id"])
        assert cutscenes.public({"id": "photo-789", "thumb": None, "author": "", "page": ""})["provider"] == "Pexels"
