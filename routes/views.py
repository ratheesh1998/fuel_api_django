import requests
from django.http import JsonResponse
from django.shortcuts import render

from .services import RoutingError, plan_trip


def route_api(request):
    start = request.GET.get("start", "").strip()
    finish = request.GET.get("finish", "").strip()
    if not start or not finish:
        return JsonResponse(
            {"error": "Both 'start' and 'finish' query params are required"},
            status=400,
        )
    try:
        result = plan_trip(start, finish)
    except RoutingError as e:
        return JsonResponse({"error": str(e)}, status=400)
    except requests.RequestException:
        return JsonResponse({"error": "Upstream map service unavailable"}, status=502)
    return JsonResponse(result)


def map_page(request):
    return render(request, "map.html")
