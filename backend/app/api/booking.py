# app/api/booking.py
from datetime import datetime, timezone
from decimal import Decimal
from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session
from sqlalchemy import func
import uuid
from typing import List
from app.db.session import get_db
from app.api.deps import get_current_user
from app.models.user import User
from app.models.booking import Booking
from app.schemas.booking import BookingCreate, BookingOut, BookingCancelRequest
from app.models.activity_schedule import ActivitySchedule
from app.models.program_schedule import ProgramSchedule
from app.models.payment import Payment
from app.schemas.payment import PaymentCreate, PaymentOut
from app.services.company_usage import companies_for_program_schedule, companies_for_activity_schedule
from app.services.enforce_limits import enforce_company_monthly_booking_limits
from app.services.cancellation import build_policy_snapshot, apply_cancellation
from app.services.payment_accounts import resolve_selling_company_id, get_payment_account
from app.services.payments.base import get_provider
router = APIRouter()

@router.get("/", response_model=List[BookingOut])
def list_bookings(db: Session = Depends(get_db), current: User = Depends(get_current_user)):
    return db.query(Booking).filter(Booking.user_id == current.id).all()

def ensure_departure_is_bookable(schedule) -> None:
    """Refuse a departure that already left or was called off."""
    start = schedule.start_time
    if start.tzinfo is None:
        start = start.replace(tzinfo=timezone.utc)
    if start <= datetime.now(timezone.utc):
        raise HTTPException(400, "This departure has already started")
    if schedule.status == "canceled":
        raise HTTPException(400, "This departure was cancelled")


@router.post("/", response_model=BookingOut, status_code=status.HTTP_201_CREATED)
def create_booking(payload: BookingCreate, db: Session = Depends(get_db), current: User = Depends(get_current_user)):
    act_id = payload.activity_schedule_id
    prog_id = payload.program_schedule_id
    if bool(act_id) == bool(prog_id):
        raise HTTPException(400, "Provide exactly one of activity_schedule_id or program_schedule_id")

    participants = [p.model_dump() for p in payload.participants]
    seats_requested = len(participants)

    company_ids = set()

    if act_id:
        company_ids.update(companies_for_activity_schedule(db, act_id))

        # booking also carries program_schedule_id sometimes
        sched = db.query(ActivitySchedule).filter(ActivitySchedule.id == act_id).first()
        if sched and sched.program_schedule_id:
            company_ids.update(companies_for_program_schedule(db, sched.program_schedule_id))

    if prog_id:
        company_ids.update(companies_for_program_schedule(db, prog_id))

    for cid in company_ids:
        enforce_company_monthly_booking_limits(db, cid, seats_requested)
        
    if act_id:
        sched = db.query(ActivitySchedule).filter(ActivitySchedule.id == act_id).first()
        if not sched:
            raise HTTPException(404, "Activity schedule not found")
        ensure_departure_is_bookable(sched)

        exists = db.query(Booking).filter(
            Booking.user_id == current.id,
            Booking.activity_schedule_id == act_id
        ).first()
        if exists:
            raise HTTPException(409, "User already has a booking for this activity schedule")

        max_cap = sched.max_participants
        if max_cap is None and sched.program_schedule_id:
            parent = db.query(ProgramSchedule).filter(ProgramSchedule.id == sched.program_schedule_id).first()
            max_cap = parent.max_participants if parent else None

        if max_cap is not None:
            used = db.query(func.coalesce(func.sum(Booking.participants_count), 0)).filter(
                Booking.activity_schedule_id == act_id
            ).scalar()
            if seats_requested + used > max_cap:
                raise HTTPException(400, f"Not enough seats. Remaining: {max_cap - used}")

        booking = Booking(
            user_id=current.id,
            activity_schedule_id=sched.id,
            program_schedule_id=sched.program_schedule_id,
            status="pending",
            participants_count=seats_requested,
            participants=participants,
            policy_snapshot=build_policy_snapshot(),
        )
        db.add(booking)
        db.commit()
        db.refresh(booking)
        return booking

    parent = db.query(ProgramSchedule).filter(ProgramSchedule.id == prog_id).first()
    if not parent:
        raise HTTPException(404, "Program schedule not found")
    ensure_departure_is_bookable(parent)

    exists = db.query(Booking).filter(
        Booking.user_id == current.id,
        Booking.program_schedule_id == prog_id
    ).first()
    if exists:
        raise HTTPException(409, "User already has a booking for this program schedule")

    max_cap = parent.max_participants
    if max_cap is not None:
        used = db.query(func.coalesce(func.sum(Booking.participants_count), 0)).filter(
            Booking.program_schedule_id == prog_id
        ).scalar()
        if seats_requested + used > max_cap:
            raise HTTPException(400, f"Not enough seats. Remaining: {max_cap - used}")

    booking = Booking(
        user_id=current.id,
        program_schedule_id=parent.id,
        status="pending",
        participants_count=seats_requested,
        participants=participants,
        policy_snapshot=build_policy_snapshot(),
    )
    db.add(booking)
    db.commit()
    db.refresh(booking)
    return booking

@router.get("/{booking_id}", response_model=BookingOut)
def get_booking(booking_id: uuid.UUID, db: Session = Depends(get_db), current: User = Depends(get_current_user)):
    b = db.query(Booking).filter(Booking.id == booking_id, Booking.user_id == current.id).first()
    if not b:
        raise HTTPException(404, "Booking not found")
    return b

@router.post("/{booking_id}/pay", response_model=PaymentOut, status_code=status.HTTP_201_CREATED)
def submit_payment(booking_id: uuid.UUID, payload: PaymentCreate,
                   db: Session = Depends(get_db), current: User = Depends(get_current_user)):
    b = db.query(Booking).filter(Booking.id == booking_id, Booking.user_id == current.id).first()
    if not b:
        raise HTTPException(404, "Booking not found")

    if b.status == "cancelled":
        raise HTTPException(400, "Cancelled booking cannot be paid")

    # Crea pago con estado pending y voucher_url (imagen de comprobante)
    p = Payment(
        booking_id=b.id,
        amount=payload.amount,
        currency=payload.currency or "USD",
        status="pending",
        voucher_url=str(payload.voucher_url) if payload.voucher_url else None,
        reference=payload.reference,
    )
    db.add(p)
    # Para el MVP, al enviar comprobante, marcamos el booking como "confirmed".
    b.status = "confirmed"
    db.add(b)
    db.commit()
    db.refresh(p)
    return p

@router.post("/{booking_id}/confirm-payment", response_model=BookingOut)
def confirm_payment(booking_id: uuid.UUID,
                    db: Session = Depends(get_db),
                    current: User = Depends(get_current_user)):
    # Simplificación: el mismo usuario puede confirmar. En producción: restringir a admin/operador.
    b = db.query(Booking).filter(Booking.id == booking_id, Booking.user_id == current.id).first()
    if not b:
        raise HTTPException(404, "Booking not found")
    if b.status == "cancelled":
        raise HTTPException(400, "Cannot confirm a cancelled booking")

    b.status = "confirmed"
    db.add(b)
    db.commit()
    db.refresh(b)
    return b

@router.post("/{booking_id}/cancel", response_model=BookingOut)
def cancel_booking(booking_id: uuid.UUID,
                   payload: BookingCancelRequest = BookingCancelRequest(),
                   db: Session = Depends(get_db),
                   current: User = Depends(get_current_user)):
    b = db.query(Booking).filter(Booking.id == booking_id, Booking.user_id == current.id).first()
    if not b:
        raise HTTPException(404, "Booking not found")

    if b.status == "cancelled":
        return b  # idempotente

    schedule = None
    if b.activity_schedule_id:
        schedule = db.query(ActivitySchedule).filter(ActivitySchedule.id == b.activity_schedule_id).first()
    elif b.program_schedule_id:
        schedule = db.query(ProgramSchedule).filter(ProgramSchedule.id == b.program_schedule_id).first()

    # This endpoint only ever cancels the caller's own booking (query above is scoped to
    # Booking.user_id == current.id), so the cancelling party is always the client -- never
    # caller-supplied, unlike payments_flow.refund_booking's admin-only override.
    payment = (
        db.query(Payment)
        .filter(Payment.booking_id == booking_id)
        .order_by(Payment.created_at.desc())
        .first()
    )
    amount_paid = payment.amount if payment else Decimal("0")

    refund_amount = apply_cancellation(
        booking=b,
        cancelled_by=current,
        cancelled_by_party="client",
        reason=payload.reason,
        amount_paid=amount_paid,
        schedule_start=schedule.start_time if schedule else None,
    )

    # If this booking was paid through an automated provider (Flow/demo, not the manual voucher
    # path), attempt an automated refund the same way payments_flow.refund_booking does -- a
    # traveler cancelling a demo- or Flow-paid booking should see an instant refund, not "pending
    # admin action". Falls through to the manual queue if there's no such payment, or the
    # provider itself reports failure (e.g. insufficient vendor balance).
    auto_refunded = False
    if payment and payment.status == "succeeded" and payment.provider:
        selling_company_id = resolve_selling_company_id(db, b)
        account = get_payment_account(db, selling_company_id, payment.provider) if selling_company_id else None
        if account:
            result = get_provider(account).refund(payment.provider_ref, refund_amount)
            if result.success:
                b.refund_status = "succeeded"
                b.refund_reference = result.provider_refund_ref
                payment.status = "refunded" if b.cancellation_fee == 0 else "partially_refunded"
                auto_refunded = True

    if not auto_refunded:
        # No payment gateway to call for the manual voucher path -- any amount owed back has to
        # be returned by the vendor outside the platform, tracked the same way a Flow/demo
        # provider failure is (app.api.payments_flow's manual refund queue), so it surfaces on
        # the same admin screen.
        b.refund_status = "manual" if refund_amount > 0 else "not_required"

    db.add(b)
    db.commit()
    db.refresh(b)
    return b

@router.patch("/bookings/{booking_id}/participants/{participant_id}")
def edit_participant(booking_id: uuid.UUID, participant_id: str, updates: dict, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    booking = db.query(Booking).filter(Booking.id == booking_id, Booking.user_id == current_user.id).first()
    if not booking:
        raise HTTPException(404, "Booking not found")
    updated = False
    for participant in booking.participants:
        if participant['id'] == participant_id:
            participant.update(updates)
            updated = True
            # Log de auditoría aquí con los datos viejos y nuevos
    if updated:
        db.commit()
    else:
        raise HTTPException(404, "Participant not found")
    return booking