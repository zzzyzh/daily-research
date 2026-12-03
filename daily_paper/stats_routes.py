from typing import Optional

from fastapi import APIRouter, HTTPException, Query

from . import stats


router = APIRouter(prefix='/api/stats')


@router.get('')
def summary(days: Optional[int] = Query(default=None, ge=30, le=1096),
            year: Optional[int] = Query(default=None, ge=1, le=9999),
            month: Optional[int] = Query(default=None, ge=1, le=12)):
    try:
        return stats.statistics(days, year=year, month=month)
    except stats.InvalidPeriod as error:
        raise HTTPException(422, str(error)) from error
