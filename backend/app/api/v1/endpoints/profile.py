from fastapi import APIRouter, HTTPException, Query, status

from app.schemas.persistence import (
    BillingInvoiceRecord,
    SubscriptionCheckoutRequest,
    SubscriptionPlanInfo,
    UserProfileRecord,
    UserProfileUpdate,
)
from app.services.persistence_repository import (
    PlanQuotaExceededError,
    ProfileRepository,
)

router = APIRouter()


def get_profile_repository() -> ProfileRepository:
    return ProfileRepository()


@router.get("", response_model=UserProfileRecord)
def get_user_profile():
    repo = get_profile_repository()
    return repo.get_profile()


@router.put("", response_model=UserProfileRecord)
def update_user_profile(payload: UserProfileUpdate):
    repo = get_profile_repository()
    return repo.update_profile(payload)


@router.get("/plans", response_model=list[SubscriptionPlanInfo])
def get_subscription_plans():
    return ProfileRepository.list_plans()


@router.post("/subscription", response_model=UserProfileRecord)
def checkout_subscription(payload: SubscriptionCheckoutRequest):
    repo = get_profile_repository()
    return repo.update_subscription(payload)


@router.post("/usage/consume", response_model=UserProfileRecord)
def consume_analysis_usage():
    repo = get_profile_repository()
    try:
        return repo.consume_analysis_quota()
    except PlanQuotaExceededError as exc:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail=str(exc),
        ) from exc


@router.post("/usage/reset", response_model=UserProfileRecord)
def reset_analysis_usage():
    repo = get_profile_repository()
    return repo.reset_usage()


@router.get("/invoices", response_model=list[BillingInvoiceRecord])
def list_billing_invoices(limit: int = Query(default=20, ge=1, le=100)):
    repo = get_profile_repository()
    return repo.list_invoices(limit=limit)
