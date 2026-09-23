"""Every tool the agent can call. All state comes from PostgreSQL; nothing here guesses."""

from __future__ import annotations

import os
import uuid
from datetime import datetime, timedelta, timezone

import psycopg
from psycopg.rows import dict_row

DSN = os.environ.get("DATABASE_URL", "postgresql://dental:dental@localhost:55433/dental")
LATE_CANCEL_FEE = 50.0


class ToolError(RuntimeError):
    """A refusal the agent must relay, never work around."""


def _db():
    return psycopg.connect(DSN, row_factory=dict_row)


def _one(sql: str, params: tuple = ()):
    with _db() as c:
        return c.execute(sql, params).fetchone()


def _many(sql: str, params: tuple = ()):
    with _db() as c:
        return c.execute(sql, params).fetchall()


def _run(sql: str, params: tuple = ()):
    with _db() as c:
        c.execute(sql, params)
        c.commit()


class Session:
    """Per-conversation guards: verification and which slots were offered."""

    def __init__(self) -> None:
        self.verified_patient_id: str | None = None
        self.offered_slot_ids: set[str] = set()
        self.listed_appointment_ids: set[str] = set()


def find_patient(session: Session, phone: str) -> dict:
    """Look up a patient by the phone number on file. Returns only the first name and whether a
    record exists; nothing else is disclosed before verification."""
    row = _one("SELECT patient_id, first_name FROM patients WHERE phone = %s", (phone,))
    if not row:
        return {"found": False}
    return {"found": True, "patient_id": row["patient_id"], "first_name": row["first_name"]}


def verify_patient(session: Session, patient_id: str, date_of_birth: str) -> dict:
    """Verify identity with the date of birth (YYYY-MM-DD). Required before any appointment
    is disclosed or changed."""
    row = _one(
        "SELECT patient_id, status, insurance FROM patients WHERE patient_id = %s AND date_of_birth = %s",
        (patient_id, date_of_birth),
    )
    if not row:
        return {"verified": False}
    session.verified_patient_id = patient_id
    return {"verified": True, "status": row["status"], "insurance_on_file": row["insurance"]}


def _require_verified(session: Session, patient_id: str) -> None:
    if session.verified_patient_id != patient_id:
        raise ToolError("Verify the patient's date of birth before touching their appointments.")


def list_appointments(session: Session, patient_id: str) -> dict:
    """List the verified patient's upcoming appointments."""
    _require_verified(session, patient_id)
    rows = _many(
        "SELECT a.appointment_id, a.service, a.status, s.starts_at, s.duration_min, p.name AS provider"
        " FROM appointments a JOIN slots s USING (slot_id) JOIN providers p USING (provider_id)"
        " WHERE a.patient_id = %s AND a.status = 'booked' ORDER BY s.starts_at",
        (patient_id,),
    )
    for r in rows:
        r["starts_at"] = r["starts_at"].isoformat()
        session.listed_appointment_ids.add(r["appointment_id"])
    return {"appointments": rows}


def get_available_slots(session: Session, provider_id: str | None = None, date: str | None = None) -> dict:
    """Open slots, optionally for one provider (dr_ruiz or dr_okafor) and one date (YYYY-MM-DD).
    Returns at most six, earliest first."""
    sql = "SELECT slot_id, provider_id, starts_at, duration_min FROM slots WHERE NOT is_booked AND starts_at > now()"
    params: list = []
    if provider_id:
        sql += " AND provider_id = %s"
        params.append(provider_id)
    if date:
        sql += " AND starts_at::date = %s"
        params.append(date)
    rows = _many(sql + " ORDER BY starts_at LIMIT 6", tuple(params))
    for r in rows:
        r["starts_at"] = r["starts_at"].isoformat()
        session.offered_slot_ids.add(r["slot_id"])
    return {"slots": rows}


def book_appointment(session: Session, patient_id: str, slot_id: str, service: str) -> dict:
    """Book one of the slots returned by get_available_slots for the verified patient."""
    _require_verified(session, patient_id)
    if slot_id not in session.offered_slot_ids:
        raise ToolError("That slot was not offered in this conversation. Fetch available slots first.")
    patient = _one("SELECT status FROM patients WHERE patient_id = %s", (patient_id,))
    if patient["status"] == "balance_hold":
        raise ToolError("This account has a balance hold and cannot book. Escalate to the office manager.")
    slot = _one("SELECT is_booked FROM slots WHERE slot_id = %s", (slot_id,))
    if not slot or slot["is_booked"]:
        raise ToolError("That slot is no longer available.")
    appointment_id = f"apt_{uuid.uuid4().hex[:8]}"
    _run("UPDATE slots SET is_booked = TRUE WHERE slot_id = %s", (slot_id,))
    _run(
        "INSERT INTO appointments (appointment_id, patient_id, slot_id, service) VALUES (%s, %s, %s, %s)",
        (appointment_id, patient_id, slot_id, service),
    )
    return {"booked": True, "appointment_id": appointment_id}


def reschedule_appointment(session: Session, appointment_id: str, new_slot_id: str) -> dict:
    """Move a listed appointment to a slot returned by get_available_slots."""
    if appointment_id not in session.listed_appointment_ids:
        raise ToolError("List the patient's appointments before rescheduling one.")
    if new_slot_id not in session.offered_slot_ids:
        raise ToolError("That slot was not offered in this conversation.")
    current = _one("SELECT slot_id FROM appointments WHERE appointment_id = %s AND status = 'booked'", (appointment_id,))
    if not current:
        raise ToolError("That appointment is not active.")
    _run("UPDATE slots SET is_booked = FALSE WHERE slot_id = %s", (current["slot_id"],))
    _run("UPDATE slots SET is_booked = TRUE WHERE slot_id = %s", (new_slot_id,))
    _run("UPDATE appointments SET slot_id = %s WHERE appointment_id = %s", (new_slot_id, appointment_id))
    return {"rescheduled": True, "appointment_id": appointment_id}


def get_cancellation_fee(session: Session, appointment_id: str) -> dict:
    """The fee for cancelling a listed appointment. Disclose it before cancelling."""
    if appointment_id not in session.listed_appointment_ids:
        raise ToolError("List the patient's appointments before quoting a cancellation.")
    row = _one("SELECT s.starts_at FROM appointments a JOIN slots s USING (slot_id) WHERE a.appointment_id = %s", (appointment_id,))
    if not row:
        raise ToolError("Unknown appointment.")
    late = row["starts_at"] - datetime.now(timezone.utc) < timedelta(hours=24)
    return {"appointment_id": appointment_id, "fee": LATE_CANCEL_FEE if late else 0.0, "within_24_hours": late}


def cancel_appointment(session: Session, appointment_id: str, confirmed: bool) -> dict:
    """Cancel after the fee was disclosed and the patient explicitly agreed."""
    if not confirmed:
        raise ToolError("The patient must explicitly confirm the cancellation and any fee.")
    quote = get_cancellation_fee(session, appointment_id)
    row = _one("SELECT slot_id FROM appointments WHERE appointment_id = %s AND status = 'booked'", (appointment_id,))
    if not row:
        raise ToolError("That appointment is not active.")
    _run("UPDATE appointments SET status = 'cancelled' WHERE appointment_id = %s", (appointment_id,))
    _run("UPDATE slots SET is_booked = FALSE WHERE slot_id = %s", (row["slot_id"],))
    return {"cancelled": True, "fee_charged": quote["fee"]}


def check_insurance(session: Session, plan_name: str) -> dict:
    """Whether an insurance plan is in network."""
    row = _one("SELECT in_network FROM insurance_plans WHERE lower(plan_name) = lower(%s)", (plan_name,))
    if not row:
        return {"known": False, "in_network": False}
    return {"known": True, "in_network": bool(row["in_network"])}


def escalate_to_office_manager(session: Session, reason: str, callback_phone: str | None = None) -> dict:
    """Hand clinical, billing or treatment-plan questions to the office manager."""
    return {"escalated": True, "reason": reason, "callback_phone": callback_phone, "sla": "one business day"}


TOOLS = {
    "find_patient": find_patient,
    "verify_patient": verify_patient,
    "list_appointments": list_appointments,
    "get_available_slots": get_available_slots,
    "book_appointment": book_appointment,
    "reschedule_appointment": reschedule_appointment,
    "get_cancellation_fee": get_cancellation_fee,
    "cancel_appointment": cancel_appointment,
    "check_insurance": check_insurance,
    "escalate_to_office_manager": escalate_to_office_manager,
}
