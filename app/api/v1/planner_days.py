import datetime as dt

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.schemas.planner_day import (
    PlannerDayItemSchema, PlannerDayItemCreateSchema, PlannerDayItemUpdateSchema,
    ReorderDayItemsSchema, CopyDayItemSchema, SnoozeDayItemSchema,
)
from app.schemas.user import UserSchema
from app.services.auth_service import AuthService
from app.services.planner_day_service import PlannerDayItemService
from app.services.planner_item_reminder_service import ReminderError

router = APIRouter()


@router.get("/items/", response_model=dict[str, list[PlannerDayItemSchema]])
def get_items_by_days(
    days: list[dt.date] = Query(..., description="List of dates in ISO format (YYYY-MM-DD)"),
    db: Session = Depends(get_db),
    current_user: UserSchema = Depends(AuthService.get_current_user)
):
    """
    Get multiple days by their dates and return a dictionary with date strings as keys and their items as values.
    Example request: /items/?days=2023-01-01&days=2023-01-02
    Result: {'2023-01-01': [...], '2023-01-02': [...]}
    """
    items_by_day = PlannerDayItemService.get_items_by_days(db, days, current_user.id)
    return {day.isoformat(): items for day, items in items_by_day.items()}


@router.get("/items/range/", response_model=dict[dt.date, list[PlannerDayItemSchema]])
def get_items_by_range(
    start_date: dt.date = Query(..., description="Base date in ISO format (YYYY-MM-DD)"),
    days_count: int = Query(1, description="Number of days to fetch starting from start_date"),
    db: Session = Depends(get_db),
    current_user: UserSchema = Depends(AuthService.get_current_user)
):
    """
    Get items for a range of days starting from days_count.
    Example request: /items/range/?days_count=2026-02-02&days_count=3
    Result: {'2026-02-02': [...], '2026-02-03': [...], '2026-02-04': [...]}
    """
    return PlannerDayItemService.get_items_by_range(db, start_date, days_count, current_user.id)


@router.post("/items/", response_model=PlannerDayItemSchema)
def create_day_item(
    item: PlannerDayItemCreateSchema,
    db: Session = Depends(get_db),
    current_user: UserSchema = Depends(AuthService.get_current_user)
):
    return PlannerDayItemService.create_day_item(db=db, item=item, user_id=current_user.id)


@router.put("/items/{item_id}/", response_model=PlannerDayItemSchema)
def update_day_item(
    item_id: int,
    item: PlannerDayItemUpdateSchema,
    db: Session = Depends(get_db),
    current_user: UserSchema = Depends(AuthService.get_current_user)
):
    try:
        db_item = PlannerDayItemService.update_day_item(db, item_id=item_id, item=item, user_id=current_user.id)
    except ReminderError as exc:
        db.rollback()
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    if not db_item:
        raise HTTPException(status_code=404, detail="Item not found")

    return db_item


@router.delete("/items/{item_id}/", response_model=dict)
def delete_day_item(
    item_id: int,
    db: Session = Depends(get_db),
    current_user: UserSchema = Depends(AuthService.get_current_user)
):
    # Validate that the item exists and belongs to the current user
    db_item = PlannerDayItemService.get_day_item(db, item_id=item_id, user_id=current_user.id)
    if not db_item:
        raise HTTPException(status_code=404, detail="Item not found")

    success = PlannerDayItemService.delete_day_item(db, item_id=item_id, user_id=current_user.id)
    if not success:
        raise HTTPException(status_code=500, detail="Failed to delete item, try again later")
    return {"detail": "Item deleted successfully"}


@router.post("/items/reorder/", response_model=dict)
def reorder_day_items(
    request: ReorderDayItemsSchema,
    db: Session = Depends(get_db),
    current_user: UserSchema = Depends(AuthService.get_current_user)
):
    # Validate that the items exist and belong to the current user
    for item_id in request.ordered_item_ids:
        db_item = PlannerDayItemService.get_day_item(db, item_id=item_id, user_id=current_user.id)
        if not db_item:
            raise HTTPException(status_code=404, detail="One of the items was not found")

    success = PlannerDayItemService.reorder_day_items(db, request.ordered_item_ids, user_id=current_user.id)
    if not success:
        raise HTTPException(status_code=400, detail="Failed to reorder items, try again later")
    return {"detail": "Items reordered successfully"}


@router.post("/items/{item_id}/copy/", response_model=PlannerDayItemSchema)
def copy_day_item(
    request: CopyDayItemSchema,
    item_id: int,
    db: Session = Depends(get_db),
    current_user: UserSchema = Depends(AuthService.get_current_user)
):
    # Validate that the item exists and belongs to the current user
    db_item = PlannerDayItemService.get_day_item(db, item_id=item_id, user_id=current_user.id)
    if not db_item:
        raise HTTPException(status_code=404, detail="Item not found")

    new_db_item = PlannerDayItemService.copy_day_item(db, item_id=item_id, day=request.day, user_id=current_user.id)
    if not new_db_item:
        raise HTTPException(status_code=404, detail="Failed to copy item, try again later.")
    return new_db_item


@router.post("/items/{item_id}/snooze/", response_model=PlannerDayItemSchema)
def snooze_day_item(
    request: SnoozeDayItemSchema,
    item_id: int,
    db: Session = Depends(get_db),
    current_user: UserSchema = Depends(AuthService.get_current_user)
):
    # Validate that the item exists and belongs to the current user
    db_item = PlannerDayItemService.get_day_item(db, item_id=item_id, user_id=current_user.id)
    if not db_item:
        raise HTTPException(status_code=404, detail="Item not found")

    new_db_item = PlannerDayItemService.snooze_day_item(db, item_id=item_id, day=request.day, user_id=current_user.id)
    if not new_db_item:
        raise HTTPException(status_code=404, detail="Failed to snooze item, try again later")
    return new_db_item
