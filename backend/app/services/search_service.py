from typing import List, Dict
from ..config import settings


def web_search(query: str, max_results: int = 5) -> List[Dict]:
    if not settings.TAVILY_API_KEY:
        return []
    try:
        from tavily import TavilyClient
        client = TavilyClient(api_key=settings.TAVILY_API_KEY)
        response = client.search(query=query, search_depth="basic", max_results=max_results)
        return [
            {"title": r.get("title", ""), "url": r.get("url", ""), "content": r.get("content", "")}
            for r in response.get("results", [])
        ]
    except Exception as e:
        print(f"[search_service] 웹 검색 오류: {e}")
        return []
