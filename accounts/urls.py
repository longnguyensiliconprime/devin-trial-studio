from django.urls import path

from accounts import views

urlpatterns = [
    path("auth/register", views.register),
    path("auth/login", views.login),
    path("auth/logout", views.logout),
    path("auth/password-reset", views.password_reset),
    path("auth/password-reset/confirm", views.password_reset_confirm),
    path("me", views.me),
    path("admin/instructors", views.admin_instructors),
]
