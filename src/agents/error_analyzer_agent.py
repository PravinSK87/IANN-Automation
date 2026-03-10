from langchain_openai import ChatOpenAI
from langchain_core.prompts import ChatPromptTemplate
from dotenv import load_dotenv
import json
import os

load_dotenv()

llm = ChatOpenAI(
    api_key=os.getenv("OPENAI_API_KEY"),
    model="gpt-4o-mini",
    temperature=0
)

class ErrorAnalyzerAgent:

    def analyze(self, error_response):

        error_message = error_response.get("error", {}).get("message", "")

        prompt = ChatPromptTemplate.from_template("""
        SAP returned this error:

        {error}

        1. Identify root cause
        2. Identify failing field
        3. Suggest fix
        4. Return JSON:
        {{
            "root_cause": "...",
            "field": "...",
            "suggested_fix": "..."
        }}
        """)

        chain = prompt | llm

        response = chain.invoke({
            "error": error_message
        })

        try:
            result = json.loads(response.content)
            result["status"] = "FAILED"
            return result
        except:
            return {
                "status": "FAILED",
                "root_cause": error_message,
                "suggested_fix": "Manual check required"
            }