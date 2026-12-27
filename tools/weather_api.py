from langchain_core.tools import tool
import requests

from tools.runtime_keys import get_api_key

@tool
def get_weather(city: str) -> dict:
    """
    Fetch the latest Weather condition of any city, just pass the exact city name in string and you get the weather.
    """
    api_key = get_api_key("WEATHER_API_KEY")
    if not api_key:
        return {"error": "Weather API key is missing."}
    url = "https://api.weatherapi.com/v1/current.json"
    params = {
        "key": api_key,
        "q": city,
    }

    try:
        response = requests.get(url, params=params, timeout=10)
        response.raise_for_status()
        data = response.json()
        if "error" in data:
            err = data["error"]
            return {"error": err.get("message", str(err)) if isinstance(err, dict) else str(err)}
        return data
    except requests.exceptions.RequestException as e:
        return {"error": str(e)}