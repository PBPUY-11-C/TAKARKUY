from django.urls import path

from . import api_views

app_name = "planner_api"

urlpatterns = [
    path("plans/", api_views.plan_list, name="plan_list"),
    path("plans/<uuid:plan_id>/", api_views.plan_detail, name="plan_detail"),
    path("plans/<uuid:plan_id>/save/", api_views.plan_save, name="plan_save"),
    path("plans/<uuid:plan_id>/delete/", api_views.plan_delete, name="plan_delete"),
    path("plans/<uuid:plan_id>/pantry/", api_views.plan_purchases, name="plan_purchases"),
    path("plans/<uuid:plan_id>/alternatives/", api_views.plan_alternatives, name="plan_alternatives"),
    path("plans/<uuid:plan_id>/preview/", api_views.plan_preview, name="plan_preview"),
    path("previews/<uuid:preview_id>/apply/", api_views.preview_apply, name="preview_apply"),
    path("meals/<int:meal_id>/cook/", api_views.meal_cook, name="meal_cook"),
]
