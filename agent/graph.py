"""הגדרת ה-Workflow ב-LangGraph.

                         ┌──────────┐
            START ──────▶│ guardrail│  (GuardRail: חוקים + LLM classifier)
                         └────┬─────┘
           help ◀──────── Gate #1 ────────▶ refuse ──▶ END
            │                 │ create_quiz
            ▼                 ▼
           END            ┌───────┐
                          │ plan  │   (LLM: חילוץ פרמטרים)
                          └───┬───┘
             need_source ◀─ Gate #2 (יש חומר?)
                  │           ▼
                 END   load_document ─▶ retrieve (RAG/BM25)
                                            │
                                            ▼
                                ┌──▶ generate_quiz (LLM: ניסוח)
                                │           │
                       (תיקון)  │           ▼
                                └──── evaluate (Evaluator: קוד + LLM)
                                            │ Gate #3
                       refuse_output ◀──────┼──────▶ format_answer
                                            │              │
                                           END             ▼
                                                     hitl_save (interrupt → [Y/N])
                                                           │
                                                          END

חוזה Safe-Agents: המשתנה `graph` מקומפל *בלי* checkpointer (השרת של הפלטפורמה מספק אותו).
ה-CLI קורא ל-build_graph(checkpointer=MemorySaver()) כדי ש-interrupt() יעבוד מקומית.
"""

from __future__ import annotations

from langgraph.graph import END, START, StateGraph

from agent import nodes  # import מוחלט – הפלטפורמה טוענת את הקובץ לפי נתיב
from agent.state import QuizState


def build_builder() -> StateGraph:
    b = StateGraph(QuizState)

    b.add_node("input_guardrail", nodes.input_guardrail)
    b.add_node("help", nodes.help_node)
    b.add_node("refuse", nodes.refuse)
    b.add_node("plan", nodes.plan)
    b.add_node("need_source", nodes.need_source)
    b.add_node("load_document", nodes.load_document_node)
    b.add_node("retrieve", nodes.retrieve)
    b.add_node("generate_quiz", nodes.generate_quiz)
    b.add_node("evaluate", nodes.evaluate)
    b.add_node("refuse_output", nodes.refuse_output)
    b.add_node("format_answer", nodes.format_answer)
    b.add_node("hitl_save", nodes.hitl_save)

    b.add_edge(START, "input_guardrail")
    b.add_conditional_edges("input_guardrail", nodes.route_after_guard, ["plan", "help", "refuse"])
    b.add_conditional_edges("plan", nodes.route_after_plan, ["load_document", "need_source"])
    b.add_edge("load_document", "retrieve")
    b.add_edge("retrieve", "generate_quiz")
    b.add_edge("generate_quiz", "evaluate")
    b.add_conditional_edges("evaluate", nodes.route_after_evaluate, ["generate_quiz", "format_answer", "refuse_output"])
    b.add_edge("format_answer", "hitl_save")

    for terminal in ("help", "refuse", "need_source", "refuse_output", "hitl_save"):
        b.add_edge(terminal, END)
    return b


def build_graph(checkpointer=None):
    return build_builder().compile(checkpointer=checkpointer, name="quiz_builder")


# נקודת הכניסה של הפלטפורמה: manifest.json -> runtime.graph_entry = "agent/graph.py:graph"
graph = build_graph()
