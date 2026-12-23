from html import escape
import re

import pandas as pd
import plotly.express as px
import plotly.graph_objects as go
import pymupdf
import streamlit as st

from comparison import (
    calculate_adjustment_summary,
    compare_total_premiums
)
from normalizer import normalize_coverage_name


def _compact_text(value):
    return re.sub(r"[^a-z0-9]", "", str(value).casefold())


def _value_candidates(value):

    if value is None:
        return []

    if isinstance(value, (int, float)):
        return [
            f"${value:,.2f}",
            f"{value:,.2f}",
            f"${value:,.0f}",
            str(value)
        ]

    return [str(value)]


def _source_page(page_texts, values):

    candidates = [
        [
            _compact_text(candidate)
            for candidate in _value_candidates(value)
            if len(_compact_text(candidate)) >= 3
        ]
        for value in values
        if value not in (None, "")
    ]

    best_page = None
    best_match_count = 0

    for page_number, text in enumerate(page_texts, start=1):
        compact_page = _compact_text(text)
        match_count = sum(
            1
            for value_candidates in candidates
            if any(
                candidate in compact_page
                for candidate in value_candidates
            )
        )

        if match_count > best_match_count:
            best_page = page_number
            best_match_count = match_count

    return best_page


def _page_texts(pdf_bytes):

    if not pdf_bytes:
        return []

    with pymupdf.open(
        stream=pdf_bytes,
        filetype="pdf"
    ) as document:
        return [
            page.get_text("text")
            for page in document
        ]


def _source_reference(document, page_number):

    source_document = document.get(
        "source_document",
        "Source document"
    )

    if page_number is None:
        return f"{source_document} (page not located)"

    return f"{source_document}, p. {page_number}"


def _prepare_policies(documents):

    prepared = []
    page_texts = []
    name_counts = {}

    for document in documents:

        policy = dict(document)
        policy["insurer_name"] = (
            policy.get("insurer_name")
            or policy.get("source_document")
            or "Unknown insurer"
        )
        name = policy["insurer_name"]
        name_counts[name] = name_counts.get(name, 0) + 1
        if name_counts[name] > 1:
            policy["insurer_name"] = f"{name} ({name_counts[name]})"
        policy["review_required"] = bool(
            policy.get("review_required", False)
        )
        policy.setdefault("base_premium", None)
        policy.setdefault("declared_total", None)
        policy["coverages"] = []

        for coverage in document.get("coverages", []):
            item = dict(coverage)
            name = item.get("coverage_name")
            item["normalized_name"] = (
                normalize_coverage_name(name)
                if name
                else None
            )
            item.setdefault("limit", None)
            item.setdefault("deductible", None)
            policy["coverages"].append(item)

        policy["premium_adjustments"] = []

        for adjustment in document.get(
            "premium_adjustments",
            []
        ):
            item = dict(adjustment)
            item.setdefault("adjustment_type", "unknown")
            item.setdefault("amount", None)
            policy["premium_adjustments"].append(item)

        prepared.append(policy)
        page_texts.append(_page_texts(policy.get("pdf_bytes")))

    return prepared, page_texts


def _coverage_key(coverage):

    name = coverage.get("normalized_name")

    if not name:
        raw_name = coverage.get("coverage_name")
        name = normalize_coverage_name(raw_name) if raw_name else None

    return name or coverage.get("coverage_name") or "Unmapped coverage"


def _coverage_comparison(policies, page_texts):

    names = sorted({
        _coverage_key(coverage)
        for policy in policies
        for coverage in policy.get("coverages", [])
    })
    rows = []
    status_by_name = {}

    for name in names:

        matches_by_policy = [
            [
                coverage
                for coverage in policy.get("coverages", [])
                if _coverage_key(coverage) == name
            ]
            for policy in policies
        ]

        terms = [
            (
                matches[0].get("limit"),
                matches[0].get("deductible")
            )
            for matches in matches_by_policy
            if len(matches) == 1
        ]
        incomplete = (
            any(len(matches) != 1 for matches in matches_by_policy)
            or len(terms) != len(policies)
            or any(
                value in (None, "", "Not identified")
                for term in terms
                for value in term
            )
        )

        if incomplete:
            terms_status = "Incomplete"
        elif len(set(terms)) == 1:
            terms_status = "Match"
        else:
            terms_status = "Different"

        status_by_name[name] = terms_status

        for policy_index, (policy, matches) in enumerate(
            zip(policies, matches_by_policy)
        ):
            if not matches:
                rows.append({
                    "Coverage": name,
                    "Insurer": policy["insurer_name"],
                    "Limit": "Not identified",
                    "Deductible": "Not identified",
                    "Coverage Premium": None,
                    "Terms Across Policies": terms_status,
                    "Source": _source_reference(
                        policy,
                        None
                    )
                })
                continue

            for coverage in matches:
                values = [
                    coverage.get("coverage_name"),
                    coverage.get("limit"),
                    coverage.get("deductible"),
                    coverage.get("base_premium")
                ]
                page_number = _source_page(
                    page_texts[policy_index],
                    values
                )

                rows.append({
                    "Coverage": name,
                    "Insurer": policy["insurer_name"],
                    "Limit": (
                        coverage.get("limit")
                        or "Not identified"
                    ),
                    "Deductible": (
                        coverage.get("deductible")
                        or "Not identified"
                    ),
                    "Coverage Premium": coverage.get(
                        "base_premium"
                    ),
                    "Terms Across Policies": terms_status,
                    "Source": _source_reference(
                        policy,
                        page_number
                    )
                })

    return rows, status_by_name


def _dashboard_data(documents):

    policies, page_texts = _prepare_policies(documents)
    premiums = compare_total_premiums(policies)
    adjustment_summaries = calculate_adjustment_summary(policies)
    premium_rows = []
    adjustment_rows = []

    policies_by_insurer = {
        policy["insurer_name"]: (index, policy)
        for index, policy in enumerate(policies)
    }

    for premium in premiums:

        policy_index, policy = policies_by_insurer[
            premium["insurer_name"]
        ]
        page_number = _source_page(
            page_texts[policy_index],
            [
                policy.get("base_premium"),
                policy.get("declared_total")
            ]
        )

        premium_rows.append({
            "Insurer": premium["insurer_name"],
            "Base Premium": premium["base_premium"],
            "Declared Total": premium["declared_total"],
            "Calculated Total": premium.get("calculated_total"),
            "Status": (
                "Review required"
                if premium["review_required"]
                else "Validated"
            ),
            "Source": _source_reference(policy, page_number)
        })

    for policy_index, policy in enumerate(policies):

        summary = adjustment_summaries.get(
            policy["insurer_name"],
            {}
        )
        adjustment_page = _source_page(
            page_texts[policy_index],
            [
                item.get("adjustment_name")
                for item in policy["premium_adjustments"]
            ] + [
                item.get("amount")
                for item in policy["premium_adjustments"]
            ]
        )

        adjustment_rows.append({
            "Insurer": policy["insurer_name"],
            "Discounts": summary.get("discounts", 0.0),
            "Surcharges": summary.get("surcharges", 0.0),
            "Endorsements": summary.get("endorsements", 0.0),
            "Fees": summary.get("fees", 0.0),
            "Net Adjustment": summary.get("net_adjustment", 0.0),
            "Source": _source_reference(policy, adjustment_page)
        })

    coverage_rows, coverage_status = _coverage_comparison(
        policies,
        page_texts
    )

    return {
        "policies": policies,
        "page_texts": page_texts,
        "premium_rows": premium_rows,
        "adjustment_rows": adjustment_rows,
        "coverage_rows": coverage_rows,
        "coverage_status": coverage_status
    }


def _vehicle_text(policy):

    vehicle = policy.get("vehicle") or {}
    parts = (
        vehicle.get("year"),
        vehicle.get("make"),
        vehicle.get("model")
    )
    return " ".join(str(part) for part in parts if part)


def _evidence_insights(data):

    policies = data["policies"]
    pages = data["page_texts"]
    premium_rows = data["premium_rows"]
    coverage_rows = data["coverage_rows"]
    adjustment_rows = data["adjustment_rows"]
    insights = []

    reviewed = [
        policy
        for policy in policies
        if policy.get("review_required")
    ]
    if reviewed:
        details = "; ".join(
            f"{policy['insurer_name']}: "
            f"{', '.join(policy.get('review_reasons', [])) or 'review flagged'}"
            for policy in reviewed
        )
        insights.append({
            "title": "Human review required",
            "text": details,
            "sources": "; ".join(
                _source_reference(policy, None)
                for policy in reviewed
            )
        })

    valid_premiums = [
        row
        for row in premium_rows
        if row["Status"] == "Validated"
        and isinstance(row["Declared Total"], (int, float))
    ]

    if len(valid_premiums) >= 2:
        lowest = min(
            valid_premiums,
            key=lambda row: row["Declared Total"]
        )
        highest = max(
            valid_premiums,
            key=lambda row: row["Declared Total"]
        )
        spread = highest["Declared Total"] - lowest["Declared Total"]
        percentage = (
            spread / lowest["Declared Total"] * 100
            if lowest["Declared Total"]
            else None
        )
        percent_text = (
            f" ({percentage:.1f}% above the lowest)"
            if percentage is not None
            else ""
        )
        insights.append({
            "title": "Six-month premium spread",
            "text": (
                f"{lowest['Insurer']} has the lowest validated listed "
                f"total at ${lowest['Declared Total']:,.2f}; "
                f"{highest['Insurer']} is highest at "
                f"${highest['Declared Total']:,.2f}, a difference of "
                f"${spread:,.2f}{percent_text}."
            ),
            "sources": f"{lowest['Source']}; {highest['Source']}"
        })

    statuses = data["coverage_status"]
    if statuses:
        matching = sum(
            status == "Match"
            for status in statuses.values()
        )
        insights.append({
            "title": "Coverage terms",
            "text": (
                f"{matching} of {len(statuses)} mapped coverage types "
                "have matching extracted limits and deductibles across "
                "the uploaded declarations. This does not compare policy "
                "exclusions or all contract terms."
            ),
            "sources": "; ".join(
                dict.fromkeys(row["Source"] for row in coverage_rows)
            )
        })

    profiles = [
        (
            policy.get("state"),
            _vehicle_text(policy),
            policy.get("policy_term")
        )
        for policy in policies
    ]
    if profiles and all(all(value for value in profile) for profile in profiles):
        if len(set(profiles)) == 1:
            state, vehicle, term = profiles[0]
            profile_text = (
                f"All declarations show {state}, {vehicle}, and "
                f"{term}. This aligns those extracted attributes, but "
                "does not establish matching driver history or other "
                "underwriting factors."
            )
        else:
            profile_text = (
                "The extracted state, vehicle, or policy term differs "
                "between declarations; review these differences before "
                "treating the premiums as like-for-like."
            )
        profile_sources = []
        for policy_index, policy in enumerate(policies):
            page_number = _source_page(
                pages[policy_index],
                [
                    policy.get("state"),
                    policy.get("policy_term"),
                    _vehicle_text(policy)
                ]
            )
            profile_sources.append(
                _source_reference(policy, page_number)
            )
        insights.append({
            "title": "Risk-profile alignment",
            "text": profile_text,
            "sources": "; ".join(profile_sources)
        })

    premiums_by_coverage = {}
    for row in coverage_rows:
        amount = row["Coverage Premium"]
        if isinstance(amount, (int, float)):
            premiums_by_coverage.setdefault(
                row["Coverage"],
                []
            ).append(row)

    coverage_spreads = []
    for coverage_name, rows in premiums_by_coverage.items():
        by_insurer = {}
        for row in rows:
            by_insurer.setdefault(row["Insurer"], row)
        comparable_rows = list(by_insurer.values())
        if len(comparable_rows) >= 2:
            low = min(comparable_rows, key=lambda row: row["Coverage Premium"])
            high = max(comparable_rows, key=lambda row: row["Coverage Premium"])
            coverage_spreads.append((
                high["Coverage Premium"] - low["Coverage Premium"],
                coverage_name,
                low,
                high
            ))

    if coverage_spreads:
        spread, coverage_name, low, high = max(
            coverage_spreads,
            key=lambda result: result[0]
        )
        insights.append({
            "title": "Largest coverage-level premium difference",
            "text": (
                f"{coverage_name} has the largest observed base-premium "
                f"spread: ${spread:,.2f} between {low['Insurer']} "
                f"(${low['Coverage Premium']:,.2f}) and {high['Insurer']} "
                f"(${high['Coverage Premium']:,.2f}). This is a price "
                "difference, not an explanation of its cause."
            ),
            "sources": f"{low['Source']}; {high['Source']}"
        })

    valid_adjustments = [
        row
        for row in adjustment_rows
        if any(
            premium["Insurer"] == row["Insurer"]
            for premium in valid_premiums
        )
    ]
    if len(valid_adjustments) >= 2:
        low_adjustment = min(
            valid_adjustments,
            key=lambda row: row["Net Adjustment"]
        )
        high_adjustment = max(
            valid_adjustments,
            key=lambda row: row["Net Adjustment"]
        )
        insights.append({
            "title": "Net premium adjustments",
            "text": (
                "Net adjustments, calculated as discounts subtracted "
                "and surcharges, endorsements, and fees added, range "
                f"from ${low_adjustment['Net Adjustment']:,.2f} "
                f"({low_adjustment['Insurer']}) to "
                f"${high_adjustment['Net Adjustment']:,.2f} "
                f"({high_adjustment['Insurer']}). This is arithmetic "
                "from the declarations, not a causal rating explanation."
            ),
            "sources": (
                f"{low_adjustment['Source']}; "
                f"{high_adjustment['Source']}"
            )
        })

    return insights[:5]


def _style_figure(figure, height=350):

    figure.update_layout(
        template="plotly_white",
        height=height,
        margin={"l": 12, "r": 12, "t": 48, "b": 12},
        paper_bgcolor="#FFFFFF",
        plot_bgcolor="#FFFFFF",
        font={"color": "#243447"},
        legend_title_text=""
    )
    figure.update_xaxes(
        showgrid=False,
        linecolor="#D8E3EC"
    )
    figure.update_yaxes(
        gridcolor="#E2E8F0",
        zerolinecolor="#CBD5E1"
    )

    return figure


def _render_kpis(data):

    policies = data["policies"]
    valid_totals = [
        row
        for row in data["premium_rows"]
        if row["Status"] == "Validated"
        and isinstance(row["Declared Total"], (int, float))
    ]
    reconciled = sum(
        policy.get("review_required") is False
        and isinstance(policy.get("declared_total"), (int, float))
        and isinstance(policy.get("calculated_total"), (int, float))
        and abs(
            policy["declared_total"] - policy["calculated_total"]
        ) <= 0.01
        for policy in policies
    )
    equivalent = sum(
        status == "Match"
        for status in data["coverage_status"].values()
    )

    if valid_totals:
        lowest = min(valid_totals, key=lambda row: row["Declared Total"])
        lowest_value = f"${lowest['Declared Total']:,.2f}"
    else:
        lowest_value = "Unavailable"

    if len(valid_totals) >= 2:
        totals = [
            row["Declared Total"]
            for row in valid_totals
        ]
        spread_value = f"${max(totals) - min(totals):,.2f}"
    else:
        spread_value = "—"

    metrics = [
        ("Declarations", str(len(policies))),
        ("Lowest validated total", lowest_value),
        ("Premium spread", spread_value),
        (
            "Matching coverage terms",
            f"{equivalent}/{len(data['coverage_status'])}"
            if data["coverage_status"]
            else "—"
        ),
        (
            "Totals reconciled",
            f"{reconciled}/{len(policies)}"
        )
    ]

    for metric_group in (metrics[:3], metrics[3:]):
        columns = st.columns(3)
        for column, (label, value) in zip(columns, metric_group):
            with column:
                st.metric(label, value)


def _show_chart(title, figure, height=320):

    st.markdown(f"#### {title}")
    st.plotly_chart(
        _style_figure(figure, height=height),
        use_container_width=True
    )


def _render_extra_charts(data):

    totals = [
        row for row in data["premium_rows"]
        if isinstance(row["Declared Total"], (int, float))
    ]

    if len(totals) >= 2:
        average = sum(row["Declared Total"] for row in totals) / len(totals)
        gaps = [row["Declared Total"] - average for row in totals]
        figure = go.Figure(go.Bar(
            x=[row["Insurer"] for row in totals],
            y=gaps,
            text=[f"{'+' if g >= 0 else '-'}${abs(g):,.2f}" for g in gaps],
            marker_color=["#D97706" if g > 0 else "#0F766E" for g in gaps],
            hovertemplate="%{x}: %{text}<extra></extra>"
        ))
        figure.update_yaxes(tickprefix="$")
        _show_chart(f"Difference from average premium (${average:,.2f})", figure)

    if data["adjustment_rows"]:
        insurers = [row["Insurer"] for row in data["adjustment_rows"]]
        figure = go.Figure()
        for kind, sign, color in (
            ("Discounts", -1, "#0F766E"),
            ("Surcharges", 1, "#D97706"),
            ("Endorsements", 1, "#8E77B5"),
            ("Fees", 1, "#94A3B8")
        ):
            figure.add_bar(
                name=kind,
                x=insurers,
                y=[sign * abs(row[kind]) for row in data["adjustment_rows"]],
                marker_color=color,
                hovertemplate="%{x}<br>" + kind + ": $%{y:,.2f}<extra></extra>"
            )
        figure.update_layout(barmode="relative")
        figure.update_yaxes(tickprefix="$")
        _show_chart("What moves each premium", figure, height=350)

    checked = [
        row for row in totals
        if isinstance(row["Calculated Total"], (int, float))
    ]

    if checked:
        figure = go.Figure()
        for column, color in (
            ("Declared Total", "#4C78A8"),
            ("Calculated Total", "#0F766E")
        ):
            figure.add_bar(
                name=column,
                x=[row["Insurer"] for row in checked],
                y=[row[column] for row in checked],
                marker_color=color,
                hovertemplate="%{x}: $%{y:,.2f}<extra></extra>"
            )
        figure.update_layout(barmode="group")
        figure.update_yaxes(tickprefix="$")
        _show_chart("Declared vs calculated total", figure)

    premiums = pd.DataFrame(data["coverage_rows"])

    if not premiums.empty:
        premiums = premiums.dropna(subset=["Coverage Premium"])

    if not premiums.empty:
        grid = premiums.pivot_table(
            index="Coverage",
            columns="Insurer",
            values="Coverage Premium",
            aggfunc="sum"
        )
        figure = px.imshow(
            grid,
            text_auto=",.0f",
            aspect="auto",
            color_continuous_scale="Teal"
        )
        figure.update_traces(
            hovertemplate="%{y}<br>%{x}: $%{z:,.2f}<extra></extra>"
        )
        figure.update_layout(coloraxis_showscale=False)
        figure.update_xaxes(title_text="")
        figure.update_yaxes(title_text="", automargin=True)
        _show_chart("Premium by coverage ($)", figure, height=360)


def render_comparison_workspace(documents):

    if not documents:
        st.info(
            "Upload and extract declaration pages to compare premiums "
            "and coverage details."
        )
        return

    data = _dashboard_data(documents)
    premium_rows = data["premium_rows"]

    st.subheader("Premium Comparison", anchor="premium-comparison")

    premium_chart_rows = []
    for row in premium_rows:
        for premium_type, amount in (
            ("Base Premium", row["Base Premium"]),
            ("Declared Total", row["Declared Total"])
        ):
            if isinstance(amount, (int, float)):
                premium_chart_rows.append({
                    "Insurer": row["Insurer"],
                    "Premium Type": premium_type,
                    "Amount": amount,
                    "Status": row["Status"],
                    "Source": row["Source"]
                })

    if premium_chart_rows:
        figure = px.bar(
            pd.DataFrame(premium_chart_rows),
            x="Amount",
            y="Insurer",
            color="Premium Type",
            barmode="group",
            orientation="h",
            custom_data=["Status", "Source"],
            color_discrete_sequence=["#4C78A8", "#0F766E"]
        )
        figure.update_traces(
            hovertemplate=(
                "%{y}<br>%{fullData.name}: $%{x:,.2f}"
                "<br>Status: %{customdata[0]}"
                "<br>Source: %{customdata[1]}<extra></extra>"
            )
        )
        figure = _style_figure(figure, height=320)
        figure.update_layout(
            margin={"l": 150, "r": 12, "t": 48, "b": 12}
        )
        figure.update_xaxes(
            title_text="Six-month premium",
            tickprefix="$",
            separatethousands=True,
            showgrid=True,
            gridcolor="#E2E8F0"
        )
        st.plotly_chart(figure, use_container_width=True)
    else:
        st.info("No premium values are available to chart.")

    _render_extra_charts(data)

    st.subheader("Coverage Details", anchor="coverage-details")
    render_coverage_details(documents)


def render_competitive_dashboard(documents):

    if len(documents) < 3:
        st.info(
            "Upload at least three declaration pages to build "
            "the hackathon comparison dashboard."
        )
        return

    data = _dashboard_data(documents)
    policies = data["policies"]
    premium_rows = data["premium_rows"]
    adjustment_rows = data["adjustment_rows"]
    coverage_rows = data["coverage_rows"]

    st.subheader("Premium Comparison", anchor="premium-comparison")

    premium_chart_rows = []
    for row in premium_rows:
        for premium_type, amount in (
            ("Base Premium", row["Base Premium"]),
            ("Declared Total", row["Declared Total"])
        ):
            if isinstance(amount, (int, float)):
                premium_chart_rows.append({
                    "Insurer": row["Insurer"],
                    "Premium Type": premium_type,
                    "Amount": amount,
                    "Status": row["Status"],
                    "Source": row["Source"]
                })

    st.markdown("#### Base and total premium")
    if premium_chart_rows:
        figure = px.bar(
            pd.DataFrame(premium_chart_rows),
            x="Amount",
            y="Insurer",
            color="Premium Type",
            barmode="group",
            orientation="h",
            custom_data=["Status", "Source"],
            color_discrete_sequence=["#4C78A8", "#0F766E"]
        )
        figure.update_traces(
            hovertemplate=(
                "%{y}<br>%{fullData.name}: $%{x:,.2f}"
                "<br>Status: %{customdata[0]}"
                "<br>Source: %{customdata[1]}<extra></extra>"
            )
        )
        figure = _style_figure(figure, height=320)
        figure.update_layout(
            margin={"l": 190, "r": 12, "t": 48, "b": 12}
        )
        figure.update_xaxes(
            title_text="Six-month premium",
            tickprefix="$",
            separatethousands=True,
            showgrid=True,
            gridcolor="#E2E8F0"
        )
        st.plotly_chart(
            figure,
            use_container_width=True
        )

    else:
        st.info("No premium values are available to chart.")

    st.markdown("#### Premium adjustment amounts")
    adjustment_frame = pd.DataFrame(adjustment_rows)
    adjustment_long = adjustment_frame.melt(
        id_vars=["Insurer", "Source"],
        value_vars=[
            "Discounts",
            "Surcharges",
            "Endorsements",
            "Fees"
        ],
        var_name="Adjustment Type",
        value_name="Amount"
    )
    figure = px.bar(
        adjustment_long,
        x="Amount",
        y="Insurer",
        color="Adjustment Type",
        barmode="group",
        orientation="h",
        custom_data=["Source"],
        color_discrete_sequence=[
            "#4C78A8",
            "#E07A5F",
            "#8E77B5",
            "#D4A72C"
        ]
    )
    figure.update_traces(
        hovertemplate=(
            "%{y}<br>%{fullData.name}: $%{x:,.2f}"
            "<br>Source: %{customdata[0]}<extra></extra>"
        )
    )
    figure = _style_figure(figure, height=350)
    figure.update_layout(
        margin={"l": 190, "r": 12, "t": 48, "b": 12}
    )
    figure.update_xaxes(
        title_text="Adjustment amount (discounts shown as positive)",
        tickprefix="$",
        separatethousands=True,
        showgrid=True,
        gridcolor="#E2E8F0"
    )
    st.plotly_chart(
        figure,
        use_container_width=True
    )

    st.markdown("#### Premium reconciliation")
    eligible = [
        policy
        for policy in policies
        if isinstance(policy.get("base_premium"), (int, float))
    ]
    if eligible:
        selected_insurer = st.selectbox(
            "Select a declaration",
            options=[
                policy["insurer_name"]
                for policy in eligible
            ],
            key="dashboard_waterfall_insurer"
        )
        selected_policy = next(
            policy
            for policy in eligible
            if policy["insurer_name"] == selected_insurer
        )
        adjustment = next(
            row
            for row in adjustment_rows
            if row["Insurer"] == selected_insurer
        )
        waterfall = go.Figure(go.Waterfall(
            measure=[
                "absolute",
                "relative",
                "relative",
                "relative",
                "relative",
                "total"
            ],
            x=[
                "Base premium",
                "Discounts",
                "Surcharges",
                "Endorsements",
                "Fees",
                "Calculated total"
            ],
            y=[
                selected_policy["base_premium"],
                -adjustment["Discounts"],
                adjustment["Surcharges"],
                adjustment["Endorsements"],
                adjustment["Fees"],
                0
            ],
            connector={"line": {"color": "#94A3B8"}},
            increasing={"marker": {"color": "#0F766E"}},
            decreasing={"marker": {"color": "#D97706"}},
            totals={"marker": {"color": "#4C78A8"}}
        ))
        waterfall.update_traces(
            hovertemplate="%{x}: $%{y:,.2f}<extra></extra>"
        )
        waterfall.update_yaxes(
            title_text="Six-month premium",
            tickprefix="$",
            separatethousands=True
        )
        st.plotly_chart(
            _style_figure(waterfall, height=320),
            use_container_width=True
        )
    else:
        st.info("Base premium values are missing; reconciliation is unavailable.")

    st.subheader("Coverage Analysis", anchor="coverage-analysis")
    coverage_frame = pd.DataFrame(
        coverage_rows,
        columns=[
            "Coverage",
            "Insurer",
            "Limit",
            "Deductible",
            "Coverage Premium",
            "Terms Across Policies",
            "Source"
        ]
    )
    coverage_chart_frame = coverage_frame.dropna(
        subset=["Coverage Premium"]
    )

    if not coverage_chart_frame.empty:
        figure = px.bar(
            coverage_chart_frame,
            x="Coverage Premium",
            y="Coverage",
            color="Insurer",
            barmode="group",
            orientation="h",
            custom_data=[
                "Limit",
                "Deductible",
                "Terms Across Policies",
                "Source"
            ],
            color_discrete_sequence=[
                "#0F766E",
                "#4C78A8",
                "#D97706",
                "#8E77B5"
            ]
        )
        figure.update_traces(
            hovertemplate=(
                "%{y}<br>%{fullData.name}: $%{x:,.2f}"
                "<br>Limit: %{customdata[0]}"
                "<br>Deductible: %{customdata[1]}"
                "<br>Terms: %{customdata[2]}"
                "<br>Source: %{customdata[3]}<extra></extra>"
            )
        )
        figure = _style_figure(figure, height=400)
        figure.update_layout(
            margin={"l": 270, "r": 12, "t": 48, "b": 12}
        )
        figure.update_xaxes(
            title_text="Coverage-level base premium",
            tickprefix="$",
            separatethousands=True,
            showgrid=True,
            gridcolor="#E2E8F0"
        )
        st.plotly_chart(
            figure,
            use_container_width=True
        )
    else:
        st.info("No coverage premiums are available to chart.")


def render_coverage_details(documents):

    if not documents:
        st.info(
            "Upload and extract declaration pages to view coverage details."
        )
        return

    policies, _ = _prepare_policies(documents)

    coverage_names = sorted({
        _coverage_key(coverage)
        for policy in policies
        for coverage in policy.get("coverages", [])
    })

    if not coverage_names:
        st.info("No coverage details were extracted from these documents.")
        return

    # Build a compact matrix: one row per coverage and one column per insurer.
    # Source filenames, page citations, and coverage-level premiums are
    # intentionally excluded. Premiums remain in the separate premium section.
    matrix_rows = []

    for coverage_name in coverage_names:
        values_by_insurer = []
        terms_by_insurer = []

        for policy in policies:
            matches = [
                coverage
                for coverage in policy.get("coverages", [])
                if _coverage_key(coverage) == coverage_name
            ]

            if not matches:
                limit = "Not specified"
                deductible = "Not specified"
            else:
                limits = [
                    str(item.get("limit"))
                    for item in matches
                    if item.get("limit") not in (None, "", "Not identified")
                ]
                deductibles = [
                    str(item.get("deductible"))
                    for item in matches
                    if item.get("deductible") not in (
                        None, "", "Not identified"
                    )
                ]

                limit = " / ".join(dict.fromkeys(limits)) or "Not specified"
                deductible = (
                    " / ".join(dict.fromkeys(deductibles)) or "Not specified"
                )

            terms_by_insurer.append((limit, deductible))
            values_by_insurer.append((limit, deductible))

        # Highlight a row only when extracted terms differ between insurers.
        row_differs = len(set(terms_by_insurer)) > 1

        cells = [
            '<td class="coverage-name-cell">'
            f'{escape(str(coverage_name))}</td>'
        ]

        for limit, deductible in values_by_insurer:
            cell_class = (
                "coverage-value-cell coverage-different"
                if row_differs
                else "coverage-value-cell coverage-match"
            )
            cells.append(
                f'<td class="{cell_class}">'
                '<div class="coverage-value">'
                '<span class="coverage-value-label">Limit</span>'
                f'<span>{escape(limit)}</span>'
                '</div>'
                '<div class="coverage-value">'
                '<span class="coverage-value-label">Deductible</span>'
                f'<span>{escape(deductible)}</span>'
                '</div>'
                '</td>'
            )

        matrix_rows.append(f'<tr>{"".join(cells)}</tr>')

    insurer_headers = "".join(
        f'<th>{escape(str(policy["insurer_name"]))}</th>'
        for policy in policies
    )

    st.markdown(
        """
        <style>
        .simple-coverage-matrix {
            width: 100%;
            border-collapse: collapse;
            font-size: 0.9rem;
            min-width: 650px;
        }
        .simple-coverage-matrix th,
        .simple-coverage-matrix td {
            border: 1px solid #dce3ea;
            padding: 12px 14px;
            text-align: left;
            vertical-align: top;
        }
        .simple-coverage-matrix th {
            background: #f1f5f9;
            color: #243447;
            font-weight: 650;
        }
        .simple-coverage-matrix .coverage-name-cell {
            font-weight: 650;
            background: #f8fafc;
            min-width: 170px;
        }
        .simple-coverage-matrix .coverage-value-cell {
            min-width: 180px;
        }
        .simple-coverage-matrix .coverage-match {
            background: #f0fdf4;
        }
        .simple-coverage-matrix .coverage-different {
            background: #fff7ed;
        }
        .simple-coverage-matrix .coverage-value {
            display: flex;
            flex-direction: column;
            gap: 2px;
            margin-bottom: 8px;
        }
        .simple-coverage-matrix .coverage-value:last-child {
            margin-bottom: 0;
        }
        .simple-coverage-matrix .coverage-value-label {
            color: #64748b;
            font-size: 0.75rem;
            font-weight: 600;
            text-transform: uppercase;
            letter-spacing: 0.03em;
        }
        .simple-coverage-legend {
            color: #64748b;
            font-size: 0.8rem;
            margin: 8px 0 12px;
        }
        </style>
        """,
        unsafe_allow_html=True
    )

    st.markdown(
        '<div class="simple-coverage-matrix-wrapper" '
        'style="overflow-x:auto;">'
        '<table class="simple-coverage-matrix">'
        '<thead><tr><th>Coverage</th>'
        f'{insurer_headers}</tr></thead>'
        f'<tbody>{"".join(matrix_rows)}</tbody>'
        '</table></div>'
        '<div class="simple-coverage-legend">'
        'Green: extracted terms match across insurers. '
        'Amber: one or more extracted terms differ.</div>',
        unsafe_allow_html=True
    )