"""Menerapkan koreksi hasil audit resep (mapping/recipe_corrections.json) setelah semua sumber
resep digabung, lalu menghitung ulang biaya, gizi, dan tag resep yang berubah."""

import json

if __package__:
    from .mendeley_recipes import ALLERGENS, ANIMAL, MACROS
else:
    from mendeley_recipes import ALLERGENS, ANIMAL, MACROS

RULES_VERSION = "takarkuy-audit-resep-2026-12-30"
COMPUTED_TAGS = {
    "tinggi_protein",
    "rendah_kalori",
    "seimbang_internal",
    "vegetarian",
    "tanpa_garam_tambahan",
    *(tag for _, tag in ALLERGENS),
}


def purchase_grams(link):
    """Berat belanja satu baris bahan; sama dengan rumus planner untuk bahan estimasi."""
    grams = float(link["quantity"])
    rows = json.loads(link["raw_text"]) if link["raw_text"] else []
    if link["quantity_status"] != "estimated" or not all(
        row.get("purchase_quantity_g") not in ("", None) for row in rows
    ):
        return grams
    edible = sum(float(row["quantity_g"]) for row in rows)
    return grams * sum(float(row["purchase_quantity_g"]) for row in rows) / edible


def computed_tags(codes, items, calories, protein):
    """Tag yang bergantung pada daftar bahan dan gizi per porsi."""
    tags = {
        tag
        for markers, tag in ALLERGENS
        if any(marker in code for code in codes for marker in markers)
    }
    if protein >= 20:
        tags.add("tinggi_protein")
    if calories <= 400:
        tags.add("rendah_kalori")
    if {"sayur", "protein", "karbohidrat"} <= {items[code]["category"] for code in codes}:
        tags.add("seimbang_internal")
    if not any(code.startswith(ANIMAL) for code in codes):
        tags.add("vegetarian")
    return tags


def correct_links(code, correction, rows, items, new_id):
    """Mengembalikan baris bahan satu resep setelah koreksi; koreksi yang tidak cocok ditolak."""
    by_code = {row["ingredient_code"]: row for row in rows}
    for removed in correction.get("removed", {}):
        if by_code.pop(removed, None) is None:
            raise ValueError(f"{code}: {removed} dihapus padahal tidak ada di resep")
    source, status = rows[0]["source"], rows[0]["quantity_status"]
    for ingredient, change in correction.get("ingredients", {}).items():
        if ingredient not in items:
            raise ValueError(f"{code}: bahan {ingredient} tidak dikenal")
        old = by_code.get(ingredient)
        grams = change["quantity_g"]
        ratio = purchase_grams(old) / float(old["quantity"]) if old else 1
        before = json.loads(old["raw_text"]) if old and old["raw_text"] else []
        audit = dict(
            raw_ingredient="; ".join(row.get("raw_ingredient", "") for row in before)
            or items[ingredient]["name"],
            raw_measure="; ".join(row.get("raw_measure", "") for row in before),
            ingredient_code=ingredient,
            quantity_g=grams,
            purchase_quantity_g=round(change.get("purchase_quantity_g", grams * ratio), 3),
            status="estimated",
            estimation_note=change["reason"],
            rules_version=RULES_VERSION,
        )
        row_status = old["quantity_status"] if old else status
        by_code[ingredient] = dict(
            recipe_ingredient_code=new_id("RIN", code, ingredient),
            recipe_code=code,
            ingredient_code=ingredient,
            quantity=f"{grams:g}",
            unit="g",
            is_optional="false",
            quantity_status=row_status,
            raw_text=json.dumps([audit], ensure_ascii=False) if row_status == "estimated" else "",
            source=old["source"] if old else source,
        )
    return list(by_code.values())


def apply_corrections(corrections, recipes, links, tags, estimates, items, price_by_code, new_id):
    """Mengubah keempat daftar di tempat. `new_id` adalah pembuat ID stabil milik builder."""
    recipe_by_code = {row["recipe_code"]: row for row in recipes}
    estimate_by_code = {row["recipe_code"]: row for row in estimates}
    links_by_code = {}
    for row in links:
        links_by_code.setdefault(row["recipe_code"], []).append(row)
    for code, correction in corrections.items():
        recipe = recipe_by_code.get(code)
        if recipe is None or recipe["is_plannable"] != "true":
            raise ValueError(f"Koreksi untuk resep yang tidak dipakai: {code}")
        if "base_servings" in correction:
            recipe["base_servings"] = str(correction["base_servings"])
        rows = correct_links(code, correction, links_by_code[code], items, new_id)
        links_by_code[code] = rows
        portions = int(recipe["base_servings"])
        per_portion = {
            n: sum(
                float(row["quantity"]) * float(items[row["ingredient_code"]][n + "_per_100g"]) / 100
                for row in rows
            )
            / portions
            for n in MACROS
        }
        cost = sum(
            purchase_grams(row)
            * float(price_by_code[row["ingredient_code"]]["price_rupiah"])
            / float(price_by_code[row["ingredient_code"]]["quantity"])
            / 1000
            for row in rows
        )
        estimate_by_code[code].update(
            cost_total_rupiah=f"{cost:.2f}",
            cost_per_serving_rupiah=f"{cost / portions:.2f}",
            calories_per_serving=f"{per_portion['calories']:.2f}",
            protein_per_serving_g=f"{per_portion['protein']:.2f}",
            carbs_per_serving_g=f"{per_portion['carbs']:.2f}",
            fat_per_serving_g=f"{per_portion['fat']:.2f}",
        )
        codes = {row["ingredient_code"] for row in rows}
        new_tags = computed_tags(codes, items, per_portion["calories"], per_portion["protein"])
        if "ING-GARAM" not in codes and any(
            row["recipe_code"] == code and row["tag"] == "tanpa_garam_tambahan" for row in tags
        ):
            new_tags.add("tanpa_garam_tambahan")
        tags[:] = [
            row for row in tags if row["recipe_code"] != code or row["tag"] not in COMPUTED_TAGS
        ]
        tags.extend(
            dict(
                recipe_tag_code=new_id("TAG", code, tag),
                recipe_code=code,
                tag=tag,
                source="TAKARKUY audit resep",
            )
            for tag in sorted(new_tags)
        )
    links[:] = [row for rows in links_by_code.values() for row in rows]
