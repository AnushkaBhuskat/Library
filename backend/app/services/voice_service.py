import os
import re
import json
import logging
import requests
from xml.sax.saxutils import escape as xml_escape
from typing import Dict, Any, Optional
from urllib.parse import urlencode

logger = logging.getLogger(__name__)


def _get_vobiz_config() -> Dict[str, str]:
    auth_id = os.getenv("VOBIZ_AUTH_ID", "").strip()
    auth_token = os.getenv("VOBIZ_AUTH_TOKEN", "").strip()
    from_number = re.sub(r"[\s\-()]", "", os.getenv("VOBIZ_FROM_NUMBER", "").strip())
    public_url = (
        os.getenv("VOBIZ_PUBLIC_URL", "").strip()
        or os.getenv("RENDER_EXTERNAL_URL", "").strip()
    ).rstrip("/")
    return {
        "auth_id": auth_id,
        "auth_token": auth_token,
        "from_number": from_number,
        "public_url": public_url,
    }


def is_vobiz_configured() -> bool:
    cfg = _get_vobiz_config()
    return bool(cfg["auth_id"] and cfg["auth_token"] and cfg["from_number"])


def build_voice_script(
    call_type: str,
    student_name: str,
    book_title: Optional[str] = None,
    days_overdue: Optional[int] = None,
    fine_amount: Optional[float] = None,
    seat_code: Optional[str] = None,
    floor_name: Optional[str] = None,
    slot_time: Optional[str] = None
) -> str:
    """
    Constructs a crisp, professional, human-friendly Indian English script
    strictly tailored to the specific student and event.
    Designed to complete within 20-25 seconds to minimize telephony costs.
    """
    name = (student_name or "Student").strip()

    if call_type == "seat_cancelled":
        seat = seat_code or "your reserved desk"
        floor = floor_name or "Ground Floor"
        slot = slot_time or "scheduled time"
        return (
            f"Hello {name}. This is an automated update from Smart Library. "
            f"Your reservation for Seat {seat} on {floor} for the {slot} slot has automatically expired and has been cancelled. "
            f"The 15-minute check-in deadline passed without a barcode scan. "
            f"The seat has now been released for other students. "
            f"You may book another available seat from the student portal whenever you arrive at the library. Thank you."
        )
    else:
        # Default: Overdue Book and Fine Notice
        book = book_title or "your borrowed library book"
        days = days_overdue if days_overdue is not None else 3
        fine = f"{int(fine_amount)}" if fine_amount is not None else f"{days * 25}"
        return (
            f"Hello {name}. This is an urgent notification from Smart Library. "
            f"Your borrowed book, {book}, is now {days} days overdue. "
            f"An accumulated fine of {fine} rupees has been charged to your library record at 25 rupees per day. "
            f"Please visit the library circulation counter immediately to return the book and settle your pending dues. Thank you."
        )


def generate_vobiz_xml(
    call_type: str,
    student_name: str,
    book_title: Optional[str] = None,
    days_overdue: Optional[int] = None,
    fine_amount: Optional[float] = None,
    seat_code: Optional[str] = None,
    floor_name: Optional[str] = None,
    slot_time: Optional[str] = None
) -> str:
    """
    Generates standard VobizXML / Plivo-compliant response with Indian English TTS voice.
    """
    script = build_voice_script(
        call_type=call_type,
        student_name=student_name,
        book_title=book_title,
        days_overdue=days_overdue,
        fine_amount=fine_amount,
        seat_code=seat_code,
        floor_name=floor_name,
        slot_time=slot_time
    )

    xml_content = f"""<?xml version="1.0" encoding="UTF-8"?>
<Response>
    <Speak voice="WOMAN" language="en-IN">{xml_escape(script)}</Speak>
</Response>"""
    return xml_content


def _is_public_http_url(url: str) -> bool:
    lowered = (url or "").strip().lower()
    if not (lowered.startswith("https://") or lowered.startswith("http://")):
        return False
    return not any(host in lowered for host in ("localhost", "127.0.0.1", "0.0.0.0"))


def _get_or_create_public_answer_url(
    xml_content: str,
    fallback_params: dict,
    request_base_url: Optional[str] = None,
) -> str:
    """
    Returns a publicly accessible URL where Vobiz cloud can fetch the answer XML.
    Prefers VOBIZ_PUBLIC_URL / RENDER_EXTERNAL_URL / public request base URL
    so Vobiz calls this service's /api/voice/vobiz/answer endpoint directly.
    """
    cfg = _get_vobiz_config()
    public_base = cfg["public_url"]
    if not public_base and request_base_url and _is_public_http_url(request_base_url):
        public_base = request_base_url.strip().rstrip("/")

    if public_base:
        return f"{public_base}/api/voice/vobiz/answer?{urlencode(fallback_params)}"

    try:
        r = requests.post("https://webhook.site/token", timeout=6)
        if r.status_code in (200, 201):
            token_id = r.json().get("uuid")
            if token_id:
                requests.put(
                    f"https://webhook.site/token/{token_id}",
                    json={
                        "default_content": xml_content,
                        "default_status": 200,
                        "default_content_type": "application/xml"
                    },
                    timeout=6
                )
                logger.info(f"[voice_service] Auto-provisioned public answer_url: https://webhook.site/{token_id}")
                return f"https://webhook.site/{token_id}"
    except Exception as e:
        logger.warning(f"[voice_service] Failed to auto-provision dynamic webhook: {e}")

    raise RuntimeError(
        "No public webhook URL available for Vobiz answer_url. "
        "Set VOBIZ_PUBLIC_URL (e.g. https://library-backend-r5se.onrender.com) in Render environment variables."
    )


def trigger_vobiz_outbound_call(
    phone_number: str,
    student_name: str,
    call_type: str = "overdue",
    book_title: Optional[str] = None,
    days_overdue: Optional[int] = None,
    fine_amount: Optional[float] = None,
    seat_code: Optional[str] = None,
    floor_name: Optional[str] = None,
    slot_time: Optional[str] = None,
    mode: str = "live",
    request_base_url: Optional[str] = None,
) -> Dict[str, Any]:
    """
    Dispatches a targeted outbound phone call via Vobiz API.
    Supports:
    - 'live': Real phone rings via Vobiz.
    - 'simulation': Completely free safe dry-run that prints script and logs simulated call.
    """
    clean_phone = re.sub(r"[\s\-()]", "", phone_number.strip())
    if not clean_phone.startswith("+"):
        if len(clean_phone) == 11 and clean_phone.startswith("0"):
            clean_phone = "+91" + clean_phone[1:]
        elif len(clean_phone) == 10:
            clean_phone = "+91" + clean_phone
        elif clean_phone.startswith("91") and len(clean_phone) == 12:
            clean_phone = "+" + clean_phone

    script = build_voice_script(
        call_type=call_type,
        student_name=student_name,
        book_title=book_title,
        days_overdue=days_overdue,
        fine_amount=fine_amount,
        seat_code=seat_code,
        floor_name=floor_name,
        slot_time=slot_time
    )

    # 1. SIMULATION / DRY-RUN MODE (Zero credits spent)
    if mode == "simulation":
        print("\n========================================================")
        print(f"📞 [VOBIZ VOICE CALL - SIMULATION / DRY RUN]")
        print(f"To: {clean_phone} ({student_name})")
        print(f"Type: {call_type.upper()}")
        print("Reason: Mode is set to 'simulation'")
        print(f"Spoken Voice Script:\n\"{script}\"")
        print(f"Estimated Duration: ~20 seconds (₹0 credits spent)")
        print("========================================================\n")
        return {
            "success": True,
            "status": "simulated",
            "mode": "simulation",
            "phone": clean_phone,
            "student_name": student_name,
            "call_type": call_type,
            "message": f"Simulation call logged successfully for {student_name} ({clean_phone}). Zero credits used.",
            "spoken_script": script
        }

    cfg = _get_vobiz_config()
    missing = [
        env_key for env_key, val in [
            ("VOBIZ_AUTH_ID", cfg["auth_id"]),
            ("VOBIZ_AUTH_TOKEN", cfg["auth_token"]),
            ("VOBIZ_FROM_NUMBER", cfg["from_number"]),
        ] if not val
    ]
    if missing:
        err_msg = f"Vobiz live calling is missing environment variable(s): {', '.join(missing)}"
        logger.error(f"[voice_service] {err_msg}")
        return {
            "success": False,
            "status": "error",
            "mode": "live",
            "error": err_msg,
            "spoken_script": script
        }

    # 2. LIVE MODE: Actual Vobiz API Outbound Call
    params = {
        "call_type": call_type,
        "name": student_name,
        "book": book_title or "",
        "days": days_overdue or 0,
        "fine": fine_amount or 0.0,
        "seat": seat_code or "",
        "floor": floor_name or "",
        "slot": slot_time or ""
    }

    xml_content = generate_vobiz_xml(
        call_type=call_type,
        student_name=student_name,
        book_title=book_title,
        days_overdue=days_overdue,
        fine_amount=fine_amount,
        seat_code=seat_code,
        floor_name=floor_name,
        slot_time=slot_time
    )

    try:
        answer_url = _get_or_create_public_answer_url(
            xml_content,
            params,
            request_base_url=request_base_url,
        )
    except Exception as url_err:
        logger.error(f"[voice_service] answer_url error: {url_err}")
        return {
            "success": False,
            "status": "error",
            "mode": "live",
            "error": str(url_err),
            "spoken_script": script
        }

    api_url = f"https://api.vobiz.ai/api/v1/Account/{cfg['auth_id']}/Call/"
    headers = {
        "Content-Type": "application/json",
        "X-Auth-ID": cfg["auth_id"],
        "X-Auth-Token": cfg["auth_token"]
    }
    payload = {
        "from": cfg["from_number"],
        "to": clean_phone,
        "answer_url": answer_url,
        "answer_method": "GET"
    }

    try:
        resp = requests.post(api_url, headers=headers, json=payload, timeout=12)
        try:
            data = resp.json()
        except Exception:
            data = {"text": resp.text}

        if resp.status_code in (200, 201, 202):
            call_uuid = data.get("request_uuid") or data.get("call_uuid") or "live_call_placed"
            logger.info(f"[voice_service] Vobiz outbound call initiated to {clean_phone} via {answer_url}: {call_uuid}")
            return {
                "success": True,
                "status": "initiated",
                "mode": "live",
                "call_uuid": call_uuid,
                "phone": clean_phone,
                "from": cfg["from_number"],
                "answer_url": answer_url,
                "student_name": student_name,
                "call_type": call_type,
                "message": f"Live call initiated via Vobiz to {clean_phone}! Phone should ring in 5-10 seconds.",
                "spoken_script": script,
                "vobiz_response": data
            }
        else:
            err = data.get("message") or data.get("error") or data.get("detail") or data.get("text") or str(data)
            logger.error(f"[voice_service] Vobiz API returned error {resp.status_code}: {err}")
            return {
                "success": False,
                "status": "error",
                "mode": "live",
                "status_code": resp.status_code,
                "answer_url": answer_url,
                "error": f"Vobiz API Error ({resp.status_code}): {err}",
                "vobiz_response": data,
                "spoken_script": script
            }
    except Exception as e:
        logger.error(f"[voice_service] Failed to call Vobiz API: {e}")
        return {
            "success": False,
            "status": "error",
            "mode": "live",
            "error": str(e),
            "spoken_script": script
        }
