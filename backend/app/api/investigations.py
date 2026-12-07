"""
Investigation database CRUD routes.
GET    /api/investigations
POST   /api/investigations
PUT    /api/investigations/{id}
DELETE /api/investigations/{id}
"""

from fastapi import APIRouter, HTTPException, status

from app.schemas.schemas import InvestigationCreate, InvestigationUpdate
from app.database.database import (
    db_read_investigations,
    db_create_investigation,
    db_update_investigation,
    db_delete_investigation,
)

router = APIRouter(prefix="/api", tags=["Investigation Logs"])


@router.get("/investigations")
def get_investigations():
    """Fetches all investigation logs from MySQL (with explicit JSON fallback metadata)."""
    return db_read_investigations()


@router.post("/investigations", status_code=status.HTTP_201_CREATED)
def create_investigation(item: InvestigationCreate):
    """Creates a new deviation investigation log in MySQL (or JSON fallback)."""
    return db_create_investigation(item.model_dump())


@router.put("/investigations/{item_id}")
def update_investigation(item_id: int, item: InvestigationUpdate):
    """Updates an existing investigation log in MySQL (or JSON fallback)."""
    updated = db_update_investigation(item_id, item.model_dump(exclude_unset=True))
    if not updated:
        raise HTTPException(status_code=404, detail=f"Investigation #{item_id} not found.")
    return updated


@router.delete("/investigations/{item_id}")
def delete_investigation(item_id: int):
    """Deletes an investigation log from MySQL (or JSON fallback)."""
    deleted, storage_mode = db_delete_investigation(item_id)
    if not deleted:
        raise HTTPException(status_code=404, detail=f"Investigation #{item_id} not found.")
    return {
        "message": f"Investigation #{item_id} deleted successfully.",
        "deleted": True,
        "storage_mode": storage_mode,
        "persistent": storage_mode == "mysql",
    }
