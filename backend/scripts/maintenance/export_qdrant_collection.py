"""
scripts/maintenance/export_qdrant_collection.py — xuất / nạp lại 1 collection Qdrant dạng JSONL nén (thay snapshot khi snapshot lỗi: bind
mount Windows để lại mục WAL "ma" → POST /snapshots báo "Error while archiving WAL", 28/11/2026). CHỈ ĐỌC khi export.

    python -m scripts.maintenance.export_qdrant_collection export airline_kb_vi_v2_b <file.jsonl.gz>
    python -m scripts.maintenance.export_qdrant_collection import <file.jsonl.gz> <collection mới>     # tạo collection mới rồi upsert

Dòng 1: {"collection", "config"} (vectors / sparse_vectors / payload index); mỗi dòng sau: 1 point {id, vector
{dense: [...], sparse: {indices, values}}, payload}. Import từ chối ghi vào collection đã tồn tại.
"""
import gzip
import json
import sys

SCROLL_PAGE = 256


def main(argv: list[str]) -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):          # console Windows (cp1252) không in được tiếng Việt
            stream.reconfigure(encoding="utf-8", errors="replace")
    if len(argv) == 3 and argv[0] == "export":
        return export(argv[1], argv[2])
    if len(argv) == 3 and argv[0] == "import":
        return restore(argv[1], argv[2])
    print(__doc__)
    return 1


def export(collection: str, path: str) -> int:
    from app.ai_orchestrator.rag.qdrant_store import get_client

    client = get_client()
    info = client.get_collection(collection)
    config = {"vectors": {name: {"size": params.size, "distance": params.distance.value}
                          for name, params in info.config.params.vectors.items()},
              "sparse_vectors": {name: {"modifier": params.modifier.value if params.modifier else None}
                                 for name, params in (info.config.params.sparse_vectors or {}).items()},
              "payload_schema": {name: schema.data_type.value for name, schema in (info.payload_schema or {}).items()}}
    count, offset = 0, None
    with gzip.open(path, "wt", encoding="utf-8") as file:
        file.write(json.dumps({"collection": collection, "config": config}, ensure_ascii=False) + "\n")
        while True:
            points, offset = client.scroll(collection, limit=SCROLL_PAGE, offset=offset, with_payload=True,
                                           with_vectors=True)
            for point in points:
                vectors = {}
                for name, value in (point.vector or {}).items():
                    vectors[name] = ({"indices": value.indices, "values": value.values} if hasattr(value, "indices")
                                     else value)
                file.write(json.dumps({"id": str(point.id), "vector": vectors, "payload": point.payload},
                                      ensure_ascii=False) + "\n")
                count += 1
            if offset is None:
                break
    print(f"{collection}: {count} point → {path}")
    return 0


def restore(path: str, collection: str) -> int:
    from qdrant_client import models

    from app.ai_orchestrator.rag.qdrant_store import get_client

    client = get_client()
    if client.collection_exists(collection):
        raise SystemExit(f"{collection} đã tồn tại — không ghi đè")
    with gzip.open(path, "rt", encoding="utf-8") as file:
        header = json.loads(file.readline())
        config = header["config"]
        client.create_collection(
            collection,
            vectors_config={name: models.VectorParams(size=params["size"], distance=models.Distance(params["distance"]))
                            for name, params in config["vectors"].items()},
            sparse_vectors_config={name: models.SparseVectorParams(
                modifier=models.Modifier(params["modifier"]) if params["modifier"] else None)
                for name, params in config["sparse_vectors"].items()})
        for name, data_type in config["payload_schema"].items():
            client.create_payload_index(collection, field_name=name, field_schema=models.PayloadSchemaType(data_type))
        batch, count = [], 0
        for line in file:
            row = json.loads(line)
            vector = {name: (models.SparseVector(**value) if isinstance(value, dict) else value)
                      for name, value in row["vector"].items()}
            batch.append(models.PointStruct(id=row["id"], vector=vector, payload=row["payload"]))
            if len(batch) >= SCROLL_PAGE:
                client.upsert(collection, points=batch, wait=True)
                count += len(batch)
                batch = []
        if batch:
            client.upsert(collection, points=batch, wait=True)
            count += len(batch)
    print(f"{path} → {collection}: {count} point")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
