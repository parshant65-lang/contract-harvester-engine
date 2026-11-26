#!/usr/bin/env python3
"""
25-Year Historical News Vaults Contract Miner (2001–2018)
Mines corporate order wins, infrastructure tenders, and contract awards from the user's
existing historical news vaults (Financial Express & Economic Times).
Runs 100% on GitHub Actions Cloud Runners.
"""
import os
import sys
import json
import gzip
import time
import re
import subprocess
from datetime import datetime, timezone
from contract_parser import parse_order_value, detect_client_sector, extract_client_name
from harvest_contracts import get_auth_remote, safe_git, VAULT_REPO, GITHUB_USER

SOURCE_VAULTS = [
    "financial-express-vault-1",
    "financial-express-vault-2",
    "economic-times-vault-1"
]

POSITIVE_PATTERNS = [
    r"(?i)\b(bagged|awarded|bags|secures|secured|won|wins)\b.*?\b(order|contract|tender|project|package|mandate)\b",
    r"(?i)\b(receipt|receiving|receives|received)\b.*?\b(of\s+)?(order|contract|loa|work\s+order)\b",
    r"(?i)\b(letter\s+of\s+award|loa|lowest\s+bidder|l1\s+bidder)\b"
]

NEGATIVE_PATTERNS = [
    r"(?i)\b(court\s+order|assessment\s+order|penalty|tax\s+demand|nclt|cirp)\b",
    r"(?i)\b(order\s+intake|order\s+backlog|order\s+book\s+stood)\b"
]

def is_contract_article(title: str, text: str) -> bool:
    combined = f"{title} {text[:300]}"
    if any(re.search(np, combined) for np in NEGATIVE_PATTERNS):
        return False
    return any(re.search(pp, combined) for pp in POSITIVE_PATTERNS)

def mine_vault(vault_name: str, pat: str, seen_ids: set, max_articles: int = 5000):
    """Clones a news vault (depth 1), scans for contract wins, and returns structured records."""
    temp_dir = os.path.abspath(f"temp_source_{vault_name}")
    if os.path.exists(temp_dir):
        subprocess.run(["rm", "-rf", temp_dir])
        
    remote_url = f"https://x-access-token:{pat}@github.com/{GITHUB_USER}/{vault_name}.git"
    print(f"[MINE] Accessing source vault: {vault_name}...")
    try:
        subprocess.check_output(["git", "clone", "--depth", "1", remote_url, temp_dir], stderr=subprocess.STDOUT)
    except Exception as e:
        print(f"[WARN] Could not clone {vault_name}: {e}")
        return []
        
    mined_contracts = []
    
    # Traverse data directory in source vault
    data_dir = os.path.join(temp_dir, "data")
    if not os.path.exists(data_dir):
        data_dir = temp_dir
        
    for root, _, files in os.walk(data_dir):
        for file in files:
            if len(mined_contracts) >= max_articles:
                break
                
            fpath = os.path.join(root, file)
            articles = []
            
            try:
                if file.endswith(".json.gz"):
                    with gzip.open(fpath, "rt", encoding="utf-8") as gz:
                        data = json.load(gz)
                        articles = data if isinstance(data, list) else [data]
                elif file.endswith(".json") and file not in ["checkpoint.json", "seen_ids.json"]:
                    with open(fpath, "r", encoding="utf-8") as f:
                        data = json.load(f)
                        articles = data if isinstance(data, list) else [data]
                elif file.endswith(".jsonl"):
                    with open(fpath, "r", encoding="utf-8") as f:
                        for line in f:
                            if line.strip():
                                articles.append(json.loads(line))
            except Exception:
                continue
                
            for art in articles:
                if len(mined_contracts) >= max_articles:
                    break
                    
                title = (art.get("title") or "").strip()
                content = (art.get("content") or art.get("body") or art.get("excerpt") or "").strip()
                link = art.get("link") or art.get("url") or ""
                date_str = art.get("date") or art.get("published_at") or art.get("date_gmt")
                
                cid = f"NEWS_{abs(hash(link or title))}"
                if cid in seen_ids:
                    continue
                    
                if is_contract_article(title, content):
                    full_text = f"{title} | {content[:400]}"
                    val = parse_order_value(full_text)
                    sec = detect_client_sector(full_text)
                    cli = extract_client_name(full_text)
                    
                    mined_contracts.append({
                        "id": cid,
                        "title": title,
                        "order_value_inr_cr": val,
                        "client_sector": sec,
                        "client_name": cli,
                        "published_date": date_str,
                        "source_article_url": link,
                        "summary": title,
                        "source_vault": vault_name,
                        "source": "HISTORICAL_NEWS_MINED"
                    })
                    seen_ids.add(cid)
                    
    # Clean up temp clone
    subprocess.run(["rm", "-rf", temp_dir])
    print(f"  -> {vault_name}: Successfully mined {len(mined_contracts)} genuine historical contracts!")
    return mined_contracts

def main():
    pat = os.environ.get("VAULT_PAT")
    if not pat:
        try:
            pat = subprocess.check_output(["gh", "auth", "token"]).decode().strip()
        except Exception:
            pass

    if not pat:
        print("[ERROR] Neither VAULT_PAT nor gh auth token found!")
        sys.exit(1)

    vault_dir = os.path.abspath("vault_work_contracts")
    remote_url = get_auth_remote(pat)

    if not os.path.exists(vault_dir):
        print(f"[INIT] Cloning {VAULT_REPO}...")
        safe_git(["git", "clone", "--depth", "1", remote_url, vault_dir], cwd=".")
    else:
        print(f"[INIT] Pulling latest {VAULT_REPO}...")
        safe_git(["git", "pull", "--rebase"], cwd=vault_dir)

    safe_git(["git", "config", "user.name", "ContractHarvesterBot"], cwd=vault_dir)
    safe_git(["git", "config", "user.email", "bot@contract-intelligence.internal"], cwd=vault_dir)

    seen_ids_path = os.path.join(vault_dir, "seen_ids.json")
    seen_ids = set()
    if os.path.exists(seen_ids_path):
        try:
            with open(seen_ids_path, "r", encoding="utf-8") as f:
                seen_ids = set(json.load(f))
        except Exception:
            seen_ids = set()

    ckpt_path = os.path.join(vault_dir, "checkpoint.json")
    if os.path.exists(ckpt_path):
        with open(ckpt_path, "r", encoding="utf-8") as f:
            ckpt = json.load(f)
    else:
        ckpt = {"vault": VAULT_REPO, "total_contracts_captured": 0, "total_order_value_inr_cr": 0.0}

    print("🚀 Mining 25-Year Historical Contracts from News Vaults (2001–2018)...")
    all_mined = []
    total_val_cr = 0.0

    for vault_name in SOURCE_VAULTS:
        records = mine_vault(vault_name, pat, seen_ids, max_articles=5000)
        all_mined.extend(records)
        for r in records:
            if r.get("order_value_inr_cr"):
                total_val_cr += r["order_value_inr_cr"]

    print(f"[HARVEST] Ingesting {len(all_mined)} Historical Contracts Mined from News Archives (₹{round(total_val_cr, 2)} Cr)...")

    if all_mined:
        master_path = os.path.join(vault_dir, "contracts_master.jsonl")
        with open(master_path, "a", encoding="utf-8") as f:
            for c in all_mined:
                f.write(json.dumps(c, ensure_ascii=False) + "\n")

        mined_dir = os.path.join(vault_dir, "data", "news_mined_contracts")
        os.makedirs(mined_dir, exist_ok=True)
        chunk_file = os.path.join(mined_dir, f"mined_contracts_{datetime.now().strftime('%Y-%m-%d_%H-%M-%S')}.json.gz")
        with gzip.open(chunk_file, "wt", encoding="utf-8") as gz:
            json.dump(all_mined, gz, indent=2, ensure_ascii=False)

        ckpt["total_contracts_captured"] = ckpt.get("total_contracts_captured", 0) + len(all_mined)
        ckpt["total_order_value_inr_cr"] = round(ckpt.get("total_order_value_inr_cr", 0.0) + total_val_cr, 2)
        ckpt["news_vaults_mined_timestamp"] = datetime.now(timezone.utc).isoformat()

        with open(ckpt_path, "w", encoding="utf-8") as f:
            json.dump(ckpt, f, indent=2)
        with open(seen_ids_path, "w", encoding="utf-8") as f:
            json.dump(sorted(list(seen_ids)), f)

        safe_git(["git", "add", "."], cwd=vault_dir)
        safe_git(["git", "commit", "-m", f"[NEWS-MINE] +{len(all_mined)} Historical Corporate Contracts (₹{round(total_val_cr, 2)} Cr) [skip ci]"], cwd=vault_dir)
        safe_git(["git", "push", "origin", "main"], cwd=vault_dir)
        print("✓ Mined Historical Contracts pushed to vault successfully!")
    else:
        print("[INFO] No new contracts mined from source vaults.")

if __name__ == "__main__":
    main()
