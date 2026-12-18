from django.urls import path

from studio import views

urlpatterns = [
    path("classes", views.public_classes),
    path("classes/<int:class_id>", views.public_class_detail),
    path("admin/classes", views.admin_classes),
    path("admin/classes/<int:class_id>", views.admin_class_detail),
    path("admin/classes/<int:class_id>/cancel", views.admin_cancel_class),
    path("admin/series", views.admin_series),
    path("instructor/classes", views.instructor_classes),
    path("instructor/classes/<int:class_id>/roster", views.instructor_roster),
]
