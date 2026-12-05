"""Create the Agent Search data store for the policies: one document per clause.

    uv run --extra cloud python infra/setup_agent_search.py --project <project-id>

Creates (once) a structured search data store `askfirst-policy-clauses` in `global`, sets a
schema with the clause text searchable, and imports every clause from policies/*.md as one
document (id = clause id with "." as "_"). Re-running re-imports the clauses (FULL
reconciliation), so policy edits are picked up.

Cost: Standard edition search is free for the first 10,000 queries a month, then USD 1.50 per
1,000; index storage is free up to 10 GiB (these 3 policies are a few KB). Nothing here can be
spend-capped, so keep the demo within the free tier. Needs the Discovery Engine API enabled.
Delete after judging: gcloud or the console, Agent Search > Data stores.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app.policy.agent_search import DATA_STORE_ID, LOCATION, doc_id  # noqa: E402
from app.policy.corpus import load_clauses  # noqa: E402

SCHEMA = {
    "$schema": "https://json-schema.org/draft/2020-12/schema",
    "type": "object",
    "properties": {
        "clause_id": {"type": "string", "retrievable": True, "searchable": True},
        "policy": {"type": "string", "retrievable": True, "searchable": True},
        "section": {"type": "string", "retrievable": True, "searchable": True},
        "text": {"type": "string", "retrievable": True, "searchable": True},
    },
}


def main() -> int:
    from google.api_core.exceptions import AlreadyExists
    from google.cloud import discoveryengine_v1 as de

    ap = argparse.ArgumentParser()
    ap.add_argument("--project", required=True)
    args = ap.parse_args()
    collection = f"projects/{args.project}/locations/{LOCATION}/collections/default_collection"
    store = f"{collection}/dataStores/{DATA_STORE_ID}"

    stores = de.DataStoreServiceClient()
    try:
        op = stores.create_data_store(
            parent=collection,
            data_store=de.DataStore(
                display_name="AskFirst policy clauses",
                industry_vertical=de.IndustryVertical.GENERIC,
                solution_types=[de.SolutionType.SOLUTION_TYPE_SEARCH],
                content_config=de.DataStore.ContentConfig.NO_CONTENT,
            ),
            data_store_id=DATA_STORE_ID,
        )
        print("creating data store (about a minute)...", flush=True)
        op.result(timeout=600)
        print("created", store)
    except AlreadyExists:
        print("data store exists:", store)

    schemas = de.SchemaServiceClient()
    op = schemas.update_schema(
        request=de.UpdateSchemaRequest(
            schema=de.Schema(
                name=f"{store}/schemas/default_schema", json_schema=json.dumps(SCHEMA)
            ),
            allow_missing=True,
        )
    )
    op.result(timeout=600)
    print("schema set")

    clauses = load_clauses()
    docs = [
        de.Document(
            id=doc_id(c.id),
            struct_data={
                "clause_id": c.id,
                "policy": c.policy_title,
                "section": c.section,
                "text": c.text,
            },
        )
        for c in clauses
    ]
    documents = de.DocumentServiceClient()
    op = documents.import_documents(
        request=de.ImportDocumentsRequest(
            parent=f"{store}/branches/default_branch",
            inline_source=de.ImportDocumentsRequest.InlineSource(documents=docs),
            reconciliation_mode=de.ImportDocumentsRequest.ReconciliationMode.INCREMENTAL,
        )
    )
    result = op.result(timeout=900)
    errors = list(result.error_samples)
    print(f"imported {len(docs)} clauses; errors: {len(errors)}")
    for e in errors[:5]:
        print("  ", e.message)
    print("waiting 60 s for the index before a test search...", flush=True)
    time.sleep(60)
    search = de.SearchServiceClient()
    page = search.search(
        request=de.SearchRequest(
            serving_config=f"{store}/servingConfigs/default_search",
            query="can a manager approve a 4.2 lakh invoice",
            page_size=3,
        )
    )
    print("test search:", [r.document.id for r in page])
    return 0


if __name__ == "__main__":
    sys.exit(main())
