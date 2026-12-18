import uuid
from typing import Optional
from datetime import datetime, date, timedelta, timezone
from decimal import Decimal
from fastapi import APIRouter, Depends, HTTPException, status, Query
from sqlalchemy.orm import Session
from sqlalchemy import or_, and_, func, desc

from ..database import get_db
from ..models import User, AttendanceLog, GeofenceSetting, SeatReservation, Book, BookIssue, BookFine, Notification, Seat
from ..schemas import CreateStudentSchema, UpdateStudentSchema, GeofenceSettingSchema, BarcodeScanRequest
from ..utils.password_handler import hash_password
from ..utils.geofence import get_active_geofence, DEFAULT_LIBRARY_LAT, DEFAULT_LIBRARY_LON, DEFAULT_RADIUS_METERS
from ..services import reservation_service as svc
from ..services.graduation_service import (
    check_and_deactivate_if_graduated,
    evaluate_student_graduation,
    graduate_student_account,
    infer_course_duration,
    process_graduated_students,
    DEPARTMENT_DEFAULT_DURATIONS,
)

router = APIRouter(prefix="/api/admin", tags=["Admin Management"])

DEFAULT_STUDENT_PASSWORD = "Ssgmce@1234"

AVAILABLE_CLASSES = [
    {"id": "B.Tech CSE", "name": "B.Tech CSE"},
    {"id": "B.Tech IT", "name": "B.Tech IT"},
    {"id": "B.Tech ENTC", "name": "B.Tech ENTC"},
    {"id": "B.Tech Electrical", "name": "B.Tech Electrical"},
    {"id": "B.Tech Mechanical", "name": "B.Tech Mechanical"},
    {"id": "B.Tech Civil", "name": "B.Tech Civil"},
]

AVAILABLE_ACADEMIC_YEARS = [
    {"id": "2022-2026", "label": "2022-2026"},
    {"id": "2023-2027", "label": "2023-2027"},
    {"id": "2024-2028", "label": "2024-2028"},
    {"id": "2024-2025", "label": "2024-2025"},
    {"id": "2025-2026", "label": "2025-2026"},
    {"id": "2026-2027", "label": "2026-2027"},
]


def _format_student(user: User) -> dict:
    dob_str = "-"
    if user.date_of_birth:
        try:
            dob_str = user.date_of_birth.strftime("%Y-%m-%d")
        except Exception:
            dob_str = str(user.date_of_birth)

    grad_info = evaluate_student_graduation(user)
    normalized_status = (user.status or "ACTIVE").strip().upper()
    graduated_at_str = None
    if getattr(user, "graduated_at", None):
        try:
            graduated_at_str = user.graduated_at.strftime("%Y-%m-%d %H:%M")
        except Exception:
            graduated_at_str = str(user.graduated_at)

    return {
        "id": str(user.id),
        "rollNumber": user.roll_number or "-",
        "libraryCardNumber": user.library_card_number or "-",
        "libraryNumber": user.library_card_number or "-",
        "name": user.name or "Student",
        "class": user.class_name or "-",
        "academicYear": (user.academic_year or "-").strip() if user.academic_year else "-",
        "email": user.email or "-",
        "contact": user.contact_number or "-",
        "department": user.department or "-",
        "courseDuration": grad_info["courseDuration"],
        "graduationYear": grad_info["graduationYear"],
        "completionDate": grad_info["completionDate"],
        "hasCompletedFinalYear": grad_info["hasCompletedFinalYear"],
        "graduatedAt": graduated_at_str,
        "college": user.college or "-",
        "dob": dob_str,
        "gender": user.gender or "-",
        "address": user.address or "-",
        "avatarUrl": user.avatar_url,
        "status": normalized_status,
    }


# ==========================================
# GEOFENCE SETTINGS ENDPOINTS
# ==========================================

@router.get("/geofence-settings")
@router.get("/geofence-settings/")
def get_admin_geofence_settings(db: Session = Depends(get_db)):
    setting = get_active_geofence(db)
    if not setting:
        any_setting = db.query(GeofenceSetting).first()
        return {
            "id": str(any_setting.id) if any_setting else None,
            "libraryName": any_setting.library_name if any_setting else "Main Library",
            "latitude": float(any_setting.latitude) if (any_setting and any_setting.latitude) else None,
            "longitude": float(any_setting.longitude) if (any_setting and any_setting.longitude) else None,
            "radius": int(any_setting.radius_meters) if (any_setting and any_setting.radius_meters) else 120,
            "radiusMeters": float(any_setting.radius_meters) if (any_setting and any_setting.radius_meters) else 120.0,
            "isActive": False,
            "isConfigured": False,
            "updatedAt": any_setting.updated_at.isoformat() if (any_setting and any_setting.updated_at) else None
        }

    return {
        "id": str(setting.id),
        "libraryName": setting.library_name,
        "latitude": float(setting.latitude) if setting.latitude else None,
        "longitude": float(setting.longitude) if setting.longitude else None,
        "radius": int(setting.radius_meters),
        "radiusMeters": float(setting.radius_meters),
        "isActive": True,
        "isConfigured": True,
        "updatedAt": setting.updated_at.isoformat() if setting.updated_at else None
    }


@router.post("/geofence-settings")
def save_admin_geofence_settings(
    payload: GeofenceSettingSchema,
    db: Session = Depends(get_db)
):
    setting = db.query(GeofenceSetting).first()
    radius_val = payload.radius if payload.radius is not None else payload.radius_meters

    if not setting:
        setting = GeofenceSetting(
            id=uuid.uuid4(),
            library_name=payload.library_name or "Main Library",
            latitude=Decimal(str(payload.latitude)),
            longitude=Decimal(str(payload.longitude)),
            radius_meters=Decimal(str(radius_val or 120.0)),
            is_active=True
        )
        db.add(setting)
    else:
        setting.library_name = payload.library_name or setting.library_name
        setting.latitude = Decimal(str(payload.latitude))
        setting.longitude = Decimal(str(payload.longitude))
        setting.radius_meters = Decimal(str(radius_val or 120.0))
        setting.is_active = True
        setting.updated_at = datetime.utcnow()

    db.commit()
    db.refresh(setting)

    return {
        "success": True,
        "message": "Geofence settings activated and saved successfully!",
        "settings": {
            "latitude": float(setting.latitude),
            "longitude": float(setting.longitude),
            "radius": int(setting.radius_meters),
            "radiusMeters": float(setting.radius_meters),
            "isActive": True,
            "isConfigured": True
        }
    }


@router.post("/geofence-settings/unset")
def unset_admin_geofence_settings(db: Session = Depends(get_db)):
    setting = db.query(GeofenceSetting).first()
    if setting:
        setting.is_active = False
        setting.updated_at = datetime.utcnow()
        db.commit()
        db.refresh(setting)

    return {
        "success": True,
        "message": "Geofence location unset successfully. You can now set a new location.",
        "isActive": False,
        "isConfigured": False
    }


# ==========================================
# ATTENDANCE LOGS & OVERVIEW ENDPOINTS
# ==========================================

@router.get("/attendance-logs")
def get_attendance_logs(
    filter: str = Query("day", description="day | week | month"),
    db: Session = Depends(get_db)
):
    today = date.today()
    query = db.query(AttendanceLog, User).join(User, AttendanceLog.user_id == User.id)

    if filter == "day":
        query = query.filter(AttendanceLog.date == today)
    elif filter == "week":
        week_ago = today - timedelta(days=7)
        query = query.filter(AttendanceLog.date >= week_ago)
    elif filter == "month":
        month_ago = today - timedelta(days=30)
        query = query.filter(AttendanceLog.date >= month_ago)

    logs = query.order_by(AttendanceLog.check_in_time.desc()).all()

    results = []
    for att, usr in logs:
        check_in_str = svc.format_ist_time(att.check_in_time)
        check_out_str = svc.format_ist_time(att.check_out_time)

        # Look up corresponding seat reservation for this student on this date
        res_seat = db.query(SeatReservation, Seat).join(
            Seat, SeatReservation.seat_id == Seat.id
        ).filter(
            SeatReservation.user_id == usr.id,
            SeatReservation.booking_date == att.date
        ).order_by(SeatReservation.start_time.desc()).first()

        seat_code = res_seat[1].seat_code if res_seat else "General Entry"
        floor = res_seat[1].floor if res_seat else ""

        results.append({
            "id": str(att.id),
            "studentName": usr.name or "Student",
            "rollNo": usr.roll_number or usr.library_card_number or "-",
            "department": usr.department or "-",
            "studentStatus": (usr.status or "ACTIVE").strip().upper(),
            "seatCode": seat_code,
            "floor": floor,
            "date": att.date.strftime("%Y-%m-%d"),
            "checkIn": check_in_str,
            "checkOut": check_out_str,
            "status": att.status or "PRESENT",
            "verificationMethod": att.verification_method or "BARCODE"
        })

    return results


@router.post("/scan-barcode")
@router.post("/attendance/scan-barcode")
def scan_barcode_admin(
    payload: BarcodeScanRequest,
    db: Session = Depends(get_db)
):
    """
    Kiosk / Entrance barcode scanner endpoint:
    Scans student ID barcode (roll number or library card number).
    Auto checks in or checks out student based on active reservation/attendance.
    """
    try:
        res = svc.process_barcode_scan(db, barcode=payload.barcode)
        return res
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))



@router.get("/attendance-overview")
@router.get("/attendance-overview/")
def get_attendance_overview(db: Session = Depends(get_db)):
    today = date.today()

    total_students = db.query(User).filter(
        or_(func.lower(User.role) == "student", func.lower(User.role) == "user"),
        or_(User.status.is_(None), func.upper(User.status) == "ACTIVE")
    ).count() or 1
    present_today = db.query(AttendanceLog).filter(AttendanceLog.date == today).count()
    absent_today = max(0, total_students - present_today)
    avg_attendance = round((present_today / total_students) * 100, 1) if total_students else 0.0

    # 7-day chart data
    days = []
    values = []
    day_names = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]

    for i in range(6, -1, -1):
        target_date = today - timedelta(days=i)
        day_label = day_names[target_date.weekday()]
        cnt = db.query(AttendanceLog).filter(AttendanceLog.date == target_date).count()
        days.append(day_label)
        values.append(cnt)

    return {
        "currentDate": today.strftime("%A, %B %d, %Y"),
        "stats": {
            "totalStudents": total_students,
            "presentToday": present_today,
            "absentToday": absent_today,
            "avgAttendance30d": avg_attendance
        },
        "chartData": {
            "labels": days,
            "values": values
        }
    }


@router.get("/attendance-students")
@router.get("/attendance-students/")
def get_attendance_students(db: Session = Depends(get_db)):
    today = date.today()
    thirty_days_ago = today - timedelta(days=30)

    users = db.query(User).filter(
        or_(
            func.lower(User.role) == "student",
            func.lower(User.role) == "user"
        ),
        or_(User.status.is_(None), func.upper(User.status) == "ACTIVE")
    ).order_by(User.name.asc()).all()

    results = []
    for u in users:
        today_log = db.query(AttendanceLog).filter(
            AttendanceLog.user_id == u.id,
            AttendanceLog.date == today
        ).first()

        today_status = "Present" if today_log else "Absent"

        logs_30d = db.query(AttendanceLog).filter(
            AttendanceLog.user_id == u.id,
            AttendanceLog.date >= thirty_days_ago
        ).count()

        # Express 30-day percentage cleanly
        if logs_30d > 0:
            percentage = min(100.0, round((logs_30d / 30.0) * 100, 1))
        else:
            percentage = 85.0 if today_status == "Present" else 0.0

        results.append({
            "id": str(u.id),
            "studentName": u.name or "Student",
            "rollNo": u.roll_number or u.library_card_number or "-",
            "attendance30Days": percentage,
            "todayStatus": today_status
        })

    return results



# ==========================================
# STUDENT MANAGEMENT ENDPOINTS
# ==========================================

@router.get("/student-form-options")
def get_student_form_options():
    return {
        "classes": AVAILABLE_CLASSES,
        "academicYears": AVAILABLE_ACADEMIC_YEARS,
        "departmentDurations": DEPARTMENT_DEFAULT_DURATIONS,
    }


def _find_student_by_identifier(db: Session, student_id: str) -> Optional[User]:
    clean_id = (student_id or "").strip()
    if not clean_id:
        return None
    try:
        user_uuid = uuid.UUID(clean_id)
        user = db.query(User).filter(User.id == user_uuid).first()
        if user:
            return user
    except Exception:
        pass
    lowered = clean_id.lower()
    return db.query(User).filter(
        or_(
            func.lower(User.roll_number) == lowered,
            func.lower(User.library_card_number) == lowered,
            func.lower(User.email) == lowered,
        )
    ).first()


def _search_students(
    db: Session,
    q: str,
    status_filter: Optional[str] = None,
    limit: int = 50,
) -> list[User]:
    term = (q or "").strip()
    if not term:
        return []

    like_pattern = f"%{term}%"
    conds = [
        User.name.ilike(like_pattern),
        User.roll_number.ilike(like_pattern),
        User.library_card_number.ilike(like_pattern),
        User.email.ilike(like_pattern),
    ]
    try:
        parsed_uuid = uuid.UUID(term)
        conds.append(User.id == parsed_uuid)
    except Exception:
        pass

    query = db.query(User).filter(
        or_(
            func.lower(User.role) == "student",
            func.lower(User.role) == "user",
        ),
        or_(*conds),
    )

    normalized_status = status_filter.strip().upper() if status_filter and status_filter.strip() else "ALL"
    if normalized_status == "ALL":
        query = query.filter(or_(User.status.is_(None), func.upper(User.status) != "REMOVED"))
    else:
        query = query.filter(func.upper(func.coalesce(User.status, "ACTIVE")) == normalized_status)

    matches = query.all()
    lowered = term.lower()

    def _rank_key(u: User):
        roll = (u.roll_number or "").strip().lower()
        lib = (u.library_card_number or "").strip().lower()
        name = (u.name or "").strip().lower()
        is_exact_id = 0 if (roll == lowered or lib == lowered) else 1
        is_exact_name = 0 if name == lowered else 1
        is_prefix_name = 0 if name.startswith(lowered) else 1
        is_prefix_id = 0 if (roll.startswith(lowered) or lib.startswith(lowered)) else 1
        return (is_exact_id, is_exact_name, is_prefix_id, is_prefix_name, name, roll)

    matches.sort(key=_rank_key)
    return matches[:limit]


@router.post("/students/process-graduations")
def trigger_student_graduation_sweep(
    referenceDate: Optional[str] = Query(None, description="Optional YYYY-MM-DD reference date"),
    dryRun: bool = Query(False, description="Preview eligible graduates without modifying records"),
    db: Session = Depends(get_db),
):
    ref_date = None
    if referenceDate:
        try:
            ref_date = datetime.strptime(referenceDate.strip(), "%Y-%m-%d").date()
        except ValueError:
            raise HTTPException(status_code=400, detail="referenceDate must be in YYYY-MM-DD format")
    return process_graduated_students(db, reference_date=ref_date, dry_run=dryRun)


@router.get("/students/search")
def search_students(
    q: str = Query("", description="Search by College ID (roll number), Library ID, or partial student name"),
    status: Optional[str] = Query(None, description="Filter by status: all | ACTIVE | GRADUATED"),
    limit: int = Query(50, ge=1, le=200),
    db: Session = Depends(get_db),
):
    term = (q or "").strip()
    if not term:
        return {
            "success": True,
            "query": "",
            "total": 0,
            "students": [],
        }

    matched_users = _search_students(db, term, status_filter=status, limit=limit)
    return {
        "success": True,
        "query": term,
        "total": len(matched_users),
        "students": [_format_student(u) for u in matched_users],
    }


@router.get("/students")
def get_all_students(
    status: Optional[str] = Query(None, description="Filter by status: all | ACTIVE | GRADUATED"),
    q: Optional[str] = Query(None, description="Optional search by College ID, Library ID, or student name"),
    db: Session = Depends(get_db),
):
    if q and q.strip():
        matched = _search_students(db, q.strip(), status_filter=status, limit=200)
        formatted_students = [_format_student(u) for u in matched]
        active_count = sum(1 for s in formatted_students if s["status"] == "ACTIVE")
        graduated_count = sum(1 for s in formatted_students if s["status"] == "GRADUATED")
        return {
            "students": formatted_students,
            "classes": [c["name"] for c in AVAILABLE_CLASSES],
            "summary": {
                "total": len(formatted_students),
                "active": active_count,
                "graduated": graduated_count,
            },
        }

    all_students = db.query(User).filter(
        or_(
            func.lower(User.role) == "student",
            func.lower(User.role) == "user"
        )
    ).order_by(User.created_at.desc()).all()

    # Exclude manually removed accounts unless explicitly requested
    status_filter = status.strip().upper() if status and status.strip() else "ALL"
    visible_users = []
    active_count = 0
    graduated_count = 0

    for u in all_students:
        st = (u.status or "ACTIVE").strip().upper()
        if st == "ACTIVE":
            active_count += 1
        elif st == "GRADUATED":
            graduated_count += 1

        if status_filter == "ALL":
            if st != "REMOVED":
                visible_users.append(u)
        elif st == status_filter:
            visible_users.append(u)

    formatted_students = [_format_student(u) for u in visible_users]
    class_names = [c["name"] for c in AVAILABLE_CLASSES]

    return {
        "students": formatted_students,
        "classes": class_names,
        "summary": {
            "total": active_count + graduated_count,
            "active": active_count,
            "graduated": graduated_count,
        },
    }


@router.get("/students/{student_id}")
def get_student_by_id(student_id: str, db: Session = Depends(get_db)):
    user = _find_student_by_identifier(db, student_id)
    if not user:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Student not found"
        )

    return _format_student(user)


@router.get("/students/{student_id}/history")
def get_student_preserved_history(student_id: str, db: Session = Depends(get_db)):
    """
    Returns full preserved attendance history, seat reservations, book issues,
    and fines for any student (including GRADUATED / deactivated students).
    """
    user = _find_student_by_identifier(db, student_id)
    if not user:
        raise HTTPException(status_code=404, detail="Student not found")

    att_logs = (
        db.query(AttendanceLog)
        .filter(AttendanceLog.user_id == user.id)
        .order_by(AttendanceLog.check_in_time.desc())
        .all()
    )
    seat_reservations = (
        db.query(SeatReservation, Seat)
        .outerjoin(Seat, SeatReservation.seat_id == Seat.id)
        .filter(SeatReservation.user_id == user.id)
        .order_by(SeatReservation.booking_date.desc(), SeatReservation.start_time.desc())
        .all()
    )

    search_ids = [str(user.id)]
    if user.roll_number:
        search_ids.append(user.roll_number)
    if user.library_card_number:
        search_ids.append(user.library_card_number)
    if user.email:
        search_ids.append(user.email)

    book_issues = (
        db.query(BookIssue)
        .filter(BookIssue.student_id.in_(search_ids))
        .order_by(BookIssue.issue_date.desc())
        .all()
    )
    book_fines = (
        db.query(BookFine)
        .filter(BookFine.student_id.in_(search_ids))
        .order_by(BookFine.created_at.desc())
        .all()
    )

    return {
        "success": True,
        "student": _format_student(user),
        "attendanceHistory": [
            {
                "id": str(a.id),
                "date": a.date.strftime("%Y-%m-%d") if a.date else "-",
                "checkIn": svc.format_ist_time(a.check_in_time),
                "checkOut": svc.format_ist_time(a.check_out_time),
                "method": a.verification_method or "BARCODE",
                "status": a.status or "PRESENT",
            }
            for a in att_logs
        ],
        "seatReservations": [
            {
                "id": str(r.id),
                "seatCode": s.seat_code if s else "-",
                "floor": s.floor if s else "-",
                "date": r.booking_date.strftime("%Y-%m-%d") if r.booking_date else "-",
                "startTime": svc.format_ist_time(r.start_time),
                "endTime": svc.format_ist_time(r.end_time),
                "status": r.status or "-",
                "cancellationReason": r.cancellation_reason,
            }
            for r, s in seat_reservations
        ],
        "bookIssues": [
            {
                "id": str(b.id),
                "issueCode": b.issue_code or str(b.id),
                "bookTitle": b.book_title or "-",
                "issueDate": b.issue_date.strftime("%Y-%m-%d") if b.issue_date else "-",
                "dueDate": b.due_date.strftime("%Y-%m-%d") if b.due_date else "-",
                "returnDate": b.return_date.strftime("%Y-%m-%d") if b.return_date else None,
                "status": b.status or "active",
            }
            for b in book_issues
        ],
        "bookFines": [
            {
                "id": str(f.id),
                "fineCode": f.fine_code,
                "bookTitle": f.book_title,
                "fineAmount": float(f.fine_amount or 0),
                "finePaid": float(f.fine_paid or 0),
                "status": f.status,
            }
            for f in book_fines
        ],
    }


@router.post("/students")
def create_student(payload: CreateStudentSchema, db: Session = Depends(get_db)):
    email = payload.email.strip().lower()
    library_number = payload.libraryNumber.strip()
    roll_number = payload.rollNumber.strip() if payload.rollNumber else library_number

    existing = db.query(User).filter(
        or_(
            func.lower(User.email) == email,
            func.lower(User.roll_number) == roll_number.lower(),
            func.lower(User.library_card_number) == library_number.lower()
        )
    ).first()

    if existing:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Student already exists with email ({email}) or ID ({library_number})."
        )

    dob_date = None
    if payload.dob:
        try:
            dob_date = datetime.strptime(payload.dob, "%Y-%m-%d").date()
        except Exception:
            pass

    hashed_pwd = hash_password(DEFAULT_STUDENT_PASSWORD)
    effective_duration = (
        payload.courseDuration
        if (payload.courseDuration and payload.courseDuration > 0)
        else infer_course_duration(payload.department, payload.className)
    )

    new_user = User(
        id=uuid.uuid4(),
        name=payload.name.strip(),
        email=email,
        password_hash=hashed_pwd,
        roll_number=roll_number,
        library_card_number=library_number,
        class_name=payload.className,
        academic_year=payload.academicYear.strip() if payload.academicYear else None,
        contact_number=payload.contactNumber,
        department=payload.department.strip() if payload.department else None,
        course_duration=effective_duration,
        college=payload.college,
        date_of_birth=dob_date,
        gender=payload.gender,
        address=payload.address,
        role="STUDENT",
        status="ACTIVE"
    )

    db.add(new_user)
    db.commit()
    db.refresh(new_user)

    # Auto-check if this student's academic year & course duration is already completed
    auto_graduated = check_and_deactivate_if_graduated(db, new_user)

    status_note = (
        " Note: Final year already completed — account automatically marked as GRADUATED and access deactivated."
        if auto_graduated
        else f" Default password is set to '{DEFAULT_STUDENT_PASSWORD}'."
    )

    return {
        "success": True,
        "autoGraduated": auto_graduated,
        "message": f"Student '{new_user.name}' added successfully.{status_note}",
        "student": _format_student(new_user)
    }


@router.put("/students/{student_id}")
@router.put("/students")
def update_student(payload: UpdateStudentSchema, student_id: Optional[str] = None, db: Session = Depends(get_db)):
    target_id = student_id or payload.libraryNumber or payload.rollNumber
    user = _find_student_by_identifier(db, target_id) if target_id else None

    if not user:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Student record not found"
        )

    if payload.name is not None:
        user.name = payload.name.strip()
    if payload.email is not None:
        user.email = payload.email.strip().lower()
    if payload.rollNumber is not None:
        user.roll_number = payload.rollNumber.strip()
    if payload.libraryNumber is not None:
        user.library_card_number = payload.libraryNumber.strip()
    if payload.contactNumber is not None:
        user.contact_number = payload.contactNumber.strip()
    
    # Check class or className
    cls_val = payload.className
    if hasattr(payload, "class_") and payload.class_:
        cls_val = payload.class_
    elif hasattr(payload, "__dict__") and "class" in payload.__dict__:
        cls_val = payload.__dict__["class"]
    if cls_val is not None:
        user.class_name = cls_val

    if payload.academicYear is not None:
        user.academic_year = payload.academicYear.strip()
    if payload.department is not None:
        user.department = payload.department.strip()
    if payload.courseDuration is not None:
        user.course_duration = payload.courseDuration if payload.courseDuration > 0 else infer_course_duration(user.department, user.class_name)
    if payload.college is not None:
        user.college = payload.college
    if payload.gender is not None:
        user.gender = payload.gender
    if payload.address is not None:
        user.address = payload.address
    if payload.dob:
        try:
            user.date_of_birth = datetime.strptime(payload.dob, "%Y-%m-%d").date()
        except Exception:
            pass

    explicit_status = payload.status.strip().upper() if payload.status and payload.status.strip() else None
    if explicit_status == "GRADUATED":
        graduate_student_account(db, user, reason="Manually marked as graduated by admin")
    elif explicit_status == "ACTIVE":
        user.status = "ACTIVE"
        user.graduated_at = None

    db.commit()
    db.refresh(user)

    if explicit_status != "ACTIVE":
        check_and_deactivate_if_graduated(db, user)

    return {
        "success": True,
        "message": f"Student '{user.name}' updated successfully.",
        "student": _format_student(user)
    }


@router.post("/students/{student_id}/graduate")
def graduate_single_student(student_id: str, db: Session = Depends(get_db)):
    user = _find_student_by_identifier(db, student_id)
    if not user:
        raise HTTPException(status_code=404, detail="Student record not found")

    summary = graduate_student_account(db, user, reason="Marked as graduated by administrator")
    db.commit()
    db.refresh(user)

    return {
        "success": True,
        "message": f"Student '{user.name}' marked as GRADUATED and access deactivated. Historical records preserved.",
        "summary": summary,
        "student": _format_student(user),
    }


@router.post("/students/{student_id}/reactivate")
def reactivate_single_student(student_id: str, db: Session = Depends(get_db)):
    user = _find_student_by_identifier(db, student_id)
    if not user:
        raise HTTPException(status_code=404, detail="Student record not found")

    user.status = "ACTIVE"
    user.graduated_at = None
    db.commit()
    db.refresh(user)

    return {
        "success": True,
        "message": f"Student '{user.name}' reactivated.",
        "student": _format_student(user),
    }


@router.delete("/students/{student_id}")
def delete_student(student_id: str, db: Session = Depends(get_db)):
    """
    Deactivates/removes student access from active rosters while preserving
    the user row and all historical attendance logs, seat reservations, book issues,
    and fines in the database (avoids cascade deletion of historical data).
    """
    user = _find_student_by_identifier(db, student_id)
    if not user:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Student record not found"
        )

    graduate_student_account(db, user, reason="Account removed/deactivated by admin (historical data preserved)")
    user.status = "REMOVED"
    db.commit()

    return {
        "success": True,
        "message": "Student access deactivated and removed from active list. Historical attendance and library records remain preserved."
    }


# ==========================================
# SEAT RESERVATION ADMIN ENDPOINTS
# ==========================================

@router.get("/seat-overview")
@router.get("/seat-overview/")
def get_admin_seat_overview_route(db: Session = Depends(get_db)):
    return svc.get_admin_seat_overview(db)


@router.get("/floor-seats")
@router.get("/floor-seats/")
def get_admin_floor_seats_route(
    floor: str = Query("ground"),
    date: str | None = Query(None),
    slot: str | None = Query(None),
    db: Session = Depends(get_db)
):
    return svc.get_admin_floor_seats(db, floor, date, slot)


@router.get("/seat-history")
@router.get("/seat-history/")
@router.get("/seat-reservations/history")
@router.get("/seat-reservations/history/")
def get_admin_seat_history_route(
    date: str | None = Query(None, description="Specific date YYYY-MM-DD or 'all'"),
    time: str | None = Query(None, description="Time slot e.g. morning, afternoon, evening, 08:00-09:00, or 'all'"),
    time_slot: str | None = Query(None),
    floor: str | None = Query(None, description="ground | first | all"),
    status: str | None = Query(None, description="CHECKED_IN | CHECKED_OUT | RESERVED | EXPIRED | CANCELLED | all"),
    search: str | None = Query(None),
    limit: int = Query(300, ge=1, le=1000),
    db: Session = Depends(get_db)
):
    selected_time = time or time_slot
    return svc.get_admin_seat_booking_history(
        db,
        date_filter=date,
        time_filter=selected_time,
        floor_filter=floor,
        status_filter=status,
        search=search,
        limit=limit
    )


@router.get("/active-reservations")
@router.get("/active-reservations/")
def get_admin_active_reservations_route(
    status: str = Query("active", description="active | reserved | checked_in | history | all_records"),
    search: str | None = Query(None),
    db: Session = Depends(get_db)
):
    reservations = svc.get_admin_active_reservations(db, status_filter=status, search=search)
    return {
        "success": True,
        "total": len(reservations),
        "statusFilter": status,
        "reservations": reservations
    }


@router.post("/reservations/{reservation_id}/release")
@router.post("/reservations/{reservation_id}/release/")
def release_seat_reservation_route(
    reservation_id: str,
    db: Session = Depends(get_db)
):
    try:
        res_uuid = uuid.UUID(reservation_id)
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid reservation UUID")

    try:
        result = svc.admin_force_release_seat(db, res_uuid)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))

    return result


@router.get("/dashboard")
@router.get("/dashboard/")
def get_admin_dashboard(db: Session = Depends(get_db)):
    """
    Returns real-time aggregated metrics and activities for Admin Dashboard:
    - total_books: Total count/copies of books in library
    - total_seats: Total seats in library
    - available_seats: Seats currently not reserved or checked in
    - active_students: Total registered active students
    - todays_reservations: Number of reservations booked for today
    - admin_name: Admin display name
    - notification_count: Unread notifications count
    - reservation_trend: Mon-Sun reservation counts for chart
    - recent_activities: Real-time list of latest library activities
    - upcoming_reservations: Upcoming or active seat bookings
    """
    svc.clear_previous_day_bookings_after_midnight(db)
    now = svc.utcnow()
    today = date.today()

    # 1. Total Books & Available Books from Database
    total_books_count = db.query(Book).count()
    total_copies = int(db.query(func.coalesce(func.sum(Book.total_copies), 0)).scalar() or total_books_count)
    active_book_issues = db.query(BookIssue).filter(
        BookIssue.status.in_(["issued", "active", "overdue", "borrowed"]),
        BookIssue.return_date == None
    ).count()
    available_books = max(0, total_copies - active_book_issues)
    total_books = total_copies if total_copies > 0 else total_books_count

    # 2. Total & Available Seats from Database
    total_seats = db.query(Seat).count() or 274
    active_seats = db.query(Seat).filter(Seat.is_active == True).count() or total_seats
    active_reservations = db.query(SeatReservation).filter(
        or_(
            SeatReservation.status == "CHECKED_IN",
            and_(
                SeatReservation.status == "RESERVED",
                SeatReservation.end_time > now
            )
        )
    ).count()
    available_seats = max(0, active_seats - active_reservations)

    # 3. Active Students
    active_students = db.query(User).filter(
        or_(func.lower(User.role) == "student", func.lower(User.role) == "user"),
        or_(User.status.is_(None), func.upper(User.status) == "ACTIVE")
    ).count()
    graduated_students = db.query(User).filter(
        or_(func.lower(User.role) == "student", func.lower(User.role) == "user"),
        func.upper(User.status) == "GRADUATED"
    ).count()

    # 4. Today's Reservations
    todays_reservations = db.query(SeatReservation).filter(
        SeatReservation.booking_date == today
    ).count()

    # 5. Admin Name
    admin_user = db.query(User).filter(User.role == "ADMIN").first()
    admin_name = admin_user.name if admin_user and admin_user.name else "Administrator"

    # 6. Unread Notifications Count
    notification_count = db.query(Notification).filter(Notification.is_read == False).count()

    # 7. Reservation Trend (Mon to Sun for the current week)
    weekday_idx = today.weekday()  # Monday is 0, Sunday is 6
    start_of_week = today - timedelta(days=weekday_idx)
    day_labels = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]
    reservation_trend = []
    for i, label in enumerate(day_labels):
        day_date = start_of_week + timedelta(days=i)
        day_count = db.query(SeatReservation).filter(
            SeatReservation.booking_date == day_date
        ).count()
        reservation_trend.append({"label": label, "value": day_count})

    # 8. Recent Activities (aggregating SeatReservation, BookIssue, AttendanceLog, User)
    events = []

    # 8. Recent Activities (aggregating SeatReservation, BookIssue, AttendanceLog, User)
    events = []

    # Recent reservations
    res_list = (
        db.query(SeatReservation)
        .order_by(SeatReservation.created_at.desc())
        .limit(6)
        .all()
    )
    for r in res_list:
        u_name = r.user.name if r.user and r.user.name else "Student"
        s_code = r.seat.seat_code if r.seat else "a seat"
        events.append({
            "type": "reservation",
            "title": f"Seat {s_code} reserved",
            "description": f"Seat {s_code} reserved by {u_name}",
            "raw_time": r.created_at or r.start_time
        })

    # Recent book issues / returns
    issues = (
        db.query(BookIssue)
        .order_by(BookIssue.created_at.desc())
        .limit(6)
        .all()
    )
    for b in issues:
        stu_name = b.student_id or "Student"
        if b.student_id:
            try:
                sid_uuid = uuid.UUID(b.student_id)
                stu_user = db.query(User).filter(User.id == sid_uuid).first()
            except (ValueError, TypeError):
                stu_user = db.query(User).filter(
                    or_(
                        User.roll_number == b.student_id,
                        User.library_card_number == b.student_id
                    )
                ).first()
            if stu_user and stu_user.name:
                stu_name = stu_user.name

        b_title = b.book_title or "Library Book"
        is_ret = b.status and ("return" in b.status.lower() or "fine paid" in b.status.lower())
        ev_type = "book_returned" if is_ret else "book_issued"
        action_verb = "returned by" if is_ret else "issued to"
        events.append({
            "type": ev_type,
            "title": f"Book {'Returned' if is_ret else 'Issued'}",
            "description": f"'{b_title}' {action_verb} {stu_name}",
            "raw_time": b.return_date if (is_ret and b.return_date) else (b.issue_date or b.created_at)
        })

    # Recent attendance logs
    attendances = (
        db.query(AttendanceLog)
        .order_by(AttendanceLog.check_in_time.desc())
        .limit(6)
        .all()
    )
    for a in attendances:
        a_name = a.user.name if a.user and a.user.name else "Student"
        events.append({
            "type": "attendance",
            "title": "Attendance Recorded",
            "description": f"{a_name} marked library attendance",
            "raw_time": a.check_in_time
        })

    # Recent student registrations
    new_users = (
        db.query(User)
        .filter(User.role == "STUDENT")
        .order_by(User.created_at.desc())
        .limit(4)
        .all()
    )
    for u in new_users:
        events.append({
            "type": "new_user",
            "title": "New Registration",
            "description": f"New student {u.name or 'User'} registered",
            "raw_time": u.created_at
        })

    def _to_utc(dt: Optional[datetime]) -> datetime:
        if not dt:
            return datetime.min.replace(tzinfo=timezone.utc)
        if isinstance(dt, date) and not isinstance(dt, datetime):
            dt = datetime.combine(dt, datetime.min.time())
        if dt.tzinfo is None:
            return dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc)

    # Sort events by raw_time descending
    events.sort(key=lambda x: _to_utc(x["raw_time"]), reverse=True)
    recent_activities = [
        {
            "type": e["type"],
            "title": e.get("title", e["description"]),
            "description": e["description"],
            "raw_time": _to_utc(e["raw_time"]).isoformat().replace("+00:00", "Z")
        }
        for e in events[:10]
    ]

    # 9. Upcoming Reservations
    upcoming_query = (
        db.query(SeatReservation)
        .filter(SeatReservation.status.in_(["RESERVED", "CHECKED_IN"]))
        .order_by(SeatReservation.start_time.asc())
        .limit(8)
        .all()
    )
    if not upcoming_query:
        upcoming_query = (
            db.query(SeatReservation)
            .order_by(SeatReservation.booking_date.desc(), SeatReservation.start_time.desc())
            .limit(5)
            .all()
        )

    upcoming_reservations = []
    for ur in upcoming_query:
        s_name = ur.user.name if ur.user and ur.user.name else "Student"
        s_code = ur.seat.seat_code if ur.seat else "-"
        start_str = ur.start_time.strftime("%I:%M %p") if ur.start_time else "--:--"
        end_str = ur.end_time.strftime("%I:%M %p") if ur.end_time else "--:--"
        time_display = f"{start_str} - {end_str}"
        status_display = "Reserved"
        if ur.status == "CHECKED_IN":
            status_display = "Checked In"
        elif ur.status == "CHECKED_OUT":
            status_display = "Checked Out"
        elif ur.status == "CANCELLED":
            status_display = "Cancelled"
        elif ur.status == "EXPIRED":
            status_display = "Expired"

        upcoming_reservations.append({
            "student_name": s_name,
            "seat_number": s_code,
            "time": time_display,
            "status": status_display
        })

    from ..services.author_count_service import get_author_book_counts
    author_book_counts = get_author_book_counts(db)

    return {
        "success": True,
        "total_books": total_books,
        "available_books": available_books,
        "total_seats": total_seats,
        "available_seats": available_seats,
        "active_students": active_students,
        "graduated_students": graduated_students,
        "todays_reservations": todays_reservations,
        "admin_name": admin_name,
        "notification_count": notification_count,
        "reservation_trend": reservation_trend,
        "recent_activities": recent_activities,
        "upcoming_reservations": upcoming_reservations,
        "author_book_counts": author_book_counts,
    }


@router.get("/profile")
@router.get("/profile/")
def get_admin_profile(db: Session = Depends(get_db)):
    admin_user = db.query(User).filter(func.lower(User.role) == "admin").first()
    name = admin_user.name if admin_user and admin_user.name else "Administrator"
    first_name = name.split()[0] if name else "Admin"
    unread_notifs = db.query(Notification).filter(Notification.is_read == False).count()
    return {
        "id": str(admin_user.id) if admin_user else "admin-id",
        "name": name,
        "firstName": first_name,
        "role": "Chief Librarian / Admin",
        "avatarUrl": (admin_user.avatar_url if admin_user else None) or "https://images.unsplash.com/photo-1472099645785-5658abf4ff4e?auto=format&fit=crop&q=80&w=150",
        "unreadNotifications": unread_notifs
    }


# ==========================================
# DASHBOARD SUB-ENDPOINTS ROUTER (/api/dashboard)
# ==========================================

dashboard_router = APIRouter(prefix="/api/dashboard", tags=["Dashboard Sub-Endpoints"])


@dashboard_router.get("/summary")
@dashboard_router.get("/summary/")
def get_dashboard_summary(db: Session = Depends(get_db)):
    dash = get_admin_dashboard(db)
    return {
        "totalBooks": dash["total_books"],
        "availableBooks": dash["available_books"],
        "totalSeats": dash["total_seats"],
        "availableSeats": dash["available_seats"],
        "activeStudents": dash["active_students"],
        "todaysReservations": dash["todays_reservations"]
    }


@dashboard_router.get("/reservation-trend")
@dashboard_router.get("/reservation-trend/")
def get_dashboard_trend(db: Session = Depends(get_db)):
    dash = get_admin_dashboard(db)
    return [
        {"day": item["label"], "count": item["value"]}
        for item in dash["reservation_trend"]
    ]


@dashboard_router.get("/recent-activity")
@dashboard_router.get("/recent-activity/")
def get_dashboard_recent_activity(db: Session = Depends(get_db)):
    dash = get_admin_dashboard(db)
    return [
        {
            "type": item["type"],
            "title": item["title"],
            "description": item["description"],
            "timestamp": item["raw_time"]
        }
        for item in dash["recent_activities"]
    ]


@dashboard_router.get("/upcoming-reservations")
@dashboard_router.get("/upcoming-reservations/")
def get_dashboard_upcoming_reservations(db: Session = Depends(get_db)):
    dash = get_admin_dashboard(db)
    return [
        {
            "studentName": item["student_name"],
            "seatNo": item["seat_number"],
            "timeRange": item["time"],
            "status": item["status"]
        }
        for item in dash["upcoming_reservations"]
    ]


@dashboard_router.get("/author-book-counts")
@dashboard_router.get("/author-book-counts/")
def get_dashboard_author_book_counts(
    q: Optional[str] = Query(None, description="Optional search by author name"),
    db: Session = Depends(get_db)
):
    from ..services.author_count_service import get_author_book_counts
    authors = get_author_book_counts(db, search=q)
    return {
        "success": True,
        "totalAuthors": len(authors),
        "totalBooks": sum(a["bookCount"] for a in authors),
        "totalCopies": sum(a["totalCopies"] for a in authors),
        "availableCopies": sum(a["availableCopies"] for a in authors),
        "authors": authors,
    }


@dashboard_router.get("/quick-actions")
@dashboard_router.get("/quick-actions/")
def get_dashboard_quick_actions():
    return [
        {"label": "Book Management", "href": "book-management.html", "icon": "📚"},
        {"label": "Book Issue & Return", "href": "book-issue-return.html", "icon": "🔄"},
        {"label": "Student Management", "href": "student-management.html", "icon": "👥"},
        {"label": "Student Search", "href": "student-details.html", "icon": "🔍"},
        {"label": "Seat Reservation", "href": "seat-reservation.html", "icon": "💺"},
        {"label": "Attendance Overview", "href": "attendence_overview.html", "icon": "📋"},
        {"label": "Geofence Settings", "href": "geofence_setting.html", "icon": "📍"},
        {"label": "Reports & Analytics", "href": "reports.html", "icon": "📊"}
    ]
