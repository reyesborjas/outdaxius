# backend/app/api/reports.py
"""
The operator analytics endpoint behind the reports dashboard.

Gated on company-admin, not mere membership: this returns revenue, refunds and per-guide
workload, which a field guide has no business reading about the company that employs them.
`check_company_admin` is the right axis here -- it asks whether the caller administers the
company commercially, and deliberately ignores team role_level.
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, ConfigDict
from sqlalchemy.orm import Session

from app.api.deps import get_current_user
from app.core.permissions import check_company_admin
from app.db.session import get_db
from app.models.company import Company
from app.models.companymember import CompanyMember
from app.models.user import User
from app.services.reports import build_dashboard

router = APIRouter(prefix="/reports", tags=["reports"])


class ReportWindow(BaseModel):
    from_date: str
    to_date: str
    months: int


class ReportKpis(BaseModel):
    net_revenue: float
    upcoming_revenue: float
    upcoming_bookings: int
    upcoming_departures: int
    bookings: int
    participants: int
    cancelled: int
    vendor_cancelled: int
    cancellation_rate: Optional[float] = None
    refunded: float
    fees_kept: float
    avg_fill_rate: float
    departures: int
    nearly_full: int
    under_filled: int


class RevenuePoint(BaseModel):
    month: str
    revenue: float
    bookings: int
    participants: int


class FunnelOut(BaseModel):
    created: int
    paid: int
    confirmed: int
    attended: int
    no_show: int
    cancelled: int


class OfferingOut(BaseModel):
    title: str
    kind: str
    revenue: float
    bookings: int
    participants: int
    departures: int
    fill_rate: Optional[float] = None


class GuideUtilizationOut(BaseModel):
    display_name: str
    assignments: int
    as_leader: int
    days_worked: int


class CatalogueVisibilityOut(BaseModel):
    """Why the company's offerings are, or are not, on the public catalogue."""
    total: int
    listed: int
    no_upcoming_departure: int
    blocked_on_payments: int
    can_take_payment: bool


class DashboardOut(BaseModel):
    company_id: UUID
    company_name: str
    currency: str
    window: ReportWindow
    kpis: ReportKpis
    revenue_by_month: List[RevenuePoint]
    funnel: FunnelOut
    top_offerings: List[OfferingOut]
    guide_utilization: List[GuideUtilizationOut]
    catalogue: CatalogueVisibilityOut

    model_config = ConfigDict(from_attributes=True)


@router.get("/dashboard", response_model=DashboardOut)
def get_dashboard(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
    company_id: Optional[UUID] = Query(
        None, description="Defaults to the caller's own company context."
    ),
    months: int = Query(6, ge=1, le=24, description="Whole months of history to include."),
) -> Dict[str, Any]:
    """
    One payload for the whole page. The figures are parts of a single picture that have to agree
    with each other, so they are computed together from one window rather than fetched as six
    independent requests that each render with their own spinner.
    """
    resolved = company_id

    if resolved is None:
        # Resolved from the caller's own admin memberships rather than through
        # get_current_company_id, so the page works without an X-Company-Id header in the common
        # case of someone who administers exactly one company.
        memberships = (
            db.query(CompanyMember)
            .filter(
                CompanyMember.userid == current_user.id,
                CompanyMember.is_active == True,  # noqa: E712
                CompanyMember.is_admin == True,  # noqa: E712
            )
            .all()
        )
        if len(memberships) == 1:
            resolved = memberships[0].companyid
        elif not memberships:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="You do not administer any company, so there is nothing to report on.",
            )
        else:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="You administer several companies; pass company_id to choose one.",
            )

    company = db.query(Company).filter(Company.id == resolved).first()
    if not company:
        raise HTTPException(status_code=404, detail="Company not found")

    if not check_company_admin(db, current_user, company.id):
        # 403 rather than 404: an admin of another company knows this one exists -- the
        # catalogue is public -- so there is nothing to conceal by pretending otherwise.
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only company admins can read this company's reports.",
        )

    data = build_dashboard(db, company.id, months=months)
    return {
        "company_id": company.id,
        "company_name": company.name,
        "currency": company.currency or "CLP",
        **data,
    }
