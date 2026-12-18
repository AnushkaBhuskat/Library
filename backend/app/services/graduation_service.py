import re
import uuid
from datetime import date, datetime, timezone
from typing import Any, Dict, List, Optional, Tuple

from sqlalchemy import func, or_
from sqlalchemy.orm import Session

from ..models import Notification, SeatReservation, User
from ..utils.library_schedule import IST

INACTIVE_STATUSES = {"GRADUATED", "INACTIVE", "DEACTIVATED", "REMOVED"}
DEFAULT_GRADUATION_MONTH = 7  # July 1 marks completion of the academic year ending in June
DEFAULT_GRADUATION_DAY = 1

# Ordered from most specific (PG / 5-year / 3-year) to general 4-year programs.
_DURATION_RULES: List[Tuple[int, Tuple[str, ...]]] = [
    (2, (
        r"\bmba\b",
        r"master\s+of\s+business",
        r"\bm\.?\s*tech\b",
        r"\bm\.?\s*e\b",
        r"\bmca\b",
        r"\bm\.?\s*sc\b",
        r"\bm\.?\s*com\b",
        r"\bm\.?\s*a\b",
        r"\bpost\s*graduate\b",
        r"\bpg\b",
    )),
    (5, (
        r"\bb\.?\s*arch\b",
        r"\bmbbs\b",
        r"\bph\.?\s*d\b",
        r"\bintegrated\b",
        r"\bllb\b",
    )),
    (3, (
        r"\bbca\b",
        r"\bbba\b",
        r"\bb\.?\s*sc\b",
        r"\bb\.?\s*com\b",
        r"\bb\.?\s*a\b",
        r"\bdiploma\b",
        r"\bpolytechnic\b",
    )),
    (4, (
        r"\bb\.?\s*tech\b",
        r"\bb\.?\s*e\b",
        r"\bb\.?\s*pharm\b",
        r"\bcse\b",
        r"\bcomputer\b",
        r"\binformation\s+technology\b",
        r"\bit\b",
        r"\bentc\b",
        r"\belectronics\b",
        r"\belectrical\b",
        r"\bmechanical\b",
        r"\bcivil\b",
        r"\bengineering\b",
    )),
]

DEPARTMENT_DEFAULT_DURATIONS: Dict[str, int] = {
    "Computer Science and Engineering": 4,
    "Information Technology": 4,
    "Electronics and Telecommunication": 4,
    "Electrical Engineering": 4,
    "Mechanical Engineering": 4,
    "Civil Engineering": 4,
    "MBA": 2,
    "MCA": 2,
    "M.Tech": 2,
    "BCA": 3,
    "BBA": 3,
    "B.Sc": 3,
    "Diploma": 3,
    "B.Arch": 5,
}


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def today_ist() -> date:
    return datetime.now(IST).date()


def is_student_role(user: Optional[User]) -> bool:
    if not user:
        return False
    return (user.role or "student").strip().lower() in ("student", "user")


def is_user_active(user: Optional[User]) -> bool:
    if not user:
        return False
    normalized = (user.status or "ACTIVE").strip().upper()
    return normalized == "ACTIVE"


def infer_course_duration(department: Optional[str], class_name: Optional[str] = None) -> int:
    """Infer course duration in years from department (with fallback to class_name)."""
    for candidate in (department, class_name):
        if not candidate:
            continue
        text = " ".join(candidate.strip().lower().split())
        if not text or text == "-":
            continue
        for years, patterns in _DURATION_RULES:
            for pattern in patterns:
                if re.search(pattern, text):
                    return years
    return 4


def parse_academic_year(academic_year: Optional[str]) -> Tuple[Optional[int], Optional[int], bool]:
    """
    Parse an academic_year string into (start_year, end_year, is_batch_span).
    Examples:
      '2022-2026' -> (2022, 2026, True)
      '2023-27'   -> (2023, 2027, True)
      '2023-24'   -> (2023, 2024, False)
      '2024-2025' -> (2024, 2025, False)
      '2022'      -> (2022, None, False)
    """
    if not academic_year:
        return None, None, False

    cleaned = " ".join(str(academic_year).strip().split())
    if not cleaned or cleaned == "-":
        return None, None, False

    range_match = re.search(r"(\d{4})\s*[-/to]+\s*(\d{2,4})", cleaned, re.IGNORECASE)
    if range_match:
        start_year = int(range_match.group(1))
        end_raw = range_match.group(2)
        if len(end_raw) == 2:
            end_year = (start_year // 100) * 100 + int(end_raw)
            if end_year < start_year:
                end_year += 100
        else:
            end_year = int(end_raw)
        is_batch_span = (end_year - start_year) >= 2
        return start_year, end_year, is_batch_span

    single_match = re.search(r"\b(19\d{2}|20\d{2})\b", cleaned)
    if single_match:
        return int(single_match.group(1)), None, False

    return None, None, False


def evaluate_student_graduation(user: User, reference_date: Optional[date] = None) -> Dict[str, Any]:
    """
    Determine whether a student has completed their final year based on
    department, academic_year, and course_duration.
    """
    ref_date = reference_date or today_ist()
    explicit_duration = user.course_duration if (user.course_duration and user.course_duration > 0) else None
    inferred_duration = infer_course_duration(user.department, user.class_name)
    effective_duration = explicit_duration or inferred_duration

    start_year, end_year, is_batch_span = parse_academic_year(user.academic_year)

    if start_year is None:
        return {
            "userId": str(user.id),
            "department": user.department or "-",
            "academicYear": (user.academic_year or "-").strip() if user.academic_year else "-",
            "courseDuration": effective_duration,
            "durationSource": "explicit" if explicit_duration else "inferred",
            "startYear": None,
            "graduationYear": None,
            "completionDate": None,
            "hasCompletedFinalYear": False,
            "alreadyGraduated": (user.status or "ACTIVE").strip().upper() == "GRADUATED",
            "reason": "Academic year not configured or unparseable.",
        }

    if explicit_duration:
        graduation_year = start_year + explicit_duration
    elif is_batch_span and not (user.department and user.department.strip()):
        graduation_year = end_year
        effective_duration = max(1, end_year - start_year)
    else:
        graduation_year = start_year + effective_duration

    completion_date = date(graduation_year, DEFAULT_GRADUATION_MONTH, DEFAULT_GRADUATION_DAY)
    has_completed = ref_date >= completion_date
    already_graduated = (user.status or "ACTIVE").strip().upper() == "GRADUATED"

    return {
        "userId": str(user.id),
        "department": user.department or "-",
        "academicYear": (user.academic_year or "-").strip() if user.academic_year else "-",
        "courseDuration": effective_duration,
        "durationSource": "explicit" if explicit_duration else "inferred",
        "startYear": start_year,
        "graduationYear": graduation_year,
        "completionDate": completion_date.isoformat(),
        "hasCompletedFinalYear": has_completed,
        "alreadyGraduated": already_graduated,
        "reason": (
            f"Completed {effective_duration}-year program ending in {graduation_year}"
            if has_completed
            else f"Expected graduation in {graduation_year} ({completion_date.isoformat()})"
        ),
    }


def graduate_student_account(
    db: Session,
    user: User,
    reason: Optional[str] = None,
    now_dt: Optional[datetime] = None,
) -> Dict[str, Any]:
    """
    Mark a student's account as GRADUATED and deactivate system access
    WITHOUT deleting the user or any historical records (attendance logs,
    seat reservations, book issues, fines, reviews).
    """
    now = now_dt or utcnow()
    eval_info = evaluate_student_graduation(user, now.astimezone(IST).date())

    user.status = "GRADUATED"
    if not user.graduated_at:
        user.graduated_at = now
    if not user.course_duration:
        user.course_duration = eval_info["courseDuration"]

    # Cancel any pending future/unclaimed seat reservations so seats are freed,
    # while keeping all reservation rows intact for historical audit.
    pending_reservations = (
        db.query(SeatReservation)
        .filter(
            SeatReservation.user_id == user.id,
            SeatReservation.status == "RESERVED",
        )
        .all()
    )
    cancelled_reservations = 0
    for res in pending_reservations:
        res.status = "CANCELLED"
        res.cancelled_at = now
        res.cancellation_reason = reason or "Automatic graduation: final year completed"
        cancelled_reservations += 1

    # Add an audit notification record if one wasn't already recorded.
    existing_notif = (
        db.query(Notification)
        .filter(
            Notification.user_id == user.id,
            Notification.type == "ACCOUNT_GRADUATED",
        )
        .first()
    )
    if not existing_notif:
        dept_label = user.department or user.class_name or "Academic Program"
        db.add(
            Notification(
                id=uuid.uuid4(),
                user_id=user.id,
                title="Account Graduated & Access Deactivated",
                message=(
                    f"Student {user.name or 'Student'} ({user.roll_number or '-'}) has completed "
                    f"their final year in {dept_label} (Academic Year: {eval_info['academicYear']}, "
                    f"Duration: {eval_info['courseDuration']} yrs). Account marked as GRADUATED and "
                    f"system access deactivated. Historical attendance and library records remain preserved."
                ),
                type="ACCOUNT_GRADUATED",
                is_read=False,
                created_at=now,
            )
        )

    return {
        "id": str(user.id),
        "name": user.name or "Student",
        "rollNumber": user.roll_number or "-",
        "email": user.email or "-",
        "department": user.department or "-",
        "academicYear": eval_info["academicYear"],
        "courseDuration": eval_info["courseDuration"],
        "graduationYear": eval_info["graduationYear"],
        "status": "GRADUATED",
        "graduatedAt": user.graduated_at.isoformat() if user.graduated_at else now.isoformat(),
        "cancelledReservations": cancelled_reservations,
    }


def check_and_deactivate_if_graduated(
    db: Session,
    user: Optional[User],
    reference_date: Optional[date] = None,
) -> bool:
    """
    On-the-fly check for a single student.
    Returns True if the user is inactive/graduated (including if newly graduated here).
    """
    if not user:
        return True

    if not is_user_active(user):
        return True

    if not is_student_role(user):
        return False

    eval_info = evaluate_student_graduation(user, reference_date)
    if eval_info["hasCompletedFinalYear"]:
        graduate_student_account(db, user, reason=eval_info["reason"])
        db.commit()
        db.refresh(user)
        return True

    return False


def process_graduated_students(
    db: Session,
    reference_date: Optional[date] = None,
    dry_run: bool = False,
) -> Dict[str, Any]:
    """
    Scan all active student accounts and automatically mark those who have
    completed their final year as GRADUATED, deactivating system access while
    preserving all historical data.
    """
    ref_date = reference_date or today_ist()
    active_students = (
        db.query(User)
        .filter(
            or_(func.lower(User.role) == "student", func.lower(User.role) == "user"),
            or_(User.status.is_(None), func.upper(User.status) == "ACTIVE"),
        )
        .all()
    )

    graduated_list: List[Dict[str, Any]] = []
    now = utcnow()

    for student in active_students:
        eval_info = evaluate_student_graduation(student, ref_date)
        if eval_info["hasCompletedFinalYear"]:
            if dry_run:
                graduated_list.append({
                    "id": str(student.id),
                    "name": student.name or "Student",
                    "rollNumber": student.roll_number or "-",
                    "email": student.email or "-",
                    "department": student.department or "-",
                    "academicYear": eval_info["academicYear"],
                    "courseDuration": eval_info["courseDuration"],
                    "graduationYear": eval_info["graduationYear"],
                    "status": "ELIGIBLE_FOR_GRADUATION",
                    "reason": eval_info["reason"],
                })
            else:
                summary = graduate_student_account(
                    db,
                    student,
                    reason=eval_info["reason"],
                    now_dt=now,
                )
                graduated_list.append(summary)

    if not dry_run and graduated_list:
        db.commit()

    return {
        "success": True,
        "dryRun": dry_run,
        "referenceDate": ref_date.isoformat(),
        "checkedCount": len(active_students),
        "graduatedCount": len(graduated_list),
        "graduatedStudents": graduated_list,
    }
