from django.urls import path

from accounts import calendar, views

urlpatterns = [
    path("auth/register", views.register),
    path("auth/login", views.login),
    path("auth/logout", views.logout),
    path("auth/password-reset", views.password_reset),
    path("auth/password-reset/confirm", views.password_reset_confirm),
    path("me", views.me),
    path("me/calendar-token", calendar.rotate_calendar_token),
    path("admin/instructors", views.admin_instructors),
]
