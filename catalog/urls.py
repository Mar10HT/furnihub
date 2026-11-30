from rest_framework.routers import DefaultRouter

from .views import ProductViewSet, VendorViewSet

router = DefaultRouter()
router.register("products", ProductViewSet, basename="product")
router.register("vendors", VendorViewSet, basename="vendor")

urlpatterns = router.urls
