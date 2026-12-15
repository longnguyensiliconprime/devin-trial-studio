from django.urls import path

from web import views

urlpatterns = [
    path("", views.home),
    path("login", views.login_view),
    path("register", views.register_view),
    path("logout", views.logout_view),
    path("forgot-password", views.forgot_password_view),
    path("reset-password", views.reset_password_view),
]
