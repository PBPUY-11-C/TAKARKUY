from django.urls import path

from . import api_views

app_name = "recipe_api"

urlpatterns = [
    path("", api_views.recipe_list, name="recipe_list"),
    path("favorites/", api_views.favorites, name="favorites"),
    path("favorites/<str:code>/", api_views.favorite_detail, name="favorite_detail"),
    # Paling akhir agar path tetap di atas tidak tertangkap sebagai kode resep.
    path("<str:code>/", api_views.recipe_detail, name="recipe_detail"),
]
