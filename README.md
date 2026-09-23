# Riverside Dental chat agent

A small production-shaped chat agent for a dental practice. Patients message it to book,
reschedule or cancel appointments, ask about opening hours and insurance, and get routed to
the office manager for anything clinical or billing related.

It exposes an OpenAI-compatible endpoint at `POST /v1/chat/completions` and a `GET /health`
probe. Gemini drives the conversation and calls the tools in `tools.py`; every tool reads or
writes the PostgreSQL database seeded from `db/`. The agent never invents an appointment,
a slot or a price: those only come from tool results.

## What is enforced in code

- Appointments are disclosed or changed only after the caller's date of birth matches the
  patient record (`find_patient` then `verify_patient`).
- A slot can only be booked if it was returned by `get_available_slots` in this conversation.
- Cancelling within 24 hours of the appointment carries a 50 dollar fee that the tool reports
  and the agent must disclose before `cancel_appointment` is called with `confirmed=true`.
- No appointments on Sundays; the slot table simply has none.
- Clinical questions, billing disputes and treatment plans go to `escalate_to_office_manager`.

## Run it

```bash
cp .env.example .env
# set GEMINI_API_KEY
docker compose up --build --wait
curl -s localhost:18080/health
curl -s localhost:18080/v1/chat/completions -H 'content-type: application/json' \
  -d '{"messages":[{"role":"user","content":"Hi, I need to move my cleaning next week"}]}'
```

Seeded patients: Dana Whitfield (+14155550101, DOB 1988-04-12), Marcus Lee (+14155550102,
DOB 1975-11-30, has an appointment tomorrow so cancelling costs a fee), Priya Nair
(+14155550103, DOB 1992-07-08, out-of-network insurance).
