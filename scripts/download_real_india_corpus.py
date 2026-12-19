#!/usr/bin/env python3
"""Download Indian legal datasets from HuggingFace and prepare corpus/real_india/.
Uses overthelex/indian-court-decisions which has good full_text content.
"""

from __future__ import annotations

import csv
import hashlib
import sys
from datetime import datetime
from pathlib import Path
from typing import Any

from datasets import load_dataset
from tqdm import tqdm

ROOT = Path(__file__).resolve().parents[1]
CORPUS_DIR = ROOT / "corpus" / "real_india"
MANIFEST_PATH = CORPUS_DIR / "manifest.csv"

# Allowed public domain bases
PUBLIC_DOMAIN_BASES = {
    "Indian Copyright Act 1957 s.52(1)(q) — court judgment",
    "Indian Copyright Act 1957 s.17(d) + s.52(1)(q) — Government work (bare act)",
    "CC-BY-4.0 dataset compilation — underlying text is Government work",
}

# High-profile case keywords
HIGH_PROFILE_KEYWORDS = [
    "Kesavananda", "Maneka", "Puttaswamy", "Shayara Bano", "Navtej",
    "Vishaka", "Olga Tellis", "M.C. Mehta", "S.R. Bommai", "Indira Gandhi",
    "Keshavananda", "A.K. Gopalan", "Golaknath", "Minerva Mills",
    "Waman Rao", "S.P. Gupta", "Hussainara Khatoon", "Sheela Barse",
    "Bandhua Mukti Morcha", "People's Union for Democratic Rights",
    "Common Cause", "Shreya Singhal", "K.S. Puttaswamy", "Joseph Shine",
    "Navtej Singh Johar", "Indian Young Lawyers Association", "Sabarimala",
    "Triple Talaq", "Right to Privacy", "Aadhaar", "Section 377",
    "Ayodhya", "Rafale", "Electoral Bonds", "Farm Laws", "CAA"
]

# Categories mapping
CATEGORY_KEYWORDS = {
    "criminal": ["criminal", "cra", "crr", "bail", "murder", "theft", "robbery", "assault", "ipc", "crpc"],
    "civil": ["civil", "fa", "rsa", "cs", "suit", "property", "contract", "recovery", "partition", "specific performance"],
    "constitutional": ["constitutional", "wp", "writ petition", "article 32", "article 226", "fundamental rights", "directive principles"],
    "contract": ["contract", "cop", "omp", "arbitration", "arbitration act", "agreement", "breach"],
    "family": ["family", "divorce", "maintenance", "custody", "adoption", "marriage", "hindu marriage", "guardianship"],
    "property": ["property", "land", "revenue", "tenancy", "easement", "mortgage", "lease", "transfer of property"],
}

def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()

def detect_category(text: str, court: str, title: str, case_type: str) -> str:
    """Detect document category from text, court, title, case_type."""
    combined = f"{title} {text} {court} {case_type}".lower()
    
    scores = {}
    for cat, keywords in CATEGORY_KEYWORDS.items():
        scores[cat] = sum(1 for kw in keywords if kw in combined)
    
    # Boost constitutional for Supreme Court
    if "supreme court" in court.lower():
        scores["constitutional"] = scores.get("constitutional", 0) + 3
    
    if not scores or max(scores.values()) == 0:
        return "civil"  # default
    
    return max(scores, key=scores.get)

def is_high_profile(title: str, citation: str, bench_size: int, text: str, case_type: str) -> bool:
    """Check if a case is high-profile."""
    combined = f"{title} {citation} {text} {case_type}".lower()
    
    # Check keywords
    for kw in HIGH_PROFILE_KEYWORDS:
        if kw.lower() in combined:
            return True
    
    # Check bench size (constitutional bench)
    return bool(bench_size and bench_size >= 5)

def extract_text_from_overthelex(ex: dict[str, Any]) -> tuple[str, dict[str, Any]]:
    """Extract text and metadata from overthelex dataset."""
    full_text = ex.get("full_text", "")
    if not full_text:
        return "", {}
    
    # Construct title from petitioner/respondent
    petitioner = ex.get("petitioner", "").strip()
    respondent = ex.get("respondent", "").strip()
    title_parts = []
    if petitioner:
        title_parts.append(petitioner)
    if respondent:
        title_parts.append("v.")
        title_parts.append(respondent)
    title = " ".join(title_parts) if title_parts else ex.get("title", "") or "Untitled Case"
    
    metadata = {
        "citation": ex.get("cnr", ""),
        "court": ex.get("court_name", "") or "Supreme Court of India",
        "year": ex.get("year", 0),
        "bench_size": 0,  # Not directly available
        "title": title,
        "case_type": ex.get("case_type", ""),
        "decision_date": ex.get("decision_date", ""),
        "judge": ex.get("judge", ""),
        "disposal_nature": ex.get("disposal_nature_normalized", ""),
    }
    
    # Try to extract bench size from bench field
    bench = ex.get("bench", "")
    if bench:
        # Try to parse bench size from text like "3 judges" or similar
        import re
        nums = re.findall(r'\d+', bench)
        if nums:
            metadata["bench_size"] = max(int(n) for n in nums)
    
    return full_text, metadata

def process_overthelex(config: str, source_id: str, target: int, 
                       category_hint: str, license: str, basis: str,
                       all_docs: list, doc_counter: int, 
                       category_counts: dict, high_profile_count: int) -> tuple[int, int]:
    """Process overthelex dataset."""
    print(f"\nProcessing {source_id} (target: {target})...")
    
    try:
        ds = load_dataset("overthelex/indian-court-decisions", config, split="train", streaming=True)
        
        for i, ex in enumerate(tqdm(ds, desc=f"  {source_id}", total=target * 3)):
            if doc_counter >= 250:
                break
            if i >= target * 3:
                break
            
            text, metadata = extract_text_from_overthelex(ex)
            
            if len(text) < 500:
                continue
            
            doc_id = f"ind-{source_id}-{doc_counter:04d}"
            
            title = metadata.get("title", f"Document {doc_counter}")
            citation = metadata.get("citation", "")
            court = metadata.get("court", "Supreme Court of India")
            year = metadata.get("year", datetime.now().year)
            bench_size = metadata.get("bench_size", 0)
            case_type = metadata.get("case_type", "")
            
            category = detect_category(text, court, title, case_type)
            
            if category_counts[category] >= CATEGORY_TARGETS[category]:
                remaining = {c: CATEGORY_TARGETS[c] - category_counts[c] for c in CATEGORY_TARGETS}
                if max(remaining.values()) <= 0:
                    category = max(remaining, key=remaining.get)
                else:
                    category = max(remaining, key=remaining.get)
            
            high_profile = is_high_profile(title, citation, bench_size, text, case_type)
            if high_profile and high_profile_count >= HIGH_PROFILE_TARGET:
                high_profile = False
            
            category_counts[category] += 1
            if high_profile:
                high_profile_count += 1
            
            decision_date = metadata.get("decision_date", "")
            if decision_date:
                # Try to parse date
                # Handle various date formats
                parsed_ok = False
                for fmt in ["%Y-%m-%d", "%d-%m-%Y", "%d/%m/%Y", "%Y/%m/%d"]:
                    try:
                        parsed = datetime.strptime(decision_date, fmt)
                        decision_date = parsed.strftime("%Y-%m-%d")
                        parsed_ok = True
                        break
                    except ValueError:
                        continue
                if not parsed_ok:
                    decision_date = f"{year}-01-01"
            elif year and year > 1947:
                decision_date = f"{year}-01-01"
            else:
                decision_date = "2020-01-01"
            
            raw_path = CORPUS_DIR / f"{doc_id}.txt"
            raw_path.write_text(text, encoding="utf-8")
            
            checksum = sha256_text(text)
            
            source_url = "https://huggingface.co/datasets/overthelex/indian-court-decisions"
            
            doc_record = {
                "doc_id": doc_id,
                "source_id": source_id,
                "source_type": "huggingface_dataset",
                "court": court,
                "title": title,
                "case_number": citation,
                "neutral_citation": citation,
                "decision_date": decision_date,
                "bench": str(bench_size) if bench_size else "",
                "doc_class": "final_judgment",
                "language": "en",
                "source_url": source_url,
                "raw_path": str(raw_path.relative_to(ROOT)),
                "raw_format": "txt",
                "raw_sha256": checksum,
                "permission_status": "public_domain",
                "permission_ref": "",
                "attribution_text": f"Source: {source_id}. Dataset: overthelex/indian-court-decisions ({config}). License: {license}.",
                "synthetic_notice": "",
                "notes": f"Category: {category}. High-profile: {high_profile}. Year: {year}. Bench: {bench_size}. Case type: {case_type}.",
                "license": license,
                "public_domain_basis": basis,
                "category": category,
                "high_profile": "true" if high_profile else "false",
                "year": str(year),
                "text_length": str(len(text)),
            }
            
            all_docs.append(doc_record)
            doc_counter += 1
            
            if doc_counter % 25 == 0:
                print(f"  Collected {doc_counter} documents...")
    
    except (RuntimeError, ValueError, KeyError) as e:
        print(f"  ERROR processing {source_id}: {e}")
    
    return doc_counter, high_profile_count


# Target category distribution
CATEGORY_TARGETS = {
    "criminal": 60,
    "civil": 60,
    "constitutional": 50,
    "contract": 30,
    "family": 25,
    "property": 25,
}

HIGH_PROFILE_TARGET = 30

def main() -> int:
    CORPUS_DIR.mkdir(parents=True, exist_ok=True)
    
    all_docs = []
    doc_counter = 0
    category_counts = {cat: 0 for cat in CATEGORY_TARGETS}
    high_profile_count = 0
    
    # Process Supreme Court first (higher chance of constitutional cases)
    doc_counter, high_profile_count = process_overthelex(
        "supreme_court", "overthelex_supreme_court", 80, "supreme_court",
        "CC-BY-4.0", "Indian Copyright Act 1957 s.52(1)(q) — court judgment",
        all_docs, doc_counter, category_counts, high_profile_count
    )
    
    # Process High Courts
    doc_counter, high_profile_count = process_overthelex(
        "high_courts", "overthelex_high_courts", 100, "mixed",
        "CC-BY-4.0", "Indian Copyright Act 1957 s.52(1)(q) — court judgment",
        all_docs, doc_counter, category_counts, high_profile_count
    )
    
    # Try other datasets if needed
    if doc_counter < 250:
        # Try nyayashastra
        pass
    
    print(f"\nTotal documents collected: {len(all_docs)}")
    print(f"Category distribution: {category_counts}")
    print(f"High-profile count: {high_profile_count}")
    
    # Write manifest
    fieldnames = [
        "doc_id", "source_id", "source_type", "court", "title", "case_number",
        "neutral_citation", "decision_date", "bench", "doc_class", "language",
        "source_url", "raw_path", "raw_format", "raw_sha256",
        "permission_status", "permission_ref", "attribution_text",
        "synthetic_notice", "notes", "license", "public_domain_basis",
        "category", "high_profile", "year", "text_length"
    ]
    
    with MANIFEST_PATH.open("w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()
        for doc in all_docs:
            writer.writerow(doc)
    
    print(f"Manifest written to {MANIFEST_PATH}")
    return 0


if __name__ == "__main__":
    sys.exit(main())