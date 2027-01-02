from typing import Any

from degiro_connector.core.models.base import DeGiroModel


class CompanyRatios(DeGiroModel):
    data: dict[str, Any]


class CompanyProfile(DeGiroModel):
    data: dict[str, Any]
