from datetime import date as Date

from pydantic import BaseModel, Field

from degiro_connector.core.models.base import DeGiroExtraModel, ListOrNull


class SecuritiesLendingStatus(DeGiroExtraModel):
    status: str
    is_available: bool


class SecuritiesLending(BaseModel):
    data: SecuritiesLendingStatus


class SecuritiesLendingReportDateItem(DeGiroExtraModel):
    """Model for securities lending report date item.

    Note: Pydantic automatically parses ISO format date strings (YYYY-MM-DD)
    during deserialization/validation when converting from JSON or dict data.
    """

    date: Date


class SecuritiesLendingReportDate(DeGiroExtraModel):
    data: SecuritiesLendingReportDateItem


class SecuritiesLendingReportPosition(DeGiroExtraModel):
    accrual: float
    accrual_ccy: str
    custodian: str
    initial_accrual: float
    isin: str
    lending_rate: float
    loan_id: str
    loan_value: float
    loan_value_ccy: str
    market_value: float
    market_value_ccy: str
    price: float
    price_ccy: str
    product_id: str
    quantity: int | float
    revenue_status: str
    value: float


class SecuritiesLendingReportSnapshotItem(DeGiroExtraModel):
    accrual: float
    accrual_ccy: str
    client_id: str | None = None
    collateral_value: float | None = None
    collateral_value_ccy: str | None = None
    earning_to_date: float | None = None
    earning_to_date_ccy: str | None = None
    initial_accrual: float
    position_value: float | None = None
    position_value_ccy: str | None = None
    positions: list[SecuritiesLendingReportPosition] = Field(default_factory=list)


class SecuritiesLendingReportSnapshot(BaseModel):
    data: ListOrNull[SecuritiesLendingReportSnapshotItem] = Field(default_factory=list)
