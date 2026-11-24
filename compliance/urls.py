from django.urls import path

from .views import CertificateOfOriginView

urlpatterns = [
    path(
        'batches/<str:batch_code>/certificate/',
        CertificateOfOriginView.as_view(),
        name='certificate-of-origin',
    ),
]
