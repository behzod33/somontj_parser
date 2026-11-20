"""Перцептивный хеш фото (dHash): похожие картинки дают близкие хеши.

Зачем: одну квартиру разные авторы выкладывают со своими копиями фото. Файлы при этом разные
(сайт пережимает каждое загруженное фото), а картинка та же — dHash таких фото отличается на несколько бит.

Как считается: фото → оттенки серого → 9×8 точек; каждый бит — «точка ярче соседней справа».
Получается 64 бита (16 hex-символов). Расстояние между хешами — число различающихся бит.

Нужен Pillow (requirements.txt), поэтому модуль импортируют только scripts/photo_hashes.py.
"""

from io import BytesIO

from PIL import Image

HASH_WIDTH = 9  # на 1 больше, чем битов в строке: каждый бит сравнивает соседние точки
HASH_HEIGHT = 8


def dhash(content: bytes) -> str:
    """dHash картинки: 64 бита в виде 16 hex-символов."""
    with Image.open(BytesIO(content)) as image:
        small = image.convert("L").resize((HASH_WIDTH, HASH_HEIGHT), Image.Resampling.LANCZOS)
        pixels = small.tobytes()

    value = 0
    for row in range(HASH_HEIGHT):
        for column in range(HASH_WIDTH - 1):
            left = pixels[row * HASH_WIDTH + column]
            right = pixels[row * HASH_WIDTH + column + 1]
            value = (value << 1) | (1 if left > right else 0)
    return f"{value:016x}"
