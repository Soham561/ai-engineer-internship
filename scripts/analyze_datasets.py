import json
from pathlib import Path

def analyze_dataset(file_path):
    path = Path(file_path)
    if not path.exists():
        return {"exists": False}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return {"exists": True, "valid_json": False}

    if not isinstance(data, list):
        return {"exists": True, "valid_json": True, "is_list": False}
    
    unique_ids = set()
    malformed = 0
    record_types = set()
    sources = set()
    has_all_fields = True

    for item in data:
        if not isinstance(item, dict):
            malformed += 1
            continue
        
        record_id = item.get("id") or item.get("content", {}).get("paper_url") or item.get("source_url") or str(item)
        unique_ids.add(record_id)
        
        if "recordType" in item:
            record_types.add(item["recordType"])
        
        if "source" in item and isinstance(item["source"], dict) and "name" in item["source"]:
            sources.add(item["source"]["name"])

    return {
        "exists": True,
        "valid_json": True,
        "is_list": True,
        "count": len(data),
        "unique": len(unique_ids),
        "malformed": malformed,
        "record_types": list(record_types),
        "sources": list(sources),
    }

files = ["data/startups.json", "data/products.json", "data/research_papers.json", "data/news.json", "data/jobs.json", "data/entity_mapping_log.json"]

print(f"{'File':<30} | {'Exists'} | {'Valid'} | {'Count':<6} | {'Unique':<6} | {'Malformed'}")
print("-" * 80)
for f in files:
    res = analyze_dataset(f)
    if not res.get("exists"):
        print(f"{f:<30} | {'No':<6} | {'N/A':<5} | {'N/A':<6} | {'N/A':<6} | {'N/A'}")
    elif not res.get("valid_json"):
        print(f"{f:<30} | {'Yes':<6} | {'No':<5} | {'N/A':<6} | {'N/A':<6} | {'N/A'}")
    else:
        print(f"{f:<30} | {'Yes':<6} | {'Yes':<5} | {res['count']:<6} | {res['unique']:<6} | {res['malformed']}")
        if "record_types" in res:
            print(f"  -> Record Types: {res['record_types']}")
