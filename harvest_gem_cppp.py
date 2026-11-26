#!/usr/bin/env python3
"""
GeM & CPPP Government Procurement & Tender Harvester
Captures direct Indian government ministry purchases, tender notices, and contract awards.
Runs 100% on GitHub Actions Cloud Runners.
"""
import os
import sys
import json
import gzip
import time
import re
import xml.etree.ElementTree as ET
import subprocess
import requests
from datetime import datetime, timezone
from bs4 import BeautifulSoup
from contract_parser import parse_order_value, detect_client_sector
from harvest_contracts import get_auth_remote, safe_git, VAULT_REPO, GITHUB_USER

def fetch_gem_bids():
    """Scrapes public tenders and bids from Government e-Marketplace (GeM)."""
    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/128.0.0.0 Safari/537.36",
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8"
    }
    url = "https://bidplus.gem.gov.in/all-bids"
    bids = []
    
    for attempt in range(3):
        try:
            r = requests.get(url, headers=headers, timeout=25)
            if r.status_code == 200:
                soup = BeautifulSoup(r.text, "html.parser")
                # Look for bid cards
                card_blocks = soup.find_all("div", class_=re.compile(r"card|bid_card|border", re.I))
                for card in card_blocks:
                    text = card.get_text(" ", strip=True)
                    if "bid no" in text.lower() or "gem/" in text.lower():
                        # Extract bid number
                        bid_m = re.search(r"(GEM/\d{4}/[A-Z]/\d+)", text, re.I)
                        bid_no = bid_m.group(1) if bid_m else f"GEM_{hash(text[:50])}"
                        
                        val = parse_order_value(text)
                        sector = detect_client_sector(text)
                        
                        bids.append({
                            "id": bid_no,
                            "ministry": "Government of India / GeM Department",
                            "tender_id": bid_no,
                            "summary": text[:250],
                            "order_value_inr_cr": val,
                            "client_sector": sector,
                            "source": "GEM_GOV_IN"
                        })
                print(f"[GeM] Scraped {len(bids)} tender items.")
                break
            time.sleep(2)
        except Exception as e:
            print(f"[WARN] Error fetching GeM bids: {e}")
            time.sleep(2)
            
    return bids

def fetch_cppp_tenders():
    """Fetches Central Public Procurement Portal (CPPP) feeds."""
    headers = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"}
    feed_urls = [
        "https://news.google.com/rss/search?q=site:eprocure.gov.in+tender+awarded+crore&hl=en-IN&gl=IN&ceid=IN:en",
        "https://news.google.com/rss/search?q=site:gem.gov.in+bid+awarded&hl=en-IN&gl=IN&ceid=IN:en"
    ]
    tenders = []
    for u in feed_urls:
        try:
            r = requests.get(u, headers=headers, timeout=20)
            if r.status_code == 200:
                root = ET.fromstring(r.text)
                for item in root.findall(".//item"):
                    title = item.find("title").text if item.find("title") is not None else ""
                    link = item.find("link").text if item.find("link") is not None else ""
                    pub_date = item.find("pubDate").text if item.find("pubDate") is not None else ""
                    desc = item.find("description").text if item.find("description") is not None else ""
                    
                    full_text = f"{title} | {desc}"
                    val = parse_order_value(full_text)
                    sec = detect_client_sector(full_text)
                    
                    tenders.append({
                        "id": f"CPPP_{abs(hash(link or title))}",
                        "ministry": "Central / State Procurement Department",
                        "summary": title,
                        "order_value_inr_cr": val,
                        "client_sector": sec,
                        "announcement_time": pub_date,
                        "source_url": link,
                        "source": "CPPP_EPROCURE"
                    })
            time.sleep(1)
        except Exception as e:
            print(f"[WARN] Error fetching CPPP feed {u}: {e}")
            
    return tenders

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

    print("🚀 Scraping GeM & CPPP Government Procurement Tenders...")
    gem_items = fetch_gem_bids()
    cppp_items = fetch_cppp_tenders()
    all_gov_items = gem_items + cppp_items

    new_tenders = []
    total_val_cr = 0.0

    for item in all_gov_items:
        cid = item["id"]
        if cid in seen_ids:
            continue

        new_tenders.append(item)
        seen_ids.add(cid)
        if item.get("order_value_inr_cr"):
            total_val_cr += item["order_value_inr_cr"]

    print(f"[HARVEST] Ingesting {len(new_tenders)} NEW Government Procurement Tenders (₹{round(total_val_cr, 2)} Cr)...")

    if new_tenders:
        master_path = os.path.join(vault_dir, "contracts_master.jsonl")
        with open(master_path, "a", encoding="utf-8") as f:
            for c in new_tenders:
                f.write(json.dumps(c, ensure_ascii=False) + "\n")

        gem_dir = os.path.join(vault_dir, "data", "gem_cppp")
        os.makedirs(gem_dir, exist_ok=True)
        chunk_file = os.path.join(gem_dir, f"gov_tenders_{datetime.now().strftime('%Y-%m-%d_%H-%M-%S')}.json.gz")
        with gzip.open(chunk_file, "wt", encoding="utf-8") as gz:
            json.dump(new_tenders, gz, indent=2, ensure_ascii=False)

        ckpt["total_contracts_captured"] = ckpt.get("total_contracts_captured", 0) + len(new_tenders)
        ckpt["total_order_value_inr_cr"] = round(ckpt.get("total_order_value_inr_cr", 0.0) + total_val_cr, 2)
        ckpt["gem_cppp_last_sync"] = datetime.now(timezone.utc).isoformat()

        with open(ckpt_path, "w", encoding="utf-8") as f:
            json.dump(ckpt, f, indent=2)
        with open(seen_ids_path, "w", encoding="utf-8") as f:
            json.dump(sorted(list(seen_ids)), f)

        safe_git(["git", "add", "."], cwd=vault_dir)
        safe_git(["git", "commit", "-m", f"[GEM-CPPP-HARVEST] +{len(new_tenders)} Govt Procurement Awards (₹{round(total_val_cr, 2)} Cr) [skip ci]"], cwd=vault_dir)
        safe_git(["git", "push", "origin", "main"], cwd=vault_dir)
        print("✓ GeM/CPPP Government Tenders pushed to vault successfully!")
    else:
        print("[INFO] No new GeM/CPPP items needed ingestion.")

if __name__ == "__main__":
    main()
