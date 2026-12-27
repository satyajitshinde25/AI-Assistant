from tools.search_tool import search_tool

result = search_tool.invoke({
    "query": "Latest developments in LangGraph",
    "max_result": 5
})

print(result)