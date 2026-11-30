from rest_framework.routers import DefaultRouter

from .views import ProductDraftViewSet

router = DefaultRouter()
router.register("ai/drafts", ProductDraftViewSet, basename="draft")

urlpatterns = router.urls
