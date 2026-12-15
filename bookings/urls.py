from django.urls import path

from bookings import views

urlpatterns = [
    path("classes/<int:class_id>/bookings", views.book),
    path("bookings/<int:booking_id>", views.cancel),
    path("me/bookings", views.my_bookings),
    path("classes/<int:class_id>/waitlist", views.join_waitlist),
    path("waitlist/<int:entry_id>", views.leave_waitlist),
    path("waitlist/<int:entry_id>/accept", views.accept_waitlist_offer),
    path("me/waitlist", views.my_waitlist),
    path("admin/classes/<int:class_id>/waitlist", views.admin_class_waitlist),
    path("instructor/classes/<int:class_id>/attendance", views.mark_attendance),
    path("admin/members/<int:member_id>/suspension", views.lift_suspension),
]
