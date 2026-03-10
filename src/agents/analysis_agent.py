def analysis_agent(state, llm):

    failures = [
        r for r in state["validation_results"]
        if r["Result"] == "FAIL"
    ]

    if not failures:
        state["analysis"] = "All tests passed."
        return state

    prompt = f"""
    You are an insurance QA expert.
    Failures: {failures}

    Identify root cause and severity.
    """

    response = llm.invoke(prompt)
    state["analysis"] = response.content
    return state