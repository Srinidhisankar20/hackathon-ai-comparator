from __future__ import annotations

import io
import os
import hashlib
import sys
import uuid
import tempfile
from pathlib import Path
from typing import Any

from fastapi import FastAPI, File, HTTPException, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from dotenv import load_dotenv
from pydantic import BaseModel, Field
from fastapi import Body
from datetime import datetime

ROOT = Path(__file__).resolve().parent
load_dotenv(ROOT / ".env")
sys.path.insert(0, str(ROOT / "src"))

from rule_extractor import extract_policy  # noqa: E402
from normalizer import normalize_policy, normalize_coverage_name  # noqa: E402
from chat_assistant import (  # noqa: E402
    GROQ_MODEL,
    ask_hosted_model,
    build_comparison_context,
    is_hosted_model_configured,
)

app = FastAPI(title="PolicyCompare AI API", version="1.0.0")
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)
# Demo-friendly in-memory document store. Uploaded PDFs are not written to disk.
DOCUMENTS: dict[str, dict[str, Any]] = {}
DOCUMENT_HASHES: dict[str, str] = {}


class CompareRequest(BaseModel):
    document_ids: list[str] = Field(min_length=2)


class ChatRequest(BaseModel):
    document_ids: list[str] = Field(min_length=1)
    question: str = Field(min_length=1, max_length=4000)
    history: list[dict[str, str]] = Field(default_factory=list)


def _get_documents(ids: list[str]) -> list[dict[str, Any]]:
    missing = [item for item in ids if item not in DOCUMENTS]
    if missing:
        raise HTTPException(404, "One or more uploaded documents are no longer available. Please upload them again.")
    return [DOCUMENTS[item]["policy"] for item in ids]


def _json_safe_policy(policy: dict[str, Any]) -> dict[str, Any]:
    return {k: v for k, v in policy.items() if k != "pdf_bytes"}


@app.get("/api/health")
def health():
    return {"status": "ok", "model": GROQ_MODEL, "ai_configured": is_hosted_model_configured()}


@app.post("/api/upload")
async def upload_pdfs(files: list[UploadFile] = File(...)):
    results = []
    for uploaded in files:
        if not uploaded.filename or not uploaded.filename.lower().endswith(".pdf"):
            results.append({"filename": uploaded.filename or "unknown", "error": "Only PDF files are supported."})
            continue
        content_type = (uploaded.content_type or "").lower()
        if content_type not in {"application/pdf", "application/octet-stream"}:
            results.append({"filename": uploaded.filename, "error": "Only PDF files are supported."})
            continue
        raw = await uploaded.read()
        if not raw:
            results.append({"filename": uploaded.filename, "error": "The file is empty."})
            continue
        if not raw.startswith(b"%PDF-"):
            results.append({"filename": uploaded.filename, "error": "The selected file is not a valid PDF document."})
            continue

        # Prevent identical PDFs from appearing multiple times in the workspace.
        digest = hashlib.sha256(raw).hexdigest()
        existing_id = DOCUMENT_HASHES.get(digest)
        if existing_id and existing_id in DOCUMENTS:
            existing = DOCUMENTS[existing_id]
            results.append({
                "id": existing_id,
                "filename": existing["policy"].get("source_document", uploaded.filename),
                "policy": _json_safe_policy(existing["policy"]),
                "original_policy": _json_safe_policy(existing.get("original_policy", existing["policy"])),
                "has_manual_corrections": bool(existing.get("has_manual_corrections")),
                "has_pdf": True,
                "duplicate": True,
                "message": "This exact PDF is already uploaded; the existing document was reused."
            })
            continue

        temp_path = None
        try:
            with tempfile.NamedTemporaryFile(suffix=".pdf", delete=False) as temp:
                temp.write(raw)
                temp_path = Path(temp.name)
            policy = extract_policy(temp_path)
            policy["source_document"] = uploaded.filename
            policy = normalize_policy(policy)
            policy = _recalculate_policy(policy)
            doc_id = str(uuid.uuid4())
            DOCUMENTS[doc_id] = {"policy": policy, "original_policy": dict(policy), "pdf": raw, "sha256": digest}
            DOCUMENT_HASHES[digest] = doc_id
            results.append({"id": doc_id, "filename": uploaded.filename, "policy": _json_safe_policy(policy), "original_policy": _json_safe_policy(policy), "has_manual_corrections": False, "has_pdf": True, "duplicate": False})
        except Exception as exc:
            results.append({"filename": uploaded.filename, "error": str(exc)})
        finally:
            if temp_path and temp_path.exists():
                temp_path.unlink()
    return {"documents": results}


@app.get("/api/documents")
def list_documents():
    return {
        "documents": [
            {
                "id": doc_id,
                "filename": item["policy"].get("source_document", "policy.pdf"),
                "policy": _json_safe_policy(item["policy"]),
                "original_policy": _json_safe_policy(item.get("original_policy", item["policy"])),
                "has_manual_corrections": bool(item.get("has_manual_corrections")),
                "has_pdf": bool(item.get("pdf")),
            }
            for doc_id, item in DOCUMENTS.items()
        ]
    }


@app.get("/api/documents/{document_id}/file")
def document_file(document_id: str):
    item = DOCUMENTS.get(document_id)
    if not item:
        raise HTTPException(404, "Document not found")
    if not item.get("pdf"):
        raise HTTPException(404, "This is a manually entered policy and has no source PDF.")
    filename = item["policy"].get("source_document", "policy.pdf")
    return StreamingResponse(io.BytesIO(item["pdf"]), media_type="application/pdf", headers={"Content-Disposition": f'inline; filename="{filename}"'})


@app.delete("/api/documents/{document_id}")
def delete_document(document_id: str):
    """Delete a document from the active workspace and release its duplicate-upload hash."""
    item = DOCUMENTS.pop(document_id, None)
    if item is None:
        raise HTTPException(404, "Document not found")
    digest = item.get("sha256")
    if digest and DOCUMENT_HASHES.get(digest) == document_id:
        DOCUMENT_HASHES.pop(digest, None)
    return {"deleted": True, "id": document_id}


@app.post("/api/compare")
def compare(request: CompareRequest):
    policies = _get_documents(request.document_ids)
    premium_rows = []
    for policy in policies:
        premium_rows.append({
            "insurer_name": policy.get("insurer_name") or "Unknown insurer",
            "base_premium": policy.get("base_premium"),
            "declared_total": policy.get("declared_total"),
            "calculated_total": policy.get("calculated_total"),
            "premium_variance": policy.get("premium_variance"),
            "unreconciled_amount": policy.get("unreconciled_amount"),
            "premium_reconciled": policy.get("premium_reconciled"),
            "review_required": policy.get("review_required", True),
            "review_reasons": policy.get("review_reasons", []),
            "source_document": policy.get("source_document"),
        })
    valid = [r for r in premium_rows if isinstance(r["declared_total"], (int, float)) and not r["review_required"]]
    lowest = min(valid, key=lambda x: x["declared_total"]) if valid else None
    for row in premium_rows:
        if lowest and isinstance(row["declared_total"], (int, float)):
            row["difference_from_lowest"] = round(row["declared_total"] - lowest["declared_total"], 2)
            row["percentage_above_lowest"] = round(row["difference_from_lowest"] / lowest["declared_total"] * 100, 2) if lowest["declared_total"] else None
        else:
            row["difference_from_lowest"] = None
            row["percentage_above_lowest"] = None

    coverage_names = []
    for p in policies:
        for c in p.get("coverages", []):
            name = c.get("normalized_name") or c.get("coverage_name") or "Unmapped coverage"
            if name not in coverage_names:
                coverage_names.append(name)
    coverage_rows = []
    for name in coverage_names:
        cells = []
        for p in policies:
            found = next((c for c in p.get("coverages", []) if (c.get("normalized_name") or c.get("coverage_name")) == name), None)
            cells.append({"insurer": p.get("insurer_name") or "Unknown insurer", "limit": found.get("limit") if found else None, "deductible": found.get("deductible") if found else None, "premium": found.get("base_premium") if found else None, "source_document": p.get("source_document"), "source_page": found.get("source_page") if found else None})
        coverage_rows.append({"coverage": name, "cells": cells})

    adjustments = []
    for p in policies:
        totals = {"discount": 0.0, "surcharge": 0.0, "endorsement": 0.0, "fee": 0.0}
        details = []
        for a in p.get("premium_adjustments", []):
            kind, amount = a.get("adjustment_type", "unknown"), a.get("amount")
            duplicate = bool(a.get("is_duplicate"))
            include_duplicate = bool(a.get("include_in_calculation")) if duplicate else True
            if kind in totals and isinstance(amount, (int, float)) and (not duplicate or include_duplicate):
                totals[kind] += amount
            details.append({"name": a.get("adjustment_name"), "type": kind, "amount": amount, "source_page": a.get("source_page"), "is_duplicate": duplicate, "included_in_calculation": (not duplicate or include_duplicate)})
        net = -totals["discount"] + totals["surcharge"] + totals["endorsement"] + totals["fee"]
        adjustments.append({"insurer": p.get("insurer_name") or "Unknown insurer", **totals, "net_adjustment": round(net, 2), "details": details})

    return {
        "policy_count": len(policies),
        "insurers": [p.get("insurer_name") or "Unknown insurer" for p in policies],
        "premium_comparison": premium_rows,
        "lowest_premium_insurer": lowest["insurer_name"] if lowest else None,
        "lowest_premium": lowest["declared_total"] if lowest else None,
        "coverage_rows": coverage_rows,
        "adjustments": adjustments,
        "validated_count": len(valid),
        "review_count": sum(bool(p.get("review_required")) for p in policies),
        "disclaimer": "Comparison is based on extracted declaration information. It does not establish identical underwriting assumptions, policy exclusions, or overall insurance suitability."
    }



@app.post("/api/documents/manual")
def create_manual_policy():
    policy = {
        "source_document": "Manually entered policy", "insurer_name": "", "policy_number": "",
        "named_insured": "", "policy_term": "", "term_length": "", "state": "",
        "vehicle": {"year": None, "make": "", "model": ""},
        "base_premium": None, "declared_total": None, "calculated_total": None,
        "coverages": [], "premium_adjustments": [], "review_required": True,
        "review_reasons": ["Policy values have not been entered."], "extraction_status": "manual_entry",
    }
    doc_id = str(uuid.uuid4())
    DOCUMENTS[doc_id] = {"policy": policy, "original_policy": dict(policy), "pdf": None, "sha256": None, "has_manual_corrections": True}
    return {"id": doc_id, "filename": "Manually entered policy", "policy": _json_safe_policy(policy), "original_policy": _json_safe_policy(policy), "has_manual_corrections": True, "has_pdf": False, "duplicate": False}

@app.get("/api/documents/{document_id}/correction")
def get_document_for_correction(document_id: str):
    item = DOCUMENTS.get(document_id)
    if not item:
        raise HTTPException(404, "Document not found")
    return {
        "id": document_id,
        "policy": _json_safe_policy(item["policy"]),
        "original_policy": _json_safe_policy(item.get("original_policy", item["policy"])),
        "has_manual_corrections": bool(item.get("has_manual_corrections")),
    }


REQUIRED_COVERAGES = [
    "Bodily Injury Liability",
    "Property Damage Liability",
    "Personal Injury Protection (PIP)",
    "Uninsured/Underinsured Motorist BI",
    "Comprehensive",
    "Collision",
]


def _has_value(value: Any) -> bool:
    return value is not None and str(value).strip() not in {"", "Not identified", "Unknown", "—"}


def _recalculate_policy(policy: dict[str, Any]) -> dict[str, Any]:
    """Recompute coverage completeness, duplicate endorsement handling and premium reconciliation."""
    policy = dict(policy)
    policy["coverages"] = [dict(c) for c in (policy.get("coverages") or [])]
    policy["premium_adjustments"] = [dict(a) for a in (policy.get("premium_adjustments") or [])]

    for coverage in policy["coverages"]:
        label = coverage.get("coverage_name") or coverage.get("normalized_name") or ""
        coverage["coverage_name"] = str(label).strip()
        coverage["normalized_name"] = normalize_coverage_name(coverage["coverage_name"])

    reasons = []
    if not _has_value(policy.get("insurer_name")): reasons.append("Insurer name is missing.")
    if not _has_value(policy.get("policy_number")): reasons.append("Policy number is missing.")
    if not _has_value(policy.get("policy_term")): reasons.append("Policy term is missing.")
    if not isinstance(policy.get("declared_total"), (int, float)): reasons.append("Declared total is missing or invalid.")

    by_name = {}
    for c in policy["coverages"]:
        if c.get("normalized_name"):
            by_name.setdefault(c["normalized_name"], []).append(c)
        if not c.get("coverage_name"):
            reasons.append("A coverage row has no coverage name.")
        if not c.get("normalized_name"):
            reasons.append(f"Unrecognized coverage name: {c.get('coverage_name') or 'blank'}.")
        for field, label in (("limit", "limit"), ("deductible", "deductible"), ("base_premium", "coverage premium")):
            value = c.get(field)
            if not _has_value(value):
                reasons.append(f"{c.get('coverage_name') or 'Coverage'}: {label} is missing. Add the value in Manual correction.")
            if field == "base_premium" and _has_value(value) and not isinstance(value, (int, float)):
                try:
                    c[field] = float(str(value).replace("$", "").replace(",", "").strip())
                except ValueError:
                    reasons.append(f"{c.get('coverage_name')}: coverage premium is invalid.")
    for required in REQUIRED_COVERAGES:
        if required not in by_name:
            reasons.append(f"Required coverage is missing: {required}. Add it in Manual correction.")
    for name, rows in by_name.items():
        if len(rows) > 1: reasons.append(f"Duplicate coverage rows detected: {name}.")

    # Rebuild the policy base premium from the coverage-level premiums after manual corrections.
    # Do not use a partial sum: every expected coverage must have a numeric premium.
    coverage_by_name = {name: rows[0] for name, rows in by_name.items() if rows}
    expected_coverage_rows = [coverage_by_name.get(name) for name in REQUIRED_COVERAGES]
    all_coverage_premiums_present = (
        all(row is not None for row in expected_coverage_rows)
        and all(isinstance(row.get("base_premium"), (int, float)) for row in expected_coverage_rows)
    )
    if all_coverage_premiums_present:
        policy["base_premium"] = round(sum(float(row["base_premium"]) for row in expected_coverage_rows), 2)
    else:
        reasons.append("Base premium was not recalculated because one or more required coverage premiums are missing.")

    # Flag duplicate endorsement descriptions. Duplicates are excluded from the total by default.
    seen_endorsements = {}
    for idx, a in enumerate(policy["premium_adjustments"]):
        kind = a.get("adjustment_type")
        name = " ".join(str(a.get("adjustment_name") or "").casefold().split())
        a["is_duplicate"] = False
        a["duplicate_of"] = None
        if kind not in {"discount", "surcharge", "endorsement", "fee"}:
            reasons.append(f"Adjustment type needs review: {a.get('adjustment_name') or 'unnamed adjustment'}.")
        if not isinstance(a.get("amount"), (int, float)):
            reasons.append(f"Adjustment amount is missing or invalid: {a.get('adjustment_name') or 'unnamed adjustment'}.")
        if kind == "endorsement" and name:
            if name in seen_endorsements:
                a["is_duplicate"] = True
                a["duplicate_of"] = seen_endorsements[name]
                # Duplicate endorsement is always excluded from the payable premium.
                a["include_in_calculation"] = False
                reasons.append(f"Duplicate endorsement flagged: {a.get('adjustment_name')}. Amount deducted from premium.")
            else:
                seen_endorsements[name] = idx
                a["include_in_calculation"] = True
        else:
            a["include_in_calculation"] = True

    base = policy.get("base_premium")
    duplicate_deduction = 0.0
    duplicate_rows = []
    if isinstance(base, (int, float)):
        calculated = float(base)
        for a in policy["premium_adjustments"]:
            amount = a.get("amount")
            if not isinstance(amount, (int, float)): continue
            kind = a.get("adjustment_type")
            if a.get("is_duplicate"):
                duplicate_deduction += float(amount)
                duplicate_rows.append({"name": a.get("adjustment_name"), "amount": float(amount)})
                continue
            if kind == "discount": calculated -= float(amount)
            elif kind in {"surcharge", "endorsement", "fee"}: calculated += float(amount)
        # Duplicate rows were skipped above, so do not subtract their amount again.
        policy["duplicate_endorsement_deduction"] = round(duplicate_deduction, 2)
        policy["duplicate_endorsements"] = duplicate_rows
        policy["calculated_total"] = round(calculated, 2)
        declared = policy.get("declared_total")
        if isinstance(declared, (int, float)):
            variance = round(float(declared) - calculated, 2)
            policy["premium_variance"] = variance
            policy["unreconciled_amount"] = abs(variance)
            policy["premium_reconciled"] = abs(variance) <= 0.01
            if not policy["premium_reconciled"]:
                reasons.append(f"Premium mismatch: calculated {calculated:.2f}, declared {float(declared):.2f}; unreconciled amount {abs(variance):.2f}.")
        else:
            policy["premium_variance"] = None
            policy["unreconciled_amount"] = None
            policy["premium_reconciled"] = False
    else:
        policy["duplicate_endorsement_deduction"] = round(duplicate_deduction, 2)
        policy["duplicate_endorsements"] = duplicate_rows
        policy["calculated_total"] = None
        policy["premium_variance"] = None
        policy["unreconciled_amount"] = None
        policy["premium_reconciled"] = False

    policy["review_reasons"] = list(dict.fromkeys(reasons))
    policy["review_required"] = bool(reasons)
    policy["extraction_status"] = "completed_with_review" if reasons else "completed"
    return policy


@app.put("/api/documents/{document_id}/correction")
def save_document_correction(document_id: str, payload: dict[str, Any] = Body(...)):
    item = DOCUMENTS.get(document_id)
    if not item:
        raise HTTPException(404, "Document not found")
    edited = payload.get("policy")
    if not isinstance(edited, dict):
        raise HTTPException(422, "A corrected policy object is required.")
    # Only editable declaration fields are accepted. Source metadata and PDF bytes remain server-owned.
    allowed = {"insurer_name", "policy_number", "named_insured", "policy_term", "term_length", "state", "vehicle", "base_premium", "declared_total", "coverages", "premium_adjustments"}
    current = dict(item["policy"])
    for key in allowed:
        if key in edited:
            current[key] = edited[key]
    try:
        current = _recalculate_policy(current)
    except (TypeError, ValueError) as exc:
        raise HTTPException(422, f"Corrected values are invalid: {exc}") from exc
    current["manual_corrections_applied"] = True
    item["policy"] = current
    item["has_manual_corrections"] = True
    return {"id": document_id, "policy": _json_safe_policy(current), "has_manual_corrections": True}

@app.post("/api/documents/{document_id}/correction/reset")
def reset_document_correction(document_id: str):
    item = DOCUMENTS.get(document_id)
    if not item:
        raise HTTPException(404, "Document not found")
    item["policy"] = dict(item.get("original_policy", item["policy"]))
    item["has_manual_corrections"] = False
    return {"id": document_id, "policy": _json_safe_policy(item["policy"]), "has_manual_corrections": False}

@app.post("/api/chat")
def chat(request: ChatRequest):
    if not is_hosted_model_configured():
        raise HTTPException(503, "Groq is not configured. Add GROQ_API_KEY to your backend .env file and restart the server.")
    policies = _get_documents(request.document_ids)
    context = build_comparison_context(policies)
    try:
        answer = ask_hosted_model(request.question, context, history=request.history)
    except Exception as exc:
        raise HTTPException(502, str(exc)) from exc
    return {"answer": answer, "model": GROQ_MODEL}




@app.post("/api/export/pdf")
def export_pdf(report: dict[str, Any] = Body(...)):
    """Build an executive PDF report from the current comparison payload."""
    try:
        from reportlab.lib import colors
        from reportlab.lib.enums import TA_LEFT
        from reportlab.lib.pagesizes import A4, landscape
        from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
        from reportlab.lib.units import mm
        from reportlab.platypus import SimpleDocTemplate, Paragraph, Spacer, Table, TableStyle, PageBreak, KeepTogether
        from reportlab.graphics.shapes import Drawing, String
        from reportlab.graphics.charts.barcharts import VerticalBarChart

        output = io.BytesIO()
        doc = SimpleDocTemplate(output, pagesize=landscape(A4), rightMargin=14*mm, leftMargin=14*mm, topMargin=14*mm, bottomMargin=14*mm)
        styles = getSampleStyleSheet()
        styles.add(ParagraphStyle(name="BrandTitle", parent=styles["Title"], textColor=colors.HexColor("#153944"), fontSize=23, leading=27, alignment=TA_LEFT, spaceAfter=5))
        styles.add(ParagraphStyle(name="Section", parent=styles["Heading2"], textColor=colors.HexColor("#087f89"), fontSize=13, leading=16, spaceBefore=12, spaceAfter=7))
        styles.add(ParagraphStyle(name="Subtle", parent=styles["Normal"], textColor=colors.HexColor("#687e86"), fontSize=8.5, leading=12))
        styles.add(ParagraphStyle(name="Cell", parent=styles["Normal"], fontSize=7.5, leading=9))
        story=[]
        insurers=report.get("insurers",[])
        premiums=report.get("premium_comparison",[])
        valid=[r for r in premiums if isinstance(r.get("declared_total"),(int,float))]
        low=min(valid,key=lambda r:r["declared_total"]) if valid else None
        high=max(valid,key=lambda r:r["declared_total"]) if valid else None
        spread=(high["declared_total"]-low["declared_total"]) if low and high else None
        coverage=report.get("coverage_rows",[])
        aligned=sum(1 for row in coverage if row.get("cells") and len(row["cells"])>1 and all(c.get("limit")==row["cells"][0].get("limit") and c.get("deductible")==row["cells"][0].get("deductible") for c in row["cells"]))
        pct=round(aligned/len(coverage)*100) if coverage else 0
        story += [Paragraph("PolicyCompare AI",styles["BrandTitle"]),Paragraph("Executive insurance policy comparison report",styles["Heading2"]),Paragraph(f"Generated {datetime.now().strftime('%d %b %Y, %H:%M')} · {len(insurers)} policies compared",styles["Subtle"]),Spacer(1,10)]
        kpi_data=[["LOWEST DECLARED PREMIUM","HIGHEST DECLARED PREMIUM","PREMIUM SPREAD","COVERAGE TERM ALIGNMENT"],[f'${low["declared_total"]:,.2f}' if low else "Not available",f'${high["declared_total"]:,.2f}' if high else "Not available",f'${spread:,.2f}' if spread is not None else "Not available",f"{aligned}/{len(coverage)} ({pct}%)"]]
        kt=Table(kpi_data,colWidths=[60*mm]*4)
        kt.setStyle(TableStyle([("BACKGROUND",(0,0),(-1,0),colors.HexColor("#153944")),("TEXTCOLOR",(0,0),(-1,0),colors.white),("TEXTCOLOR",(0,1),(-1,1),colors.HexColor("#153944")),("FONTNAME",(0,0),(-1,0),"Helvetica-Bold"),("FONTNAME",(0,1),(-1,1),"Helvetica-Bold"),("FONTSIZE",(0,0),(-1,-1),9),("FONTSIZE",(0,1),(-1,1),16),("BOX",(0,0),(-1,-1),.5,colors.HexColor("#dce7e9")),("INNERGRID",(0,0),(-1,-1),.5,colors.HexColor("#dce7e9")),("TOPPADDING",(0,0),(-1,-1),10),("BOTTOMPADDING",(0,0),(-1,-1),10)]))
        story += [kt,Paragraph("Executive insights",styles["Section"])]
        if low and high:
            story.append(Paragraph(f"<b>{low['insurer_name']}</b> has the lowest declared total at ${low['declared_total']:,.2f}, which is ${spread:,.2f} below the highest declared total from {high['insurer_name']}. {aligned} of {len(coverage)} mapped coverage types ({pct}%) have matching extracted limits and deductibles across the compared policies.",styles["Normal"]))
        else: story.append(Paragraph("One or more declared totals are unavailable. Review extracted values before drawing a premium conclusion.",styles["Normal"]))
        story.append(Paragraph("Declared premium by insurer",styles["Section"]))
        if valid:
            drawing=Drawing(245*mm,65*mm)
            chart=VerticalBarChart();chart.x=15;chart.y=8;chart.height=48*mm;chart.width=220*mm
            chart.data=[[r["declared_total"] for r in valid]]
            chart.categoryAxis.categoryNames=[r["insurer_name"] for r in valid]
            chart.valueAxis.valueMin=0;chart.valueAxis.labels.fontSize=7;chart.categoryAxis.labels.fontSize=7
            chart.bars[0].fillColor=colors.HexColor("#1597a5");chart.barWidth=22
            drawing.add(chart);story.append(drawing)
        story.append(Paragraph("Premium comparison",styles["Section"]))
        data=[["Insurer","Base premium","Declared total","Calculated total","Variance","Unreconciled","Difference from lowest","Status"]]
        for r in premiums:
            data.append([r.get("insurer_name","—"),_fmt_money(r.get("base_premium")),_fmt_money(r.get("declared_total")),_fmt_money(r.get("calculated_total")),_fmt_money(r.get("premium_variance")),_fmt_money(r.get("unreconciled_amount")),_fmt_money(r.get("difference_from_lowest")), "Review" if r.get("review_required") else "Validated"])
        t=Table(data,repeatRows=1,colWidths=[42*mm,25*mm,25*mm,25*mm,22*mm,24*mm,29*mm,20*mm])
        t.setStyle(_report_table_style())
        story.append(t)
        story.append(Paragraph("Coverage comparison matrix",styles["Section"]))
        cov_data=[["Coverage"]+[i for i in insurers]]
        for row in coverage:
            cells=[Paragraph(f"<b>Limit:</b> {c.get('limit') or 'Not identified'}<br/><b>Deductible:</b> {c.get('deductible') or 'Not identified'}",styles["Cell"]) for c in row.get("cells",[])]
            cov_data.append([Paragraph(str(row.get("coverage","—")),styles["Cell"])]+cells)
        ct=Table(cov_data,repeatRows=1,colWidths=[48*mm]+[62*mm]*max(1,len(insurers)))
        ct.setStyle(_report_table_style())
        story.append(ct)
        story.append(Paragraph("Premium adjustment breakdown",styles["Section"]))
        adata=[["Insurer","Discounts","Surcharges","Endorsements","Fees","Net adjustment"]]
        for a in report.get("adjustments",[]):
            adata.append([a.get("insurer","—"),_fmt_money(a.get("discount")),_fmt_money(a.get("surcharge")),_fmt_money(a.get("endorsement")),_fmt_money(a.get("fee")),_fmt_money(a.get("net_adjustment"))])
        at=Table(adata,repeatRows=1,colWidths=[54*mm,31*mm,31*mm,35*mm,25*mm,35*mm]);at.setStyle(_report_table_style());story.append(at)
        story += [Spacer(1,10),Paragraph(report.get("disclaimer") or "Comparison is based on extracted declaration information and should be reviewed against full policy wording.",styles["Subtle"])]
        doc.build(story)
        output.seek(0)
        return StreamingResponse(output,media_type="application/pdf",headers={"Content-Disposition":'attachment; filename="policycompare-executive-report.pdf"'})
    except Exception as exc:
        raise HTTPException(500,f"Could not generate PDF report: {exc}") from exc


def _fmt_money(value):
    return f"${value:,.2f}" if isinstance(value,(int,float)) else "—"


def _report_table_style():
    from reportlab.lib import colors
    from reportlab.platypus import TableStyle
    return TableStyle([("BACKGROUND",(0,0),(-1,0),colors.HexColor("#153944")),("TEXTCOLOR",(0,0),(-1,0),colors.white),("FONTNAME",(0,0),(-1,0),"Helvetica-Bold"),("FONTSIZE",(0,0),(-1,-1),7.5),("GRID",(0,0),(-1,-1),.35,colors.HexColor("#dce6e9")),("ROWBACKGROUNDS",(0,1),(-1,-1),[colors.white,colors.HexColor("#f3f8f8")]),("VALIGN",(0,0),(-1,-1),"TOP"),("LEFTPADDING",(0,0),(-1,-1),6),("RIGHTPADDING",(0,0),(-1,-1),6),("TOPPADDING",(0,0),(-1,-1),6),("BOTTOMPADDING",(0,0),(-1,-1),6)])


@app.post("/api/export/excel")
def export_excel(report: dict[str, Any] = Body(...)):
    """Build an Excel workbook with executive KPIs, coverage and adjustment data."""
    try:
        from openpyxl import Workbook
        from openpyxl.styles import Font, PatternFill, Border, Side, Alignment
        from openpyxl.chart import BarChart, Reference
        from openpyxl.utils import get_column_letter
        from openpyxl.formatting.rule import ColorScaleRule
        wb=Workbook(); ws=wb.active; ws.title="Executive Summary"
        navy="153944"; teal="087F89"; pale="EAF4F4"; white="FFFFFF"
        ws["A1"]="POLICYCOMPARE AI";ws["A1"].font=Font(size=20,bold=True,color=white);ws["A1"].fill=PatternFill("solid",fgColor=navy)
        ws.merge_cells("A1:D1");ws["A2"]="Executive insurance policy comparison";ws["A2"].font=Font(size=12,italic=True,color="607780")
        insurers=report.get("insurers",[]); premiums=report.get("premium_comparison",[]); valid=[r for r in premiums if isinstance(r.get("declared_total"),(int,float))]
        low=min(valid,key=lambda r:r["declared_total"]) if valid else None;high=max(valid,key=lambda r:r["declared_total"]) if valid else None
        cov=report.get("coverage_rows",[]);aligned=sum(1 for row in cov if row.get("cells") and len(row["cells"])>1 and all(c.get("limit")==row["cells"][0].get("limit") and c.get("deductible")==row["cells"][0].get("deductible") for c in row["cells"]))
        kpis=[("Metric","Value"),("Policies compared",len(insurers)),("Lowest declared premium",low["declared_total"] if low else None),("Lowest premium insurer",low["insurer_name"] if low else "Not available"),("Highest declared premium",high["declared_total"] if high else None),("Premium spread",high["declared_total"]-low["declared_total"] if low and high else None),("Coverage terms aligned",f"{aligned} / {len(cov)}"),("Coverage alignment %",aligned/len(cov) if cov else 0)]
        for row in kpis:ws.append(row)
        _style_sheet(ws,navy,teal)
        ws["B5"].number_format=ws["B7"].number_format=ws["B8"].number_format='"$"#,##0.00'
        ws["B10"].number_format="0%"
        pws=wb.create_sheet("Premium Analysis")
        pws.append(["Insurer","Base Premium","Declared Total","Calculated Total","Variance (Declared - Calculated)","Unreconciled Amount","Difference From Lowest","% Above Lowest","Status"])
        for r in premiums:pws.append([r.get("insurer_name"),r.get("base_premium"),r.get("declared_total"),r.get("calculated_total"),r.get("premium_variance"),r.get("unreconciled_amount"),r.get("difference_from_lowest"),(r.get("percentage_above_lowest")/100 if isinstance(r.get("percentage_above_lowest"),(int,float)) else None),"Review required" if r.get("review_required") else "Validated"])
        _style_sheet(pws,navy,teal)
        for row in pws.iter_rows(min_row=2,min_col=2,max_col=7):
            for cell in row:cell.number_format='"$"#,##0.00'
        pws["H1"]="% Above Lowest"
        for cell in pws["H"][1:]:cell.number_format="0.0%"
        if len(premiums)>0:
            chart=BarChart();chart.type="col";chart.style=10;chart.title="Declared premium by insurer";chart.y_axis.title="USD";chart.x_axis.title="Insurer"
            chart.add_data(Reference(pws,min_col=3,min_row=1,max_row=len(premiums)+1),titles_from_data=True);chart.set_categories(Reference(pws,min_col=1,min_row=2,max_row=len(premiums)+1));chart.height=8;chart.width=15;pws.add_chart(chart,"I2")
        cws=wb.create_sheet("Coverage Matrix")
        cws.append(["Coverage"]+[f"{i} - Limit" for i in insurers]+[f"{i} - Deductible" for i in insurers]+[f"{i} - Base Premium" for i in insurers])
        for row in cov:
            cells=row.get("cells",[])
            cws.append([row.get("coverage")]+[x.get("limit") for x in cells]+[x.get("deductible") for x in cells]+[x.get("premium") for x in cells])
        _style_sheet(cws,navy,teal)
        aws=wb.create_sheet("Adjustments")
        aws.append(["Insurer","Discounts","Surcharges","Endorsements","Fees","Net Adjustment","Duplicate Endorsements"])
        for a in report.get("adjustments",[]):
            dup=[d for d in a.get("details",[]) if d.get("is_duplicate")]
            aws.append([a.get("insurer"),a.get("discount"),a.get("surcharge"),a.get("endorsement"),a.get("fee"),a.get("net_adjustment"),"; ".join(f"{d.get('name')} ({'included' if d.get('included_in_calculation') else 'excluded'})" for d in dup) or "None"])
        _style_sheet(aws,navy,teal)
        for row in aws.iter_rows(min_row=2,min_col=2,max_col=6):
            for cell in row:cell.number_format='"$"#,##0.00'
        for sheet in wb.worksheets:
            sheet.freeze_panes="A3" if sheet==ws else "A2"
            sheet.sheet_view.showGridLines=False
            for col in sheet.columns:
                letter=get_column_letter(col[0].column)
                width=min(max(max(len(str(c.value or "")) for c in col)+2,14),42)
                sheet.column_dimensions[letter].width=width
        out=io.BytesIO();wb.save(out);out.seek(0)
        return StreamingResponse(out,media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",headers={"Content-Disposition":'attachment; filename="policycompare-executive-report.xlsx"'})
    except Exception as exc:
        raise HTTPException(500,f"Could not generate Excel report: {exc}") from exc


def _style_sheet(ws, navy, teal):
    from openpyxl.styles import Font, PatternFill, Border, Side, Alignment
    for cell in ws[1]:
        cell.fill=PatternFill("solid",fgColor=navy);cell.font=Font(bold=True,color="FFFFFF");cell.alignment=Alignment(vertical="center")
    ws.row_dimensions[1].height=24
    for row in ws.iter_rows(min_row=2):
        for cell in row:
            cell.border=Border(bottom=Side(style="hair",color="DCE6E9"))
            if cell.row%2==0:cell.fill=PatternFill("solid",fgColor="F3F8F8")
            cell.alignment=Alignment(vertical="top",wrap_text=True)


# Mount static frontend only after all API routes are registered.
app.mount("/", StaticFiles(directory=ROOT / "frontend", html=True), name="frontend")
