"""Production routes: the part 1 table (lab_urls) plus operational AXON endpoints it lacks.

Deliberately left out of axon.urls: studio/, builder/ and editor/ pages and views.profile.
They publish a profile without lab_urls.guard_publication, so serving them would bypass the
required-scenario check of part 1 (see part1/README.md, "Границы интеграции").
"""
from django.urls import path

from axon import views
from runtime_health import live, ready
from axon.channels import deliveries, http
from lab_urls import urlpatterns as part1_patterns

OPERATIONS = [
    path("_health/live", live),
    path("_health/ready", ready),
    path("api/<slug:slug>/diagnostics", views.summary),
    path("api/<slug:slug>/profiles/<slug:code>/knowledge", views.knowledge),
    path("api/<slug:slug>/channels/<uuid:channel_id>/sources", http.sources),
    path("api/<slug:slug>/channels/<uuid:channel_id>/media", http.preview_media),
    path("api/<slug:slug>/channels/<uuid:channel_id>/inbox", http.inbox),
    path("api/<slug:slug>/channels/<uuid:channel_id>/deliveries", deliveries.deliveries),
    path("api/<slug:slug>/channels/<uuid:channel_id>/deliveries/<uuid:delivery_id>/mark-unknown",
         deliveries.mark_unknown),
    path("api/<slug:slug>/channels/<uuid:channel_id>/deliveries/<uuid:delivery_id>/reconcile",
         deliveries.reconcile),
]

_taken = {str(p.pattern) for p in part1_patterns}
urlpatterns = list(part1_patterns) + [p for p in OPERATIONS if str(p.pattern) not in _taken]
