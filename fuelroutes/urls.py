from django.contrib import admin
from django.urls import path

from routes import views

urlpatterns = [
    path('admin/', admin.site.urls),
    path('api/route/', views.route_api),
    path('', views.map_page),
]
