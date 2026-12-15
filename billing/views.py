from django.http import JsonResponse
from django.shortcuts import get_object_or_404
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_POST
from rest_framework import serializers
from rest_framework.decorators import api_view, permission_classes
from rest_framework.response import Response

from accounts.views import validated
from billing import credits, services
from billing.models import CreditPack, LedgerEntry
from core import clock
from core.errors import ApiError, json_error
from core.permissions import IsAdmin, IsMember


class PackSerializer(serializers.Serializer):
    name = serializers.CharField(max_length=200)
    credits = serializers.IntegerField(min_value=1, max_value=1000)
    priceVnd = serializers.IntegerField(min_value=0)
    isActive = serializers.BooleanField(required=False)


def pack_json(pack: CreditPack) -> dict:
    return {
        "id": pack.id,
        "name": pack.name,
        "credits": pack.credits,
        "priceVnd": pack.price_vnd,
        "isActive": pack.is_active,
    }


FIELD_MAP = {"name": "name", "credits": "credits", "priceVnd": "price_vnd", "isActive": "is_active"}


@api_view(["GET", "POST"])
@permission_classes([IsAdmin])
def admin_packs(request):
    if request.method == "POST":
        data = validated(PackSerializer, request)
        pack = CreditPack.objects.create(**{FIELD_MAP[k]: v for k, v in data.items()})
        return Response(pack_json(pack), status=201)
    return Response([pack_json(p) for p in CreditPack.objects.all()])


@api_view(["GET", "PATCH"])
@permission_classes([IsAdmin])
def admin_pack_detail(request, pack_id):
    pack = get_object_or_404(CreditPack, pk=pack_id)
    if request.method == "PATCH":
        serializer = PackSerializer(data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        for key, value in serializer.validated_data.items():
            setattr(pack, FIELD_MAP[key], value)
        pack.save()
    return Response(pack_json(pack))


@api_view(["GET"])
def packs(request):
    return Response([pack_json(p) for p in CreditPack.objects.filter(is_active=True)])


@api_view(["POST"])
@permission_classes([IsMember])
def checkout(request, pack_id):
    co = services.start_checkout(request.user, pack_id)
    return Response(
        {
            "checkoutId": str(co.id),
            "payUrl": f"/fakepay/{co.id}",
            "status": co.status,
            "credits": co.credits,
            "amountVnd": co.amount_vnd,
            "expiresAt": clock.iso(co.expires_at),
        },
        status=201,
    )


@api_view(["GET"])
@permission_classes([IsMember])
def my_credits(request):
    entries = LedgerEntry.objects.filter(user=request.user)
    return Response(
        {
            "balance": credits.balance(request.user.id),
            "ledger": [
                {"at": clock.iso(e.at), "delta": e.delta, "reason": e.reason, "ref": e.ref}
                for e in entries
            ],
        }
    )


@csrf_exempt
@require_POST
def webhook(request):
    try:
        outcome = services.handle_webhook(request.body, request.headers.get("X-FakePay-Signature"))
    except ApiError as exc:
        return json_error(exc.status_code, exc.code, exc.message, exc.fields)
    return JsonResponse({"status": outcome})
