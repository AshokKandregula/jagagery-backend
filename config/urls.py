"""
URL configuration for config project.

The `urlpatterns` list routes URLs to views. For more information please see:
    https://docs.djangoproject.com/en/6.0/topics/http/urls/
Examples:
Function views
    1. Add an import:  from my_app import views
    2. Add a URL to urlpatterns:  path('', views.home, name='home')
Class-based views
    1. Add an import:  from other_app.views import Home
    2. Add a URL to urlpatterns:  path('', Home.as_view(), name='home')
Including another URLconf
    1. Import the include() function: from django.urls import include, path
    2. Add a URL to urlpatterns:  path('blog/', include('blog.urls'))
"""
from django.contrib import admin
from django.urls import path, include

from drf_spectacular.views import SpectacularAPIView, SpectacularSwaggerView

from .views import HealthView, JobsView, ReadyView

urlpatterns = [
    path('admin/', admin.site.urls),

    # API contract: raw schema + a human-browsable Swagger UI.
    path('api/schema/', SpectacularAPIView.as_view(), name='schema'),
    path('api/docs/', SpectacularSwaggerView.as_view(url_name='schema'), name='swagger-ui'),
    path('api/health/', HealthView.as_view(), name='health'),   # liveness probe for monitors
    path('api/health/ready/', ReadyView.as_view(), name='health-ready'),   # can it reach the database
    path('api/health/jobs/', JobsView.as_view(), name='health-jobs'),   # does the payment check run
    path('api/', include('catalog.urls')),        # catalog API routes -> /api/products/ ...
    path('api/', include('orders.urls')),         # order/address API  -> /api/orders/ ...
    path('api/', include('payments.urls')),       # payments API       -> /api/payments/ ...
    path('api/', include('fulfilment.urls')),      # tracking API       -> /api/orders/<id>/tracking/
    path('api/', include('compliance.urls')),      # certificate API    -> /api/batches/<code>/certificate/
    path('api/auth/', include('accounts.urls')),  # auth API routes    -> /api/auth/otp/ ...
    path('api/staff/', include('staff.urls')),    # staff API routes   -> /api/staff/auth/login/ ...
]
