from langchain_core.tools import tool
import requests

from tools.runtime_keys import get_api_key

@tool
def get_stock_price(symbol: str) -> dict:
    """
    Fetch the latest available stock quote for a given symbol.
    Example: AAPL, TSLA, IBM.
    """
    api_key = get_api_key("STOCK_API_KEY")
    if not api_key:
        return {"error": "Alpha Vantage API key is missing."}
    url = "https://www.alphavantage.co/query"
    params = {
        "function": "GLOBAL_QUOTE",
        "symbol": symbol.upper(),
        "apikey": api_key
    }
    try:
        response = requests.get(url, params=params, timeout=10)
        response.raise_for_status()
        data = response.json()
        if "Error Message" in data:
            return {"error": data["Error Message"]}
        if "Note" in data or "Information" in data:
            return {"error": data.get("Note") or data.get("Information")}
        return data
    except requests.exceptions.RequestException as e:
        return {"error": str(e)}