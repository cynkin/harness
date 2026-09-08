"""Screenshot shrinking, and the coordinate mapping that has to survive it."""
import pytest
from PIL import Image

from agent import config, ollama, vision


@pytest.fixture
def big():
    return Image.new("RGB", (3200, 2000), "black")


def test_scale_for_shrinks_only_when_over_the_limit(big, monkeypatch):
    monkeypatch.setattr(config, "MAX_IMAGE_WIDTH", 1600)
    assert ollama.scale_for(big) == 0.5
    assert ollama.scale_for(Image.new("RGB", (800, 600))) == 1.0, "small images pass through"


def test_scale_for_disabled(big, monkeypatch):
    monkeypatch.setattr(config, "MAX_IMAGE_WIDTH", None)
    assert ollama.scale_for(big) == 1.0


def test_shrinking_actually_saves_bytes(big, monkeypatch):
    monkeypatch.setattr(config, "MAX_IMAGE_WIDTH", None)
    full = len(ollama._encode(big))
    monkeypatch.setattr(config, "MAX_IMAGE_WIDTH", 1600)
    assert len(ollama._encode(big)) < full


def test_normalized_coords_are_unaffected_by_shrinking(big, monkeypatch):
    """A 0-1000 grid is scale-invariant, so the answer must not move."""
    monkeypatch.setattr(ollama, "generate", lambda *a, **k: '{"x":500,"y":500}')
    for limit in (None, 1600, 800):
        monkeypatch.setattr(config, "MAX_IMAGE_WIDTH", limit)
        assert vision.locate(big, "the middle") == (1600.0, 1000.0)


def test_raw_pixel_coords_are_mapped_back_out_of_the_shrunk_image(big, monkeypatch):
    """A model answering in pixels sees the shrunk image, so undo the shrink."""
    monkeypatch.setattr(ollama, "generate", lambda *a, **k: '{"x":1500,"y":900}')
    monkeypatch.setattr(config, "MAX_IMAGE_WIDTH", 1600)
    assert vision.locate(big, "somewhere") == (3000.0, 1800.0)

    monkeypatch.setattr(config, "MAX_IMAGE_WIDTH", None)
    assert vision.locate(big, "somewhere") == (1500.0, 900.0)
