"""Credit balance changes. Callers must already be inside transaction.atomic()."""

from django.db import transaction

from billing.models import CreditAccount, LedgerEntry
from core import clock
from core.errors import ApiError


def lock_account(user_id: int) -> CreditAccount:
    CreditAccount.objects.get_or_create(user_id=user_id)
    return CreditAccount.objects.select_for_update().get(user_id=user_id)


def lock_accounts(user_ids) -> dict[int, CreditAccount]:
    return {user_id: lock_account(user_id) for user_id in sorted(set(user_ids))}


def apply(user_id: int, delta: int, reason: str, ref: str, at=None) -> CreditAccount:
    assert transaction.get_connection().in_atomic_block, "credits.apply needs a transaction"
    account = lock_account(user_id)
    if account.balance + delta < 0:
        raise ApiError(402, "INSUFFICIENT_CREDITS", "Bạn không đủ buổi tập để đặt lớp này.")
    account.balance += delta
    account.save(update_fields=["balance"])
    LedgerEntry.objects.create(
        user_id=user_id, delta=delta, reason=reason, ref=ref, at=at or clock.now()
    )
    return account


def balance(user_id: int) -> int:
    value = CreditAccount.objects.filter(user_id=user_id).values_list("balance", flat=True).first()
    return value or 0
