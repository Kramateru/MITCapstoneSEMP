"""Call simulation script uploads: CSV/XLSX/DOCX parsing into script rows.

Moved out of routes/call_simulation_routes.py, which re-exports these names.
"""

from __future__ import annotations

import os
import re
from backend.schemas import CallSimulationScenarioRowInput
from csv import reader as csv_reader
from fastapi import HTTPException
from typing import Any, Optional
from .common import _coerce_nonnegative_float

import logging

logger = logging.getLogger(__name__)


_pd = None


def _ensure_pandas():
    global _pd
    if _pd is not None:
        return _pd
    try:
        import importlib

        _pd = importlib.import_module('pandas')
        return _pd
    except Exception as exc:
        logger.warning('Pandas not available: %s', exc)
        _pd = None
        return None


def _normalize_actor_role(value: Optional[str]) -> str:
    return (value or "").strip().lower()


def _is_csr_actor(value: Optional[str]) -> bool:
    normalized = _normalize_actor_role(value)
    return normalized in {"csr", "agent", "trainee"}


def _normalize_uploaded_document_title(filename: Optional[str]) -> str:
    raw_name = os.path.splitext(os.path.basename(filename or ""))[0]
    cleaned = re.sub(r"[_\-]+", " ", raw_name)
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    return cleaned or "Call Simulation Scenario"


def _parse_uploaded_document_metadata(filename: Optional[str]) -> dict[str, str]:
    raw_name = os.path.splitext(os.path.basename(filename or ""))[0]
    collapsed_name = re.sub(r"\s+", " ", raw_name).strip()
    fallback = _normalize_uploaded_document_title(filename)
    if not collapsed_name:
        return {
            "title": fallback,
            "topic": fallback,
            "description": fallback,
        }

    underscore_parts = [
        re.sub(r"[-]+", " ", segment).strip()
        for segment in collapsed_name.split("_")
        if segment and segment.strip()
    ]
    if len(underscore_parts) >= 3:
        title = re.sub(r"\s+", " ", underscore_parts[0]).strip() or fallback
        topic = re.sub(r"\s+", " ", underscore_parts[1]).strip() or title
        description = re.sub(r"\s+", " ", " ".join(underscore_parts[2:])).strip() or topic
        return {
            "title": title,
            "topic": topic,
            "description": description,
        }

    dashed_parts = [
        re.sub(r"_+", " ", segment).strip()
        for segment in re.split(r"\s+-\s+", collapsed_name)
        if segment and segment.strip()
    ]
    if len(dashed_parts) >= 2:
        title = re.sub(r"\s+", " ", dashed_parts[0]).strip() or fallback
        topic = re.sub(r"\s+", " ", dashed_parts[1]).strip() or title
        description = re.sub(r"\s+", " ", " ".join(dashed_parts[2:])).strip() or fallback
        return {
            "title": title,
            "topic": topic,
            "description": description,
        }

    return {
        "title": fallback,
        "topic": fallback,
        "description": fallback,
    }


def _parse_document_row_columns(raw_line: str) -> Optional[list[str]]:
    line = str(raw_line or "").strip()
    if not line:
        return None

    for delimiter in ("\t", "|"):
        if delimiter in line:
            columns = [part.strip() for part in line.split(delimiter, 3)]
            return columns if len(columns) >= 4 else None

    try:
        parsed = next(csv_reader([line]))
    except Exception:
        parsed = []
    cleaned = [part.strip() for part in parsed if part is not None]
    if len(cleaned) < 4:
        return None
    if len(cleaned) == 4:
        return cleaned
    actor = cleaned[0]
    scenario = cleaned[-1]
    score = cleaned[-2]
    script = ",".join(cleaned[1:-2]).strip()
    return [actor, script, score, scenario]


def _looks_like_bulk_upload_header(columns: list[str]) -> bool:
    if len(columns) < 4:
        return False
    normalized = [str(value or "").strip().lower() for value in columns[:4]]
    return normalized == ["actor", "script", "score", "scenario"]


def _normalize_bulk_upload_columns(dataframe: Any, required_columns: list[str]) -> Any:
    pd = _ensure_pandas()
    if pd is None:
        raise HTTPException(status_code=503, detail='Pandas is required for spreadsheet uploads but is not installed.')

    normalized_header_map: dict[str, str] = {
        str(column).strip().lower(): column for column in dataframe.columns
    }
    mapped_columns: dict[str, Any] = {}

    for expected in required_columns:
        normalized_key = expected.strip().lower()
        if normalized_key in normalized_header_map:
            mapped_columns[normalized_header_map[normalized_key]] = expected

    if len(mapped_columns) != len(required_columns):
        raise HTTPException(
            status_code=400,
            detail=(
                f"Missing required columns: {', '.join(required_columns)}. "
                "Use exact column names or any case-insensitive variant."
            ),
        )

    return dataframe.rename(columns=mapped_columns)


def _build_bulk_upload_rows_from_dataframe(dataframe: Any) -> tuple[list[dict[str, Any]], int, list[str]]:
    pd = _ensure_pandas()
    if pd is None:
        raise HTTPException(status_code=503, detail='Pandas is required for spreadsheet uploads but is not installed.')
    required_columns = ["Actor", "Script", "Score", "Scenario"]
    try:
        dataframe = _normalize_bulk_upload_columns(dataframe, required_columns)
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(
            status_code=400,
            detail=(
                "Error parsing spreadsheet upload. Ensure the first row contains Actor, Script, Score, and Scenario columns. "
                f"{exc}"
            ),
        ) from exc

    script_rows: list[dict[str, Any]] = []
    failed_rows = 0
    errors: list[str] = []

    for index, row in dataframe.iterrows():
        actor = str(row.get("Actor", "")).strip()
        script = str(row.get("Script", "")).strip()
        scenario_text = str(row.get("Scenario", "")).strip()
        score_value = row.get("Score", 0)

        if not actor or not script or not scenario_text:
            failed_rows += 1
            errors.append(f"Row {index + 2}: Actor, Script, and Scenario are required.")
            continue

        score = 0.0
        if _is_csr_actor(actor):
            if pd.isna(score_value):
                failed_rows += 1
                errors.append(f"Row {index + 2}: CSR rows need a numeric Score.")
                continue
            try:
                score = float(score_value)
            except Exception:
                failed_rows += 1
                errors.append(f"Row {index + 2}: CSR rows need a numeric Score.")
                continue

            if score < 0:
                failed_rows += 1
                errors.append(f"Row {index + 2}: Score must be zero or greater.")
                continue
        else:
            try:
                score = 0.0 if pd.isna(score_value) or score_value in (None, "") else float(score_value)
            except Exception:
                score = 0.0

        script_rows.append(
            {
                "actor": actor,
                "script": script,
                "score": round(score, 2),
                "scenario": scenario_text,
                "source_row": index + 2,
            }
        )

    return script_rows, failed_rows, errors


def _build_bulk_upload_rows_from_document(
    *,
    paragraphs: list[str],
    filename: Optional[str],
) -> tuple[list[dict[str, Any]], int, list[str], Optional[str]]:
    cleaned_paragraphs = [str(paragraph or "").strip() for paragraph in paragraphs if str(paragraph or "").strip()]
    if not cleaned_paragraphs:
        raise HTTPException(
            status_code=400,
            detail="The uploaded document is empty. Add a description paragraph followed by Actor, Script, Score, and Scenario lines.",
        )

    first_line_columns = _parse_document_row_columns(cleaned_paragraphs[0])
    if first_line_columns and _looks_like_bulk_upload_header(first_line_columns):
        description = _normalize_uploaded_document_title(filename)
        candidate_lines = cleaned_paragraphs
    else:
        description = cleaned_paragraphs[0]
        candidate_lines = cleaned_paragraphs[1:] if len(cleaned_paragraphs) > 1 else cleaned_paragraphs
    script_rows: list[dict[str, Any]] = []
    errors: list[str] = []
    failed_rows = 0

    for index, line in enumerate(candidate_lines, start=2 if len(cleaned_paragraphs) > 1 else 1):
        columns = _parse_document_row_columns(line)
        if not columns:
            continue
        if _looks_like_bulk_upload_header(columns):
            continue

        actor, script, score_raw, scenario_text = columns[:4]
        actor = actor.strip()
        script = script.strip()
        scenario_text = scenario_text.strip()

        if not actor or not script or not scenario_text:
            failed_rows += 1
            errors.append(f"Line {index}: Actor, Script, and Scenario are required.")
            continue

        if _is_csr_actor(actor):
            try:
                score = float(score_raw)
            except Exception:
                failed_rows += 1
                errors.append(f"Line {index}: CSR rows need a numeric Score.")
                continue
            if score < 0:
                failed_rows += 1
                errors.append(f"Line {index}: Score must be zero or greater.")
                continue
        else:
            try:
                score = float(score_raw) if str(score_raw).strip() else 0.0
            except Exception:
                score = 0.0

        script_rows.append(
            {
                "actor": actor,
                "script": script,
                "score": round(max(score, 0.0), 2),
                "scenario": scenario_text,
                "source_row": index,
            }
        )

    if not script_rows:
        example_title = _normalize_uploaded_document_title(filename)
        raise HTTPException(
            status_code=400,
            detail=(
                "No structured scenario rows were found in the document. "
                "Use the first paragraph as the description, then add lines like "
                "`Actor | Script | Score | Scenario`. "
                f"Example title: {example_title}."
            ),
        )

    return script_rows, failed_rows, errors, description


def _normalize_script_rows_payload(
    rows: list[CallSimulationScenarioRowInput | dict[str, Any]],
) -> list[dict[str, Any]]:
    normalized_rows: list[dict[str, Any]] = []
    for index, row in enumerate(rows, start=1):
        if isinstance(row, CallSimulationScenarioRowInput):
            actor_name = row.actor_name
            script = row.script
            scenario_label = row.scenario
            score_value = row.score
            audio_url = row.audio_url
        else:
            actor_name = row.get("actor_name") or row.get("actor") or ""
            script = row.get("script") or ""
            scenario_label = row.get("scenario") or ""
            score_value = row.get("score")
            audio_url = row.get("audio_url")

        actor_text = str(actor_name or "").strip()
        script_text = str(script or "").strip()
        scenario_text = str(scenario_label or "").strip()
        audio_url_text = str(audio_url or "").strip()
        if not actor_text or not scenario_text:
            continue
        if not script_text and not audio_url_text:
            continue
        if _is_csr_actor(actor_text) and not script_text:
            continue

        normalized_rows.append(
            {
                "row_index": int(row.get("row_index") or row.get("source_row") or index) if isinstance(row, dict) else index,
                "actor": actor_text,
                "actor_name": actor_text,
                "script": script_text,
                "score": _coerce_nonnegative_float(score_value, fallback=0.0),
                "scenario": scenario_text,
                "audio_url": audio_url_text or None,
            }
        )

    return normalized_rows
