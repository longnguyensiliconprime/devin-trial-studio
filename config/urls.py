from django.urls import include, path

from core import testhooks
from core.views import healthz

urlpatterns = [
    path("healthz", healthz),
    path("__test/reset", testhooks.reset),
    path("__test/clock", testhooks.set_clock),
    path("__test/jobs/run", testhooks.run_jobs),
    path("api/", include("accounts.urls")),
    path("", include("web.urls")),
]

handler404 = "core.views.handler404"
handler500 = "core.views.handler500"
