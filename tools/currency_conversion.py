from urllib.parse import quote
from langchain_core.tools import tool
import requests

from tools.runtime_keys import get_api_key


@tool
def get_conversion_factor(base_currency: str, target_currency: str) -> dict:
    """Get the conversion factor between two currencies."""
    api_key = get_api_key("EXCHANGE_API_KEY")
    if not api_key:
        return {"error": "ExchangeRate-API key is missing."}
    base = quote(base_currency.strip().upper(), safe="")
    target = quote(target_currency.strip().upper(), safe="")
    url = f"https://v6.exchangerate-api.com/v6/{api_key}/pair/{base}/{target}"
    try:
        response = requests.get(url, timeout=10)
        response.raise_for_status()
        data = response.json()
        if data.get("result") == "error":
            return {"error": data.get("error-type", "ExchangeRate-API error.")}
        return data
    except requests.exceptions.RequestException as e:
        return {"error": str(e)}


@tool
def convert_currency(base_currency_value:float, conversion_rate:float) -> float:
    """
    given a currency conversion rate this function calculates the target currency from 
    a given base currency value"""
    return base_currency_value*conversion_rate