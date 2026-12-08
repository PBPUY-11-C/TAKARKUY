from django.urls import path

from apps.recipe.views import (
    book_page,
    estimate_recipe_cost,
    recipe_review_photo_file,
    set_favorite,
)

app_name = "recipe"

urlpatterns = [
    path("", book_page, name="show_recipes"),
    path("favorite/", set_favorite, name="set_favorite"),
    path("estimate/", estimate_recipe_cost, name="estimate_cost"),
    # Foto ulasan lama yang sudah dimoderasi tetap dilayani untuk admin dan foto cadangan resep.
    path("reviews/<int:review_id>/photo/", recipe_review_photo_file, name="show_review_photo"),
]
