"""Run native NVIDIA ingestion and semantic compilation with the selected model."""

import json
import os
import re
import subprocess
import sys
from threading import Lock
from time import monotonic

import psycopg
from psycopg import sql

from realbench.connectors import Blocked, InvalidAnswer, model_completion, parse_object

def catalog_admin():
    return psycopg.connect(host=os.environ["POSTGRES_HOST"], port=os.environ["POSTGRES_PORT"],
                           user=os.environ["POSTGRES_USER"], password=os.environ["POSTGRES_PASSWORD"],
                           dbname=os.environ["REALBENCH_TEMPLATE_DB"], autocommit=True)

def drop_catalog(db_name):
    with catalog_admin() as connection:
        connection.execute(sql.SQL("DROP DATABASE IF EXISTS {} WITH (FORCE)").format(sql.Identifier(db_name)))

def build(payload):
    db_name = "rb_" + payload["id"]
    with catalog_admin() as connection:
        connection.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(db_name)))
    os.environ["POSTGRES_DATABASE"] = db_name
    try:
        # Run the migrations shipped in the pinned NVIDIA image.
        subprocess.run(["alembic", "upgrade", "head"], check=True, stdout=sys.stderr, timeout=90)
        return compile_catalog(payload)
    finally:
        drop_catalog(db_name)

def compile_catalog(payload):
    # Inject only the model invocation boundary before NVIDIA's pipeline imports it.
    # All catalog extraction, compilation, relationships and embedding remain upstream.
    from auto_ontology.utils import llm_invoke

    calls = []
    failures = []
    lock = Lock()
    provider, model = payload["provider"], payload["model"]
    credentials = payload["credentials"]

    def complete(prompt):
        try:
            raw, usage = model_completion(provider, model, prompt, credentials, max_tokens=4096)
        except Blocked as exc:
            with lock:
                failures.append(str(exc))
            raise
        with lock:
            calls.append(usage)
        return raw

    def structured(_client, messages, schema):
        prompt = "\n\n".join(f"{message.type}: {message.content}" for message in messages)
        prompt += "\nReturn only one JSON object that conforms to this schema:\n" + json.dumps(schema.model_json_schema())
        try:
            return schema.model_validate(parse_object(complete(prompt)))
        except (InvalidAnswer, ValueError):
            with lock:
                failures.append("The selected model did not satisfy an ontology schema")
            return None

    candidate = object()
    llm_invoke.get_llm_client = lambda **kwargs: candidate
    llm_invoke.get_non_reasoning_llm_client = lambda **kwargs: candidate
    llm_invoke.invoke_with_structured_output = structured
    llm_invoke.safe_invoke_text = lambda _client, text: complete(text)
    llm_invoke.invoke_text = lambda _client, text: complete(text)

    from auto_ontology.utils.embedding import embed_texts, get_embed_params
    from auto_ontology.vdb.postgres import PostgresVDB

    # The upstream default is 2048 dimensions. Detect the configured fixed
    # embedding model's actual shape before creating this run's pgvector tables.
    sample = embed_texts(["CRONUS warehouse schema"], get_embed_params(), "passage")[0]
    if not sample:
        raise Blocked("The fixed embedding model returned no vector")
    dimensions = len(sample)
    vendor_init = PostgresVDB.__init__

    def initialize_vectors(self, **kwargs):
        kwargs.setdefault("vector_size", dimensions)
        vendor_init(self, **kwargs)

    PostgresVDB.__init__ = initialize_vectors

    from auto_ontology.catalog.table_filter import TableFilter
    from auto_ontology.connectors.registry import create_connector
    from auto_ontology.dal import terms as vendor_terms
    from auto_ontology.ingestion_service.ingest import run_ingest
    from auto_ontology.semantic.compile import run_semantic_compilation

    smoke = os.getenv("REALBENCH_COMPILER_DEBUG") == "1" and payload.get("smoke")
    table_filter = TableFilter(allow=re.compile(r"^shipments$")) if smoke else None
    source = create_connector(os.environ["CONNECTION_STRINGS"], table_filter=table_filter)
    started = monotonic()
    try:
        run_ingest(source)
        ingested = monotonic()
        visits = run_semantic_compilation(source.database_name)
    finally:
        source.close()
    terms = vendor_terms.fetch_all_terms()
    if not calls:
        raise Blocked(failures[0] if failures else "The NVIDIA compiler did not call the selected model")
    if not terms:
        return {"state": "failed", "detail": "No glossary terms produced", "model_calls": len(calls),
                "model_errors": len(failures), "ingest_seconds": round(ingested - started, 2),
                "compile_seconds": round(monotonic() - ingested, 2), "terms": []}
    exported = []
    for term in terms:
        attributes = vendor_terms.fetch_column_attributes_by_term_id(term["id"])
        exported.append({**term, "attributes": attributes})
    return {"state": "ready", "scope": "smoke" if smoke else "full", "ingest_seconds": round(ingested - started, 2),
            "compile_seconds": round(monotonic() - ingested, 2), "table_visits": visits, "terms": exported,
            "model_calls": len(calls), "model_errors": len(failures),
            "embedding_model": os.getenv("EMBED_MODEL", ""), "embedding_dimensions": dimensions,
            "input_tokens": sum(call["input"] for call in calls), "output_tokens": sum(call["output"] for call in calls)}

if __name__ == "__main__":
    try:
        print(json.dumps(build(json.load(sys.stdin)), default=str))
    except Blocked as error:
        print("REALBENCH_ERROR: " + str(error))
        sys.exit(1)
