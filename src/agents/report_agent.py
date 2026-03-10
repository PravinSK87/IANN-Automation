def report_agent(state, llm):

    prompt = f"""
    Generate executive summary.

    Product: {state['product']}
    Analysis: {state['analysis']}
    """

    response = llm.invoke(prompt)
    state["report"] = response.content
    return state