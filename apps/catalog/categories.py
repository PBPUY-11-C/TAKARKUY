"""Kategori belanja bahan, dengan koreksi untuk nama yang salah ditebak generator katalog."""

# data/build_final.py menebak kategori dari kata di nama: "kacang" selalu dianggap protein.
CATEGORY_FIXES = {"ING-KUBIS": "sayur", "ING-KACANG-PANJANG": "sayur"}


def food_category(ingredient):
    """Kategori bahan katalog untuk daftar belanja dan pantry, setelah koreksi."""
    return CATEGORY_FIXES.get(ingredient.pk, ingredient.category)
