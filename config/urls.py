from django.urls import include, path

from accounts.calendar import calendar_feed
from billing.fakepay import pay_page
from core import testhooks
from core.views import healthz

urlpatterns = [
    path("healthz", healthz),
    path("__test/reset", testhooks.reset),
    path("__test/clock", testhooks.set_clock),
    path("__test/jobs/run", testhooks.run_jobs),
    path("api/", include("accounts.urls")),
    path("api/", include("studio.urls")),
    path("api/", include("billing.urls")),
    path("api/", include("bookings.urls")),
    path("cal/<str:token>.ics", calendar_feed, name="calendar_feed"),
    path("fakepay/<uuid:checkout_id>", pay_page),
    path("", include("web.urls")),
]

handler404 = "core.views.handler404"
handler500 = "core.views.handler500"
