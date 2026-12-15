from django.urls import path

from billing import views

urlpatterns = [
    path("admin/packs", views.admin_packs),
    path("admin/packs/<int:pack_id>", views.admin_pack_detail),
    path("packs", views.packs),
    path("packs/<int:pack_id>/checkout", views.checkout),
    path("me/credits", views.my_credits),
    path("payments/webhook", views.webhook),
]
