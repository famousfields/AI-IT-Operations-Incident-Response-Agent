"""The basic incident workflow (no LangGraph yet).

1. Receive application logs.
2. Send logs to Claude.
3. Receive a diagnosis.
4. Save the result.
"""

from sqlalchemy.orm import Session

from app.analysis import AnalysisError, Analyzer
from app.models import Incident
from app.schemas import IncidentCreate


def run_incident_workflow(payload: IncidentCreate, analyzer: Analyzer, db: Session) -> Incident:
    # 1. Receive application logs.
    incident = Incident(source=payload.source, service=payload.service, raw_logs=payload.logs)

    # 2 & 3. Send logs to Claude and receive a diagnosis.
    try:
        result = analyzer.diagnose(payload.logs, payload.service)
    except AnalysisError as exc:
        incident.status = "failed"
        incident.error = str(exc)
    else:
        incident.status = "analyzed"
        incident.diagnosis = result.diagnosis.model_dump()
        incident.model = result.model
        incident.input_tokens = result.input_tokens
        incident.output_tokens = result.output_tokens

    # 4. Save the result (failed analyses are saved too, so nothing is lost).
    db.add(incident)
    db.commit()
    db.refresh(incident)
    return incident
