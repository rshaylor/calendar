"""Paired displays (e.g. Pimoroni Presto) talking to Family Hub over the LAN.

Two surfaces live here:

* ``admin_router`` — mounted on the main app under /api/devices. Reached only
  through HA Ingress, so it's already behind HA auth. Used by Settings →
  Devices to claim a pairing code, rename, and revoke devices.

* ``device_app`` — a separate FastAPI app served on its own port (see
  serve.py / config.yaml ``ports``). It exposes ONLY the small device API and
  requires a paired device's bearer token on everything except /health and
  /device/register. The full Family Hub API is never reachable on this port.

Pairing:
  1. Device: POST /device/register        -> {token, code, expires_in}
  2. Device shows the code and polls GET /device/status (Bearer token).
  3. Human: Settings → Devices → enters code -> POST /api/devices/claim
  4. Device's next /device/status returns paired=true; it starts fetching
     /device/today.
"""
from __future__ import annotations

import hashlib
import logging
import os
import secrets
import unicodedata
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, FastAPI, Header, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from . import models
from .db import get_db
from .routers import calendar as calendar_router
from .routers import chores as chores_router
from .routers import family as family_router
from .routers import rewards as rewards_router
from .routers import weather as weather_router

log = logging.getLogger("devices")

PAIRING_TTL = timedelta(minutes=15)
MAX_PENDING = 20
# No 0/O, 1/I/L, so codes are easy to read off a small screen.
CODE_ALPHABET = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"
CODE_LEN = 6
REFRESH_SECONDS = 60


# ---------- helpers ----------

def _now() -> datetime:
    return datetime.now(timezone.utc)


def _naive_utc(dt: datetime) -> datetime:
    """SQLite hands back naive datetimes; normalise for comparisons."""
    if dt.tzinfo is not None:
        dt = dt.astimezone(timezone.utc).replace(tzinfo=None)
    return dt


def _hash_token(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def _new_code(db: Session) -> str:
    for _ in range(20):
        code = "".join(secrets.choice(CODE_ALPHABET) for _ in range(CODE_LEN))
        if not db.query(models.Device).filter_by(pair_code=code).first():
            return code
    raise HTTPException(status_code=503, detail="Couldn't allocate a pairing code")


def normalize_code(code: str) -> str:
    return "".join(ch for ch in code.upper() if ch.isalnum())


def format_code(code: str) -> str:
    return f"{code[:3]}-{code[3:]}" if len(code) == CODE_LEN else code


def _purge_expired(db: Session) -> None:
    cutoff = _naive_utc(_now() - PAIRING_TTL)
    (
        db.query(models.Device)
        .filter(models.Device.paired.is_(False), models.Device.created_at < cutoff)
        .delete(synchronize_session=False)
    )
    db.commit()


def local_tz() -> ZoneInfo | timezone:
    # The HA Supervisor sets TZ in add-on containers to the HA instance's zone.
    name = os.environ.get("TZ", "").strip()
    if name:
        try:
            return ZoneInfo(name)
        except Exception:
            log.warning("Unknown TZ %r, falling back to UTC", name)
    return timezone.utc


def ascii_text(value: str | None) -> str:
    """Best-effort ASCII for small bitmap fonts: 'Zoë 🎂' -> 'Zoe'."""
    if not value:
        return ""
    decomposed = unicodedata.normalize("NFKD", value)
    out = decomposed.encode("ascii", "ignore").decode("ascii")
    return " ".join(out.split())


def latin_text(value: str | None) -> str:
    """Keep Latin-1 + Latin Extended-A (what Presto's vector font has): 'Zoë 🎂' -> 'Zoë'."""
    if not value:
        return ""
    composed = unicodedata.normalize("NFC", value)
    out = "".join(ch for ch in composed if ord(ch) <= 0x17F)
    return " ".join(out.split())


def _text_fn(charset: str):
    if charset == "latin":
        return latin_text
    if charset == "ascii":
        return ascii_text
    return lambda s: s or ""


# ---------- admin API (behind HA Ingress) ----------

class DeviceRead(BaseModel):
    id: int
    name: str
    paired_at: datetime | None
    last_seen_at: datetime | None


class ClaimBody(BaseModel):
    code: str = Field(min_length=1, max_length=20)
    name: str | None = Field(default=None, max_length=60)


class RenameBody(BaseModel):
    name: str = Field(min_length=1, max_length=60)


admin_router = APIRouter(prefix="/devices", tags=["devices"])


@admin_router.get("", response_model=list[DeviceRead])
def list_devices(db: Session = Depends(get_db)):
    return (
        db.query(models.Device)
        .filter(models.Device.paired.is_(True))
        .order_by(models.Device.id)
        .all()
    )


@admin_router.post("/claim", response_model=DeviceRead, status_code=201)
def claim_device(payload: ClaimBody, db: Session = Depends(get_db)):
    _purge_expired(db)
    code = normalize_code(payload.code)
    device = (
        db.query(models.Device)
        .filter(models.Device.pair_code == code, models.Device.paired.is_(False))
        .first()
    )
    if not device:
        raise HTTPException(
            status_code=404,
            detail="No display is waiting with that code. Check it, or restart the display for a new one.",
        )
    device.paired = True
    device.pair_code = None
    device.paired_at = _now()
    if payload.name and payload.name.strip():
        device.name = payload.name.strip()
    db.commit()
    db.refresh(device)
    return device


@admin_router.patch("/{device_id}", response_model=DeviceRead)
def rename_device(device_id: int, payload: RenameBody, db: Session = Depends(get_db)):
    device = db.get(models.Device, device_id)
    if not device or not device.paired:
        raise HTTPException(status_code=404, detail="Not found")
    device.name = payload.name.strip()
    db.commit()
    db.refresh(device)
    return device


@admin_router.delete("/{device_id}", status_code=204)
def revoke_device(device_id: int, db: Session = Depends(get_db)):
    device = db.get(models.Device, device_id)
    if not device:
        raise HTTPException(status_code=404, detail="Not found")
    db.delete(device)
    db.commit()


# ---------- device API (LAN port) ----------

class RegisterBody(BaseModel):
    name: str | None = Field(default=None, max_length=60)


class ToggleBody(BaseModel):
    member_id: int


def _device_from_token(
    authorization: str | None = Header(default=None),
    db: Session = Depends(get_db),
) -> models.Device:
    if not authorization or not authorization.lower().startswith("bearer "):
        raise HTTPException(status_code=401, detail="Missing token")
    token = authorization.split(" ", 1)[1].strip()
    device = db.query(models.Device).filter_by(token_hash=_hash_token(token)).first()
    if not device:
        # Unknown, revoked, or an expired pairing: the device should re-register.
        raise HTTPException(status_code=401, detail="Unknown device")
    if not device.paired and _naive_utc(device.created_at) < _naive_utc(_now() - PAIRING_TTL):
        db.delete(device)
        db.commit()
        raise HTTPException(status_code=401, detail="Pairing code expired")
    now = _now()
    if device.last_seen_at is None or _naive_utc(device.last_seen_at) < _naive_utc(now - timedelta(seconds=30)):
        device.last_seen_at = now
        db.commit()
    return device


def _paired_device(device: models.Device = Depends(_device_from_token)) -> models.Device:
    if not device.paired:
        raise HTTPException(status_code=403, detail="Not paired yet")
    return device


def _event_dict(ev, tz, charset: str) -> dict:
    text = _text_fn(charset)
    start = ev.start_at.astimezone(tz)
    end = ev.end_at.astimezone(tz)
    return {
        "title": text(ev.summary),
        "all_day": ev.all_day,
        "start": "" if ev.all_day else start.strftime("%H:%M"),
        "end": "" if ev.all_day else end.strftime("%H:%M"),
        "color": ev.color,
        "member": ev.member_id,
        "location": text(ev.location) or None,
    }


def _events_for_day(db: Session, day: date, tz, charset: str) -> list[dict]:
    start = datetime.combine(day, datetime.min.time(), tzinfo=tz)
    end = start + timedelta(days=1)
    try:
        events = calendar_router.list_events(
            days=None,
            from_date=start.isoformat(),
            to_date=end.isoformat(),
            db=db,
        )
    except Exception:
        log.exception("couldn't load events for device")
        return []
    out = []
    for ev in events:
        if ev.all_day:
            # All-day events are dated, not timed: keep only those that cover `day`.
            if not (ev.start_at.date() <= day < ev.end_at.date()):
                continue
        elif ev.end_at <= start or ev.start_at >= end:
            continue
        out.append(_event_dict(ev, tz, charset))
    out.sort(key=lambda e: (not e["all_day"], e["start"]))
    return out


def _chore_is_today(chore: dict, js_dow: int) -> bool:
    if chore["recurrence"] in ("none", "daily"):
        return True
    if chore["recurrence"] == "weekdays":
        return js_dow in (chore["weekdays"] or [])
    return False


_TOD_ORDER = {"morning": 0, "afternoon": 1, "evening": 2, None: 3}


def build_today(db: Session, charset: str = "ascii") -> dict:
    text = _text_fn(charset)
    tz = local_tz()
    now = datetime.now(tz)
    today = now.date()
    js_dow = (today.weekday() + 1) % 7  # Python Mon=0 -> JS Sun=0

    members = db.query(models.FamilyMember).order_by(models.FamilyMember.id).all()
    member_rows = [
        {
            "id": m.id,
            "name": text(m.name),
            "color": m.color,
            "kid": bool(m.is_kid),
            "stars": rewards_router._balance(db, m.id),
        }
        for m in members
    ]

    chores = []
    for c in db.query(models.Chore).order_by(models.Chore.id).all():
        s = chores_router._serialize(c, db)
        if not _chore_is_today(s, js_dow) or not s["assignees"]:
            continue
        done_by = set(s["done_today_by"])
        chores.append(
            {
                "id": s["id"],
                "name": text(s["name"]),
                "stars": s["star_value"],
                "tod": s["time_of_day"],
                "who": [{"id": a.id, "done": a.id in done_by} for a in s["assignees"]],
            }
        )
    chores.sort(key=lambda c: (_TOD_ORDER.get(c["tod"], 3), c["id"]))

    weather = None
    try:
        w = weather_router.get_weather()
        if w.get("configured") and "temperature" in w:
            weather = {"temp": w["temperature"], "label": w["label"], "code": w["code"]}
    except Exception:
        log.exception("weather for device failed")

    return {
        "family": text(family_router._get_name(db)),
        "time": now.strftime("%H:%M"),
        "date": f"{now:%A} {now.day} {now:%B}",
        # Local wall-clock seconds since 1970, so the device can set its RTC
        # without NTP or timezone rules of its own.
        "local_epoch": int(now.replace(tzinfo=timezone.utc).timestamp()),
        "refresh": REFRESH_SECONDS,
        "weather": weather,
        "members": member_rows,
        "today": _events_for_day(db, today, tz, charset),
        "tomorrow": _events_for_day(db, today + timedelta(days=1), tz, charset),
        "chores": chores,
    }


device_app = FastAPI(title="Family Hub device API", docs_url=None, redoc_url=None, openapi_url=None)


@device_app.get("/health")
def device_health():
    return {"status": "ok"}


@device_app.post("/device/register", status_code=201)
def register(payload: RegisterBody | None = None, db: Session = Depends(get_db)):
    _purge_expired(db)
    pending = db.query(models.Device).filter(models.Device.paired.is_(False)).count()
    if pending >= MAX_PENDING:
        raise HTTPException(status_code=429, detail="Too many displays waiting to pair")
    token = secrets.token_urlsafe(32)
    code = _new_code(db)
    name = (payload.name.strip() if payload and payload.name else "") or "Display"
    db.add(models.Device(name=name, token_hash=_hash_token(token), pair_code=code))
    db.commit()
    return {
        "token": token,
        "code": format_code(code),
        "expires_in": int(PAIRING_TTL.total_seconds()),
    }


@device_app.get("/device/status")
def device_status(device: models.Device = Depends(_device_from_token)):
    if device.paired:
        return {"paired": True, "name": device.name}
    return {"paired": False, "code": format_code(device.pair_code or "")}


@device_app.get("/device/today")
def device_today(
    charset: str = Query(default="ascii", pattern="^(ascii|latin|full)$"),
    device: models.Device = Depends(_paired_device),
    db: Session = Depends(get_db),
):
    """charset: 'ascii' for bitmap fonts, 'latin' for Presto's vector font, 'full' for anything else."""
    return build_today(db, charset=charset)


@device_app.post("/device/chores/{chore_id}/toggle")
def device_toggle_chore(
    chore_id: int,
    payload: ToggleBody,
    device: models.Device = Depends(_paired_device),
    db: Session = Depends(get_db),
):
    chore = db.get(models.Chore, chore_id)
    if not chore:
        raise HTTPException(status_code=404, detail="Chore not found")
    if payload.member_id not in {a.id for a in chore.assignees}:
        raise HTTPException(status_code=400, detail="Member isn't assigned to this chore")
    done_by = chores_router._serialize(chore, db)["done_today_by"]
    if payload.member_id in done_by:
        chores_router.uncomplete_chore_today(chore_id, payload.member_id, db=db)
        done = False
    else:
        from .schemas import ChoreCompletionCreate

        chores_router.complete_chore(
            chore_id, ChoreCompletionCreate(member_id=payload.member_id), db=db
        )
        done = True
    return {
        "chore_id": chore_id,
        "member_id": payload.member_id,
        "done": done,
        "stars": rewards_router._balance(db, payload.member_id),
    }
