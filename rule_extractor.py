
import re
import json
import logging
from pathlib import Path
from typing import Optional

import pymupdf


# --------------------------------------------------
# CONFIGURATION
# --------------------------------------------------

BASE_DIR = Path(__file__).resolve().parent.parent

PDF_DIR = BASE_DIR / "data" / "sample input pdfs"

OUTPUT_DIR = BASE_DIR / "rule_extracted_data"
OUTPUT_DIR.mkdir(exist_ok=True)

logging.basicConfig(
    level=logging.INFO,
    format="%(levelname)s: %(message)s"
)


# --------------------------------------------------
# HELPER FUNCTIONS
# --------------------------------------------------

def extract_pdf_text(pdf_path: Path) -> str:
    """Extract selectable text from a PDF."""

    with pymupdf.open(pdf_path) as document:
        return "\n".join(
            page.get_text("text") for page in document
        )


def clean_lines(text: str) -> list:
    """Remove empty lines and normalize whitespace."""

    return [
        line.strip()
        for line in text.splitlines()
        if line.strip()
    ]


def parse_money(value: str) -> Optional[float]:
    """Convert a monetary string into a numeric value."""

    if not value:
        return None

    value = value.strip().replace(",", "").replace("$", "")

    negative = value.startswith(("-", "−"))

    value = value.lstrip("-−").strip()

    try:
        amount = float(value)
        return amount
    except ValueError:
        return None


def find_next_value(lines: list, label: str) -> Optional[str]:
    """Find the value appearing immediately after a label."""

    for index, line in enumerate(lines):

        if line.lower() == label.lower():

            if index + 1 < len(lines):
                return lines[index + 1]

    return None


def find_money_in_line(line: str) -> Optional[float]:
    """Find a monetary amount in a line."""

    match = re.search(
        r"[−-]?\$?\s*\d[\d,]*\.\d{2}",
        line
    )

    if match:
        return parse_money(match.group())

    return None


# --------------------------------------------------
# POLICY INFORMATION
# --------------------------------------------------

def extract_policy_information(lines: list) -> dict:

    insurer_name = lines[0] if lines else None

    policy_number = find_next_value(
        lines, "Policy number"
    )

    named_insured = find_next_value(
        lines, "Named insured"
    )

    policy_term = find_next_value(
        lines, "Policy term"
    )

    state = find_next_value(
        lines, "State / jurisdiction"
    )

    term_length = find_next_value(
        lines, "Term length"
    )

    vehicle_text = find_next_value(
        lines, "Vehicle"
    )

    vehicle = {
        "year": None,
        "make": None,
        "model": None
    }

    if vehicle_text:

        match = re.match(
            r"(\d{4})\s+(\S+)\s+(.+)",
            vehicle_text
        )

        if match:
            vehicle = {
                "year": int(match.group(1)),
                "make": match.group(2),
                "model": match.group(3)
            }

    return {
        "insurer_name": insurer_name,
        "policy_number": policy_number,
        "named_insured": named_insured,
        "policy_term": policy_term,
        "term_length": term_length,
        "state": state,
        "vehicle": vehicle
    }


# --------------------------------------------------
# COVERAGE EXTRACTION
# --------------------------------------------------

def _section_bounds(lines: list, start_patterns: tuple[str, ...], end_patterns: tuple[str, ...]):
    start = next((i for i, line in enumerate(lines)
                  if any(re.fullmatch(pattern, line.strip(), re.I) for pattern in start_patterns)), None)
    if start is None:
        return None, None
    end = next((i for i in range(start + 1, len(lines))
                if any(re.fullmatch(pattern, lines[i].strip(), re.I) for pattern in end_patterns)), len(lines))
    return start + 1, end


def _money_values(text: str) -> list[float]:
    values = []
    for match in re.finditer(r"(?<![A-Za-z0-9])[−-]?\s*\$?\s*\d[\d,]*(?:\.\d{1,2})?(?!\d)", text or ""):
        value = parse_money(match.group())
        if value is not None:
            values.append(value)
    return values


def extract_coverages(lines: list) -> list:
    """Extract coverage rows from common declaration table layouts.

    PyMuPDF may return table cells as separate text lines. This parser therefore
    recognizes flexible section labels and consumes the four cell values per row.
    """
    start, end = _section_bounds(
        lines,
        (r"COVERAGE\s+DETAILS", r"COVERAGES"),
        (r"PREMIUM\s+SUMMARY", r"PREMIUM\s+ADJUSTMENTS", r"POLICY\s+PREMIUM\s+SUMMARY"),
    )
    if start is None:
        logging.warning("Coverage section not found.")
        return []

    headers = {
        "coverage", "limit", "deductible", "premium",
        "6-month base premium", "six-month base premium",
        "base premium", "coverage premium",
    }
    section = [line.strip() for line in lines[start:end]
               if line.strip() and line.strip().lower() not in headers]

    coverages = []
    # Common text extraction order: coverage name, limit, deductible, premium.
    i = 0
    while i + 3 < len(section):
        name, limit, deductible, premium_text = section[i:i + 4]
        premium_values = _money_values(premium_text)
        if premium_values and not re.search(r"^(?:N/?A|none|not applicable)$", premium_text, re.I):
            coverages.append({
                "coverage_name": name,
                "limit": limit,
                "deductible": deductible,
                "base_premium": premium_values[-1],
                "source_page": 1,
            })
            i += 4
        else:
            # Try to recover if the PDF engine combined adjacent cells into a line.
            row_text = " ".join(section[i:min(i + 8, len(section))])
            values = _money_values(row_text)
            if values:
                logging.warning("Could not confidently map coverage row near: %s", name)
            i += 1

    return coverages


# --------------------------------------------------
# PREMIUM ADJUSTMENT EXTRACTION
# --------------------------------------------------

def classify_adjustment(name: str) -> str:
    name_lower = name.lower()
    if "discount" in name_lower:
        return "discount"
    if "surcharge" in name_lower:
        return "surcharge"
    if "endorsement" in name_lower or "roadside assistance" in name_lower or "rental reimbursement" in name_lower:
        return "endorsement"
    if "fee" in name_lower:
        return "fee"
    return "unknown"


def extract_premium_adjustments(lines: list, coverages: Optional[list] = None) -> tuple:
    """Extract adjustment rows from either two-column or three-column PDF tables."""
    adjustments = []
    declared_total = None
    base_premium = None
    start, _ = _section_bounds(
        lines,
        (r"PREMIUM\s+SUMMARY", r"PREMIUM\s+ADJUSTMENTS", r"POLICY\s+PREMIUM\s+SUMMARY"),
        (),
    )
    if start is None:
        logging.warning("Premium summary/adjustments section not found.")
        return None, adjustments, None

    i = start
    while i < len(lines):
        line = lines[i].strip()
        low = line.casefold()

        if low in {"premium component", "adjustment", "type", "amount"}:
            i += 1
            continue

        # Accept both "Displayed total" and "Declared total premium".
        if re.fullmatch(r"(?:displayed|declared|policy|total)(?:\s+\w+){0,3}\s+total(?:\s+premium)?|declared\s+total\s+premium|policy\s+term\s+premium", line, re.I):
            vals = _money_values(" ".join(lines[i + 1:i + 3]))
            if vals:
                declared_total = vals[0]
            i += 1
            continue
        if low in {"displayed total", "declared total premium", "policy term premium", "total premium"}:
            vals = _money_values(" ".join(lines[i + 1:i + 3]))
            if vals:
                declared_total = vals[0]
            i += 1
            continue

        if low == "base coverage premium":
            vals = _money_values(" ".join(lines[i + 1:i + 3]))
            if vals:
                base_premium = vals[0]
            i += 1
            continue

        # Three-column table: name, type, amount.
        if i + 2 < len(lines):
            kind_text = lines[i + 1].strip().casefold()
            amount_values = _money_values(lines[i + 2])
            if kind_text in {"discount", "surcharge", "endorsement", "fee"} and amount_values:
                adjustments.append({
                    "adjustment_name": line,
                    "amount": abs(amount_values[0]),
                    "adjustment_type": kind_text,
                    "source_page": 1,
                })
                i += 3
                continue

        # Two-column table: adjustment name followed by amount.
        if i + 1 < len(lines):
            amount_values = _money_values(lines[i + 1])
            kind = classify_adjustment(line)
            if amount_values and kind != "unknown":
                adjustments.append({
                    "adjustment_name": line,
                    "amount": abs(amount_values[0]),
                    "adjustment_type": kind,
                    "source_page": 1,
                })
                i += 2
                continue

        i += 1

    if base_premium is None and coverages:
        premiums = [c.get("base_premium") for c in coverages]
        if premiums and all(isinstance(v, (int, float)) for v in premiums):
            base_premium = round(sum(premiums), 2)

    return base_premium, adjustments, declared_total


# --------------------------------------------------
# VALIDATION
# --------------------------------------------------

def validate_policy(policy: dict) -> list:

    issues = []

    if not policy["insurer_name"]:
        issues.append("Insurer name missing.")

    if not policy["policy_number"]:
        issues.append("Policy number missing.")

    if not policy["policy_term"]:
        issues.append("Policy term missing.")

    if len(policy["coverages"]) != 6:
        issues.append(
            f"Expected 6 coverages, found {len(policy['coverages'])}."
        )

    for coverage in policy["coverages"]:

        if coverage["base_premium"] is None:
            issues.append(
                f"Missing premium for {coverage['coverage_name']}."
            )

    for adjustment in policy["premium_adjustments"]:

        if adjustment["adjustment_type"] == "unknown":
            issues.append(
                "Unknown adjustment type: "
                + adjustment["adjustment_name"]
            )

    if policy["declared_total"] is None:
        issues.append("Declared total missing.")

    # Check premium arithmetic.
    if (
        policy["base_premium"] is not None
        and policy["declared_total"] is not None
    ):

        calculated_total = policy["base_premium"]

        for adjustment in policy["premium_adjustments"]:

            amount = adjustment["amount"]
            adjustment_type = adjustment["adjustment_type"]

            if adjustment_type == "discount":
                calculated_total -= amount

            else:
                calculated_total += amount

        policy["calculated_total"] = round(
            calculated_total, 2
        )

        if abs(
            calculated_total - policy["declared_total"]
        ) > 0.01:

            issues.append(
                f"Premium mismatch: calculated "
                f"{calculated_total:.2f}, declared "
                f"{policy['declared_total']:.2f}."
            )

    return issues


# --------------------------------------------------
# MAIN EXTRACTION FUNCTION
# --------------------------------------------------

def extract_policy(pdf_path: Path) -> dict:

    logging.info(f"Processing: {pdf_path.name}")

    text = extract_pdf_text(pdf_path)
    lines = clean_lines(text)

    policy = extract_policy_information(lines)

    policy["coverages"] = extract_coverages(lines)

    policy["base_premium"], policy["premium_adjustments"], policy["declared_total"] = (
        extract_premium_adjustments(lines, policy["coverages"])
    )

    policy["source_document"] = pdf_path.name

    issues = validate_policy(policy)

    policy["review_required"] = bool(issues)
    policy["review_reasons"] = issues

    policy["extraction_status"] = (
        "completed_with_review"
        if issues
        else "completed"
    )

    return policy


# --------------------------------------------------
# PROCESS ALL PDF DOCUMENTS
# --------------------------------------------------

def main():

    pdf_files = list(PDF_DIR.glob("*.pdf"))

    if not pdf_files:
        logging.error(f"No PDFs found in {PDF_DIR}")
        return

    logging.info(f"Found {len(pdf_files)} PDF documents.")

    for pdf_path in pdf_files:

        try:

            policy = extract_policy(pdf_path)

            output_file = (
                OUTPUT_DIR /
                f"{pdf_path.stem}.json"
            )

            with open(
                output_file,
                "w",
                encoding="utf-8"
            ) as file:

                json.dump(
                    policy,
                    file,
                    indent=4,
                    ensure_ascii=False
                )

            print("\n" + "=" * 50)
            print(f"Document: {pdf_path.name}")
            print(f"Insurer: {policy['insurer_name']}")
            print(f"Coverages: {len(policy['coverages'])}")
            print(
                f"Adjustments: {len(policy['premium_adjustments'])}"
            )
            print(
                f"Declared total: {policy['declared_total']}"
            )
            print(
                f"Review required: {policy['review_required']}"
            )

            if policy["review_reasons"]:
                print("Review reasons:")
                for issue in policy["review_reasons"]:
                    print("-", issue)

            print(f"Saved: {output_file}")

        except Exception as error:

            logging.exception(
                f"Failed to process {pdf_path.name}: {error}"
            )


if __name__ == "__main__":
    main()
