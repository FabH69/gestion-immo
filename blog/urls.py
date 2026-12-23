from django.urls import path

from . import views

app_name = "blog"

urlpatterns = [
    path("", views.liste, name="liste"),
    path("<slug:slug>/", views.article, name="article"),
]
