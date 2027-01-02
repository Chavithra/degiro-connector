import requests

from degiro_connector.core.exceptions import (
    DeGiroHTTPError,
    DeGiroTransportError,
    DeGiroValidationError,
)
from degiro_connector.core.http import decode_response_text, redact_request_error
from degiro_connector.trading import urls
from degiro_connector.trading.models.company import CompanyProfile, CompanyRatios
from degiro_connector.trading.models.company_logo import CompanyLogo
from degiro_connector.trading.models.product import (
    EstimatesSummaries,
    FinancialStatements,
    StatementsWrapper,
    SummariesWrapper,
)
from degiro_connector.trading.operations import Operation
from degiro_connector.trading.transport import (
    AuthMode,
    Transport,
    TransportResponse,
    build_http_session,
    missing_default_headers,
    quote_path_segment,
)


def get_company_logo_url(product_isin: str) -> str:
    """Build a public logo URL without authentication or a network request."""
    encoded_isin = quote_path_segment(product_isin, name="product_isin")
    return f"{urls.COMPANY_LOGO}/{encoded_isin}"


def _extract_logo_content_type(response: requests.Response) -> str:
    content_type = (
        response.headers.get("Content-Type", "application/octet-stream")
        .split(";", 1)[0]
        .strip()
        .lower()
    ) or "application/octet-stream"
    if not content_type.startswith("image/") and (
        content_type != "application/octet-stream"
    ):
        raise DeGiroValidationError(
            raw_data=decode_response_text(response),
            cause=ValueError(f"Unexpected company logo content type: {content_type}"),
        )
    return content_type


def get_company_logo(
    product_isin: str,
    *,
    http_session: requests.Session | None = None,
    request_timeout: float = 30.0,
) -> CompanyLogo:
    """Download a public company logo using a fresh cookie-less session by default."""
    owns_http_session = http_session is None
    active_session = http_session if http_session is not None else build_http_session()
    url = get_company_logo_url(product_isin)
    headers = (
        None if owns_http_session else (missing_default_headers(active_session) or None)
    )
    try:
        failure: requests.RequestException | None = None
        try:
            response = active_session.get(url, headers=headers, timeout=request_timeout)
        except requests.RequestException as exc:
            failure = redact_request_error(exc, "")
        if failure is not None:
            # Raised outside ``except`` so the raw error is not kept as context.
            raise DeGiroTransportError(str(failure), failure) from failure

        if not 200 <= response.status_code < 300:
            raise DeGiroHTTPError(
                status_code=response.status_code,
                url=url,
                response_text=decode_response_text(response),
            )
        if not response.content:
            raise DeGiroValidationError(
                raw_data="",
                cause=ValueError("Company logo response was empty."),
            )
        return CompanyLogo(
            content=response.content,
            content_type=_extract_logo_content_type(response),
        )
    finally:
        if owns_http_session:
            active_session.close()


class CompanyService:
    def __init__(self, transport: Transport) -> None:
        self._transport = transport

    def _get_by_isin(
        self,
        *,
        base_url: str,
        operation: Operation,
        product_isin: str,
    ) -> TransportResponse:
        encoded_isin = quote_path_segment(product_isin, name="product_isin")
        return self._transport.request(
            method="GET",
            url=f"{base_url}/{encoded_isin}",
            operation=operation,
            auth=AuthMode.QUERY_AND_COOKIE,
        )

    def get_profile(self, product_isin: str) -> CompanyProfile:
        res = self._get_by_isin(
            base_url=urls.COMPANY_PROFILE,
            operation=Operation.COMPANY_GET_PROFILE,
            product_isin=product_isin,
        )
        return res.parse_model(CompanyProfile)

    def get_ratios(self, product_isin: str) -> CompanyRatios:
        res = self._get_by_isin(
            base_url=urls.COMPANY_RATIOS,
            operation=Operation.COMPANY_GET_RATIOS,
            product_isin=product_isin,
        )
        return res.parse_model(CompanyRatios)

    def get_financial_statements(self, product_isin: str) -> FinancialStatements:
        res = self._get_by_isin(
            base_url=urls.FINANCIAL_STATEMENTS,
            operation=Operation.COMPANY_GET_FINANCIAL_STATEMENTS,
            product_isin=product_isin,
        )
        return res.parse_model(StatementsWrapper).data

    def get_estimates_summaries(self, product_isin: str) -> EstimatesSummaries:
        res = self._get_by_isin(
            base_url=urls.ESTIMATES_SUMMARIES,
            operation=Operation.COMPANY_GET_ESTIMATES_SUMMARIES,
            product_isin=product_isin,
        )
        return res.parse_model(SummariesWrapper).data
