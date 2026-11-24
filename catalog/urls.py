from rest_framework.routers import DefaultRouter

from .views import ProductViewSet

# A router turns a ViewSet into a set of URLs automatically.
router = DefaultRouter()
router.register('products', ProductViewSet, basename='product')
# This creates:
#   /products/        -> list
#   /products/{id}/   -> detail

urlpatterns = router.urls
