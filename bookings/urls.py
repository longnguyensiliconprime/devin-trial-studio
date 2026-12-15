from django.urls import path

from bookings import views

urlpatterns = [
    path("classes/<int:class_id>/bookings", views.book),
    path("bookings/<int:booking_id>", views.cancel),
    path("me/bookings", views.my_bookings),
]
