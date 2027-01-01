from pathlib import Path

from degiro_connector.trading import get_company_logo, get_company_logo_url


def main() -> None:
    # No credentials, login, or TradingClient required.
    product_isin = "US0378331005"  # Apple
    logo_url = get_company_logo_url(product_isin)
    print(logo_url)

    logo = get_company_logo(product_isin, request_timeout=30.0)
    output = Path(f"apple-logo{logo.extension}")
    output.write_bytes(logo.content)
    print(f"Saved {len(logo.content)} bytes ({logo.content_type}) to {output}")


if __name__ == "__main__":
    main()
