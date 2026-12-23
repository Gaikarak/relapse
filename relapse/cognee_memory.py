"""Memory as a Cognee knowledge graph: incidents linked to causes, causes to services, services to what they call.

Recall has two halves. The vector index finds past incidents whose symptom reads like this one, then the graph gives
each incident its cause, its fix and the services downstream. Embeddings run locally and no LLM key is needed,
because what we store is already structured. Nothing has to be extracted from prose.
"""

from __future__ import annotations

import asyncio
import copy
import json
import os
import threading
from pathlib import Path
from uuid import NAMESPACE_URL, uuid5

from .memory import symptom_text
from .shop.lab import TOPOLOGY


def _configure(root: Path) -> None:
    """Cognee reads its settings from the environment when it is first imported."""
    root = root.resolve()
    for key, value in {
        "SYSTEM_ROOT_DIRECTORY": root / "system", "DATA_ROOT_DIRECTORY": root / "data", "CACHE_ROOT_DIRECTORY": root / "cache",
        "COGNEE_LOGS_DIR": root / "logs", "EMBEDDING_PROVIDER": "fastembed", "EMBEDDING_MODEL": "BAAI/bge-small-en-v1.5",
        "EMBEDDING_DIMENSIONS": "384", "ENABLE_BACKEND_ACCESS_CONTROL": "false", "CACHING": "false", "TELEMETRY_DISABLED": "1", "LOG_LEVEL": "ERROR",
    }.items():
        os.environ.setdefault(key, str(value))


class CogneeMemory:
    name = "cognee"
    MAX_DISTANCE = 0.12  # cosine distance; see docs/decisions/0003-memory.md for how it was chosen

    scope = "shop"

    def __init__(self, root: Path | str):
        _configure(Path(root))
        self._loop = asyncio.new_event_loop()  # Cognee is async and binds its engines to one loop
        threading.Thread(target=self._loop.run_forever, daemon=True).start()
        self._run(self._open())

    def scoped(self, scope: str) -> CogneeMemory:
        """The same store seen through a separate history, so parallel benchmark trials cannot learn from each other."""
        view = copy.copy(self)
        view.scope = scope
        return view

    def _run(self, work):
        return asyncio.run_coroutine_threadsafe(work, self._loop).result(timeout=120)

    async def _open(self) -> None:
        from cognee.infrastructure.databases.graph import get_graph_engine
        from cognee.infrastructure.databases.vector import get_vector_engine
        from cognee.infrastructure.engine import DataPoint
        from cognee.modules.engine.operations.setup import setup
        from cognee.tasks.storage import add_data_points

        class Service(DataPoint):
            name: str
            calls: list[Service] = []
            metadata: dict = {"index_fields": []}

        class Cause(DataPoint):
            name: str
            breaks: Service
            metadata: dict = {"index_fields": []}

        class Fix(DataPoint):
            name: str
            metadata: dict = {"index_fields": []}

        class PastIncident(DataPoint):
            symptom: str
            body: str
            scope: str
            caused_by: Cause
            fixed_by: Fix
            metadata: dict = {"index_fields": ["symptom"]}

        Service.model_rebuild(_types_namespace={"Service": Service})
        self.Service, self.Cause, self.Fix, self.PastIncident = Service, Cause, Fix, PastIncident
        self._add, self._vector_engine, self._graph_engine = add_data_points, get_vector_engine, get_graph_engine
        await setup()
        await self._add([self._service("storefront")])

    def _service(self, name: str):
        return self.Service(id=uuid5(NAMESPACE_URL, f"service:{name}"), name=name, calls=[self._service(n) for n in TOPOLOGY.get(name, [])])

    async def _remember(self, incident: dict) -> None:
        cause = self.Cause(id=uuid5(NAMESPACE_URL, f"cause:{incident['cause']}"), name=incident["cause"], breaks=self._service(incident["service"]))
        fix = self.Fix(id=uuid5(NAMESPACE_URL, f"fix:{incident['fix_text']}"), name=incident["fix_text"])
        await self._add([self.PastIncident(id=uuid5(NAMESPACE_URL, f"incident:{incident['id']}"), symptom=symptom_text(incident["symptom"]),
                                           body=json.dumps(incident), scope=self.scope, caused_by=cause, fixed_by=fix)])

    async def _incidents(self) -> list[tuple[str, dict]]:
        nodes, _ = await (await self._graph_engine()).get_graph_data()
        return [(str(node_id), node) for node_id, node in nodes if node.get("type") == "PastIncident" and node["scope"] == self.scope]

    async def _recall(self, symptom: dict, k: int) -> list[dict]:
        vectors = self._vector_engine()
        if not await vectors.has_collection("PastIncident_symptom"):
            return []
        hits = await vectors.search("PastIncident_symptom", query_text=symptom_text(symptom), query_vector=None, limit=200)
        graph, best = await self._graph_engine(), {}
        for hit in sorted(hits, key=lambda h: h.score):  # nearest first, one per cause
            if hit.score > self.MAX_DISTANCE:
                break
            node = await graph.get_node(str(hit.id))
            if not node or node["scope"] != self.scope:
                continue
            past, links = json.loads(node["body"]), {edge["relationship_name"]: other for _, edge, other in await graph.get_connections(str(hit.id))}
            cause = links["caused_by"]["name"]
            best.setdefault(cause, {**past, "cause": cause, "fix_text": links["fixed_by"]["name"], "similarity": round(1 - hit.score, 2)})
        return list(best.values())[:k]

    async def _clear(self) -> None:
        ids = [node_id for node_id, _ in await self._incidents()]
        if ids:
            await (await self._graph_engine()).delete_nodes(ids)
            await self._vector_engine().delete_data_points("PastIncident_symptom", ids)

    def recall(self, symptom: dict, k: int = 3) -> list[dict]:
        return self._run(self._recall(symptom, k))

    def remember(self, incident: dict) -> None:
        self._run(self._remember(incident))

    def all(self) -> list[dict]:
        found = [json.loads(node["body"]) for _, node in self._run(self._incidents())]
        return sorted(found, key=lambda i: -i["at"])

    def clear(self) -> None:
        self._run(self._clear())
