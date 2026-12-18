import uuid
from datetime import datetime, timezone
from typing import Dict, List, Optional

from sqlalchemy.orm import Session

from ..models import AuthorBookCount, Book


def _normalize_author(author: Optional[str]) -> tuple[str, str]:
    """Return (author_key, display_name) for consistent grouping."""
    display = " ".join((author or "").strip().split())
    if not display:
        display = "Unknown Author"
    return display.lower(), display


def _format_author_row(row: AuthorBookCount) -> dict:
    return {
        "id": str(row.id),
        "author": row.author_name,
        "bookCount": int(row.book_count or 0),
        "totalBooks": int(row.book_count or 0),
        "totalCopies": int(row.total_copies or 0),
        "availableCopies": int(row.available_copies or 0),
        "updatedAt": row.updated_at.isoformat() if row.updated_at else None,
    }


def sync_author_book_counts(db: Session, commit: bool = True) -> List[dict]:
    """
    Recalculate and persist author-wise book counts (book titles, total copies,
    and available copies) from the books table. Removes stale author rows
    whose count has dropped to zero.
    """
    books = db.query(Book).all()
    aggregated: Dict[str, dict] = {}

    for book in books:
        key, display_name = _normalize_author(book.author)
        if key not in aggregated:
            aggregated[key] = {
                "author_name": display_name,
                "book_count": 0,
                "total_copies": 0,
                "available_copies": 0,
            }
        entry = aggregated[key]
        entry["book_count"] += 1
        entry["total_copies"] += int(book.total_copies or 0)
        entry["available_copies"] += int(book.available_copies or 0)

    existing_rows = db.query(AuthorBookCount).all()
    existing_by_key = {row.author_key: row for row in existing_rows}
    now = datetime.now(timezone.utc)

    # Remove authors that no longer have any books
    for key, row in existing_by_key.items():
        if key not in aggregated:
            db.delete(row)

    # Upsert current author counts
    result_rows: List[AuthorBookCount] = []
    for key, data in aggregated.items():
        row = existing_by_key.get(key)
        if row:
            row.author_name = data["author_name"]
            row.book_count = data["book_count"]
            row.total_copies = data["total_copies"]
            row.available_copies = data["available_copies"]
            row.updated_at = now
        else:
            row = AuthorBookCount(
                id=uuid.uuid4(),
                author_key=key,
                author_name=data["author_name"],
                book_count=data["book_count"],
                total_copies=data["total_copies"],
                available_copies=data["available_copies"],
                updated_at=now,
            )
            db.add(row)
        result_rows.append(row)

    if commit:
        db.commit()
    else:
        db.flush()

    result_rows.sort(
        key=lambda r: (-int(r.book_count or 0), -int(r.available_copies or 0), r.author_name.lower())
    )
    return [_format_author_row(r) for r in result_rows]


def get_author_book_counts(
    db: Session,
    search: Optional[str] = None,
    auto_sync: bool = True,
) -> List[dict]:
    """
    Return sorted list of authors and their book counts.
    Automatically syncs from the books table if author_book_counts is empty
    or out of sync with total book rows.
    """
    if auto_sync:
        book_total = db.query(Book).count()
        cached_rows = db.query(AuthorBookCount).all()
        cached_book_sum = sum(int(r.book_count or 0) for r in cached_rows)
        if book_total != cached_book_sum or (book_total > 0 and not cached_rows):
            sync_author_book_counts(db, commit=True)

    query = db.query(AuthorBookCount)
    if search and search.strip():
        query = query.filter(AuthorBookCount.author_name.ilike(f"%{search.strip()}%"))

    rows = query.order_by(
        AuthorBookCount.book_count.desc(),
        AuthorBookCount.available_copies.desc(),
        AuthorBookCount.author_name.asc(),
    ).all()
    return [_format_author_row(r) for r in rows]
