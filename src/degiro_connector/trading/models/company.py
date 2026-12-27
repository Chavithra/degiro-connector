from typing import Any

from pydantic import BaseModel


class CompanyRatios(BaseModel):
    data: dict[str, Any]


class CompanyProfile(BaseModel):
    data: dict[str, Any]
