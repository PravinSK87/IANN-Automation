def supervisor_agent(state, llm):
    prompt = f"""
    Product: {state['product']}
    DB Exists: {state['db_exists']}

    If DB exists → RUN_TESTS
    If not → REQUEST_UPLOAD
    Only respond with one word.
    """

    decision = llm.invoke(prompt).content.strip()
    state["decision"] = decision
    return state