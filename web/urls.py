from django.urls import path

from web import pages, views

urlpatterns = [
    path("", views.home),
    path("login", views.login_view),
    path("register", views.register_view),
    path("logout", views.logout_view),
    path("forgot-password", views.forgot_password_view),
    path("reset-password", views.reset_password_view),
    path("classes", pages.classes_page),
    path("classes/<int:class_id>/book", pages.book_class),
    path("classes/<int:class_id>/waitlist", pages.join_class_waitlist),
    path("me", pages.me_page),
    path("me/packs/<int:pack_id>/buy", pages.buy_pack),
    path("me/bookings/<int:booking_id>/cancel", pages.cancel_my_booking),
    path("me/bookings/<int:booking_id>/cancel/confirm", pages.confirm_cancel_my_booking),
    path("me/waitlist/<int:entry_id>/leave", pages.leave_class_waitlist),
    path("me/waitlist/<int:entry_id>/accept", pages.accept_waitlist_offer),
    path("admin", pages.admin_page),
    path("admin/classes/<int:class_id>/cancel", pages.admin_cancel_class),
    path("admin/classes/<int:class_id>/delete", pages.admin_delete_class),
    path("admin/packs/<int:pack_id>/toggle", pages.admin_toggle_pack),
    path("instructor", pages.instructor_page),
    path("instructor/classes/<int:class_id>/attendance", pages.instructor_mark_attendance),
]
