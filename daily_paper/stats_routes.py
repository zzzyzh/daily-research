from fastapi import APIRouter, Query

from . import stats


router = APIRouter(prefix='/api/stats')


@router.get('')
def summary(days: int = Query(default=365, ge=30, le=1096)):
    return stats.statistics(days)
