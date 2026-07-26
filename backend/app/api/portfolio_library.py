from fastapi import APIRouter, HTTPException

from app.core.portfolio_store import (
    SavedPortfolio,
    create_portfolio,
    delete_portfolio,
    list_portfolios,
    update_portfolio,
)

router = APIRouter(prefix="/portfolio-library", tags=["portfolio-library"])


@router.get("", response_model=list[SavedPortfolio])
def get_portfolios() -> list[SavedPortfolio]:
    return list_portfolios()


@router.post("", response_model=SavedPortfolio)
def post_portfolio(portfolio: SavedPortfolio) -> SavedPortfolio:
    return create_portfolio(portfolio)


@router.put("/{portfolio_id}", response_model=SavedPortfolio)
def put_portfolio(portfolio_id: str, portfolio: SavedPortfolio) -> SavedPortfolio:
    updated = update_portfolio(portfolio_id, portfolio)
    if updated is None:
        raise HTTPException(status_code=404, detail="Portfolio not found")
    return updated


@router.delete("/{portfolio_id}")
def delete_portfolio_route(portfolio_id: str) -> dict[str, bool]:
    deleted = delete_portfolio(portfolio_id)
    if not deleted:
        raise HTTPException(status_code=404, detail="Portfolio not found")
    return {"ok": True}
