from django.http import JsonResponse

MAX_API_BODY_BYTES = 64 * 1024


class MaxBodySizeMiddleware:
    """Reject oversized API bodies up front. DRF reads the stream itself, so Django's
    DATA_UPLOAD_MAX_MEMORY_SIZE does not protect it. (Also cap it at the reverse proxy.)"""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        if request.path.startswith("/api/"):
            try:
                length = int(request.META.get("CONTENT_LENGTH") or 0)
            except ValueError:
                length = 0
            if length > MAX_API_BODY_BYTES:
                return JsonResponse({"detail": "Request body too large"}, status=413)
        return self.get_response(request)
