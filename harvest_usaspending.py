#!/usr/bin/env python3
"""
Global Mega Contracts & Defense Harvester (USASpending API)
Captures US Federal defense, aerospace, and tech contracts awarded to top global prime contractors.
Runs 100% on GitHub Actions Cloud Runners.
"""
import os
import sys
import json
import gzip
import time
import subprocess
import requests
from datetime import datetime, timezone
from harvest_contracts import get_auth_remote, safe_git, VAULT_REPO, GITHUB_USER

TOP_CONTRACTORS = [
    "LOCKHEED MARTIN", "PALANTIR", "BOEING", "GENERAL DYNAMICS",
    "NORTHROP GRUMMAN", "RAYTHEON", "RTX", "L3HARRIS",
    "BOOZ ALLEN HAMILTON", "LEIDOS", "MICROSOFT", "AMAZON WEB SERVICES"
]

def fetch_us_contracts():
    url = "https://api.usaspending.gov/api/v2/search/spending_by_award/"
    headers = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"}
    
    all_awards = []
    
    # Query top contractors
    for contractor in TOP_CONTRACTORS:
        payload = {
            "filters": {
                "time_period": [
                    {"start_date": "2024-01-01", "end_date": "2026-11-25"}
                ],
                "award_type_codes": ["A", "B", "C", "D"],
                "recipient_search_text": [contractor]
            },
            "fields": [
                "Award ID", "Recipient Name", "Award Amount",
                "Description", "Awarding Agency", "Awarding Sub Agency", "Action Date"
            ],
            "limit": 50,
            "page": 1
        }
        
        for attempt in range(3):
            try:
                r = requests.post(url, json=payload, headers=headers, timeout=20)
                if r.status_code == 200:
                    results = r.json().get("results", [])
                    print(f"[API] {contractor}: Fetched {len(results)} awards.")
                    all_awards.extend(results)
                    break
                time.sleep(2)
            except Exception as e:
                print(f"[WARN] Error fetching {contractor}: {e}")
                time.sleep(2)
                
        time.sleep(1)
        
    return all_awards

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

    print("🚀 Fetching Global Defense & Mega Contracts (USASpending)...")
    raw_awards = fetch_us_contracts()
    print(f"  -> Total raw awards fetched: {len(raw_awards)}")

    parsed_contracts = []
    total_val_usd = 0.0
    total_val_inr_cr = 0.0

    for a in raw_awards:
        award_id = a.get("Award ID") or str(hash(str(a)))
        cid = f"USA_{award_id}"
        if cid in seen_ids:
            continue

        usd_amt = float(a.get("Award Amount") or 0.0)
        # Convert to INR Cr (@ 84 INR/USD, 1 Cr = 10,000,000 INR -> $1M = 8.4 Cr)
        inr_cr = round((usd_amt * 84.0) / 10000000.0, 2) if usd_amt > 0 else 0.0

        contractor = a.get("Recipient Name") or "Global Contractor"
        agency = a.get("Awarding Agency") or "US Federal Government"
        sub_agency = a.get("Awarding Sub Agency")
        desc = a.get("Description") or "Federal Procurement Contract"
        action_date = a.get("Action Date")

        record = {
            "id": cid,
            "contractor": contractor,
            "symbol": contractor.split()[0],
            "award_amount_usd": usd_amt,
            "order_value_inr_cr": inr_cr,
            "client_sector": "Global Defense, Aerospace & Tech",
            "awarding_agency": f"{agency} ({sub_agency})" if sub_agency else agency,
            "announcement_time": action_date,
            "summary": desc,
            "source": "USASPENDING_GOV"
        }

        parsed_contracts.append(record)
        seen_ids.add(cid)
        total_val_usd += usd_amt
        total_val_inr_cr += inr_cr

    print(f"[HARVEST] Ingesting {len(parsed_contracts)} Global Mega Contracts (${round(total_val_usd/1e6, 2)}M USD / ₹{round(total_val_inr_cr, 2)} Cr)...")

    if parsed_contracts:
        master_path = os.path.join(vault_dir, "contracts_master.jsonl")
        with open(master_path, "a", encoding="utf-8") as f:
            for c in parsed_contracts:
                f.write(json.dumps(c, ensure_ascii=False) + "\n")

        defense_dir = os.path.join(vault_dir, "data", "global_defense")
        os.makedirs(defense_dir, exist_ok=True)
        chunk_file = os.path.join(defense_dir, f"global_defense_{datetime.now().strftime('%Y-%m-%d_%H-%M-%S')}.json.gz")
        with gzip.open(chunk_file, "wt", encoding="utf-8") as gz:
            json.dump(parsed_contracts, gz, indent=2, ensure_ascii=False)

        ckpt["total_contracts_captured"] = ckpt.get("total_contracts_captured", 0) + len(parsed_contracts)
        ckpt["total_order_value_inr_cr"] = round(ckpt.get("total_order_value_inr_cr", 0.0) + total_val_inr_cr, 2)
        ckpt["global_defense_last_sync"] = datetime.now(timezone.utc).isoformat()

        with open(ckpt_path, "w", encoding="utf-8") as f:
            json.dump(ckpt, f, indent=2)
        with open(seen_ids_path, "w", encoding="utf-8") as f:
            json.dump(sorted(list(seen_ids)), f)

        safe_git(["git", "add", "."], cwd=vault_dir)
        safe_git(["git", "commit", "-m", f"[GLOBAL-HARVEST] +{len(parsed_contracts)} Global Defense & Tech Contracts (${round(total_val_usd/1e6, 1)}M USD) [skip ci]"], cwd=vault_dir)
        safe_git(["git", "push", "origin", "main"], cwd=vault_dir)
        print("✓ Global Mega Contracts pushed to vault successfully!")
    else:
        print("[INFO] No new global contracts to ingest.")

if __name__ == "__main__":
    main()
