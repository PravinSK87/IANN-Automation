from langgraph.graph import StateGraph
from src.agents import analysis_agent
from src.agents import report_agent
from src.gen_testcase import generate_test_case
from src.json_engine.json_lookup import fetch_json_by_pakket_list
#from backbone.validation_engine import run_validation
from llm.ollama_client import get_llm

llm = get_llm()

def build_graph():

    workflow = StateGraph(dict)

    workflow.add_node("create_tests", generate_test_case)
    workflow.add_node("fetch_json", fetch_json_by_pakket_list)
   # workflow.add_node("validate", run_validation)
    workflow.add_node("analysis", lambda s: analysis_agent(s, llm))
    workflow.add_node("report", lambda s: report_agent(s, llm))

    workflow.set_entry_point("create_tests")

    workflow.add_edge("create_tests", "fetch_json")
    workflow.add_edge("fetch_json", "analysis")
    #workflow.add_edge("validate", "analysis")
    workflow.add_edge("analysis", "report")

    return workflow.compile()