from rest_framework.response import Response
from rest_framework.views import exception_handler as drf_exception_handler


def exception_handler(exc, context):
    # Absurdly nested JSON blows the parser's recursion limit: that's a bad request, not a 500.
    if isinstance(exc, RecursionError):
        return Response({"detail": "Invalid JSON"}, status=400)
    return drf_exception_handler(exc, context)
