"""Android notification small icon resources and FGS manifest config."""

from pathlib import Path

from PIL import Image

ROOT = Path(__file__).resolve().parent.parent
SIZES = {
    "mdpi": 24,
    "hdpi": 36,
    "xhdpi": 48,
    "xxhdpi": 72,
    "xxxhdpi": 96,
}


def test_every_density_has_a_white_transparent_silhouette():
    for density, size in SIZES.items():
        path = ROOT / "android_res" / f"drawable-{density}" / "ic_stat_sherlock.png"
        assert path.exists(), path
        with Image.open(path) as image:
            image = image.convert("RGBA")
            assert image.size == (size, size)
            alpha = image.getchannel("A")
            assert alpha.getextrema()[0] < 10, "background must be transparent"
            assert alpha.getextrema()[1] > 200, "shape must be visible"
            rgb = image.convert("RGB")
            pixels = [
                rgb.getpixel((x, y))
                for x in range(0, size, 4)
                for y in range(0, size, 4)
                if alpha.getpixel((x, y)) > 128
            ]
            assert pixels
            assert all(pixel == (255, 255, 255) for pixel in pixels)


def test_manifest_declares_data_sync_foreground_service():
    text = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
    assert '"com.dexterous.flutterlocalnotifications.ForegroundService"' in text
    assert 'foregroundServiceType = "dataSync"' in text
    assert '"android.permission.FOREGROUND_SERVICE" = true' in text
    assert '"android.permission.FOREGROUND_SERVICE_DATA_SYNC" = true' in text
    assert '"android.permission.POST_NOTIFICATIONS" = true' in text
    assert 'res_dir = "android_res"' in text
    assert 'dependencies = ["pyjnius"]' in text
