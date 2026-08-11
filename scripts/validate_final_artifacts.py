import json
import urllib.parse
from datetime import datetime, timezone
from pathlib import Path

def is_valid_url(url):
    if not url or not isinstance(url, str):
        return False
    try:
        parsed = urllib.parse.urlparse(url)
        return all([parsed.scheme in ["http", "https"], parsed.netloc])
    except Exception:
        return False

def validate_artifacts():
    data_dir = Path("s:/AI-Engineer-Internship/data")
    
    files = {
        "startups": data_dir / "startups.json",
        "products": data_dir / "products.json",
        "research_papers": data_dir / "research_papers.json",
        "jobs": data_dir / "jobs.json",
        "news": data_dir / "news.json",
        "entity_mappings": data_dir / "entity_mapping_log.json"
    }
    
    overall_pass = True
    stats = {}
    
    for name, path in files.items():
        print(f"=== {name.upper()} ===")
        if not path.exists():
            print(f"File {path.name}: MISSING")
            stats[name] = {"count": 0}
            continue
        
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except Exception as e:
            print(f"File {path.name}: MALFORMED JSON ({e})")
            overall_pass = False
            continue
            
        print(f"File {path.name}: EXISTS")
        
        if name == "entity_mappings":
            mappings = data.get("mappings", [])
            total = len(mappings)
            unique_keys = set()
            invalid_prov = 0
            for m in mappings:
                key = (m.get("original_name"), m.get("canonical_name"), m.get("entity_type"), m.get("source_url"))
                unique_keys.add(key)
                if not is_valid_url(m.get("source_url")):
                    invalid_prov += 1
                    
            print(f"Total mappings: {total}")
            print(f"Duplicate mappings: {total - len(unique_keys)}")
            print(f"Invalid provenance URLs: {invalid_prov}")
            stats[name] = {"count": total, "duplicates": total - len(unique_keys)}
            if total != len(unique_keys) or invalid_prov > 0:
                overall_pass = False
            continue
            
        if not isinstance(data, list):
            print(f"Error: Expected list, got {type(data).__name__}")
            overall_pass = False
            continue
            
        total = len(data)
        malformed = 0
        invalid_urls = 0
        urls = set()
        duplicates = 0
        github_repos = 0
        github_stars = 0
        stale = 0
        
        now = datetime.now(timezone.utc)
        
        for item in data:
            if not isinstance(item, dict):
                malformed += 1
                continue
            
            content = item.get("content", {})
            source = item.get("source", {})
            
            url = None
            if name == "startups": url = content.get("website")
            elif name == "products": url = content.get("productUrl")
            elif name == "research_papers": url = content.get("paper_url")
            elif name == "jobs": url = content.get("jobUrl")
            elif name == "news": url = content.get("articleUrl")
            
            if url:
                if url in urls:
                    duplicates += 1
                urls.add(url)
                
            source_url = source.get("url") if isinstance(source, dict) else None
            if not is_valid_url(source_url) and not is_valid_url(url):
                invalid_urls += 1
                
            if name == "research_papers":
                if content.get("github_url"):
                    github_repos += 1
                if content.get("github_stars") is not None:
                    github_stars += 1
                    
            date_str = None
            if name == "jobs": date_str = content.get("postedAt")
            elif name == "news": date_str = content.get("publishedAt")
            
            if date_str:
                try:
                    dt = datetime.fromisoformat(date_str.replace("Z", "+00:00"))
                    if (now - dt).total_seconds() > 86400:
                        stale += 1
                except Exception:
                    pass
                    
        print(f"Record count: {total}")
        print(f"Duplicates (by primary URL): {duplicates}")
        print(f"Malformed records: {malformed}")
        print(f"Invalid URLs: {invalid_urls}")
        
        if name == "research_papers":
            print(f"GitHub Repositories: {github_repos}")
            print(f"GitHub Stars: {github_stars}")
            
        if name in ["jobs", "news"]:
            print(f"Stale records (>24h): {stale}")
            if stale > 0:
                overall_pass = False
                
    print("\n==============================")
    if overall_pass:
        print("FINAL ARTIFACT VALIDATION: PASS")
    else:
        print("FINAL ARTIFACT VALIDATION: FAIL")

if __name__ == "__main__":
    validate_artifacts()
