"""The run as a graph with three human gates.

    ingest -> G0 -> extract -> fill -> assemble -> G1 -> narrate -> render -> G2

* G0  a reviewer confirms the policy version and checksum, the readings of ambiguous rules, the bank parameters'
      date and how each document may be used. No field is extracted from a document, and nothing reaches a model,
      before its class is confirmed.
* G1  a reviewer resolves the findings, decides the rules left to judgement and enters what only a person can.
      The gate stays open, answer after answer, until the reviewer says it is complete.
* G2  the preparer submits the rendered files, a different person checks them, a third approves or returns them.

Everything that decides (what an answer means, who may give it, what it changes) is a pure function in `gates`;
`nodes` and `engine` only wire it to LangGraph and to the audit trail. See `gates` for why an answer is checked
before the graph is resumed.
"""
