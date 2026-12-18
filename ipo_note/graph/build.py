"""The graph itself: the steps in order, the three gates, and where a rejected or returned run goes next."""

from __future__ import annotations

from typing import Any

from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.graph import END, START, StateGraph

from ipo_note.graph.nodes import make_nodes, route_g0, route_g1, route_g2
from ipo_note.graph.runtime import Runtime
from ipo_note.graph.state import RunValues


def build_graph(rt: Runtime, saver: BaseCheckpointSaver[Any]) -> Any:
    """    ingest -> g0 -> extract -> fill -> assemble -> second_read -> g1 -> narrate -> render -> g2 -> end

    g0 and g1 take answers until the gate is satisfied; g2 sends a returned run back through assemble to g1, so the
    working is read at the time of the new pass and the next render is the next version."""
    nodes = make_nodes(rt)
    graph: StateGraph[Any, Any, Any, Any] = StateGraph(RunValues)
    for name, node in nodes.items():
        graph.add_node(name, node)  # type: ignore[call-overload]  # its overloads cannot see a total=False TypedDict
    graph.add_edge(START, "ingest")
    graph.add_edge("ingest", "g0")
    graph.add_conditional_edges("g0", route_g0, {"g0": "g0", "extract": "extract"})
    graph.add_edge("extract", "fill")
    graph.add_edge("fill", "assemble")
    graph.add_edge("assemble", "second_read")
    graph.add_edge("second_read", "g1")
    graph.add_conditional_edges("g1", route_g1, {"g1": "g1", "narrate": "narrate"})
    graph.add_edge("narrate", "render")
    graph.add_edge("render", "g2")
    graph.add_conditional_edges("g2", route_g2, {"g2": "g2", "assemble": "assemble", "end": END})
    return graph.compile(checkpointer=saver)
