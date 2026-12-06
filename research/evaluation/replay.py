"""Replay historical finals separately from hash-bound typed pipeline stages.

Both adapters fail closed on missing observations and never contact providers.
"""

from typing import Any, Dict, Optional
import json
import os
import hashlib


class ReplayError(Exception):
    """Raised when recorded replay data is missing, corrupted, or has mismatched hashes."""
    pass


class ReplayAdapter:
    """Lookup-only adapter for offline benchmark replay without live network access."""

    def __init__(self, record_path: str, expected_sha256: Optional[str] = None):
        self.record_path = record_path
        if not os.path.exists(record_path):
            raise ReplayError(f"Replay artifact path does not exist: {record_path}")

        with open(record_path, "r", encoding="utf-8") as f:
            content = f.read()

        if expected_sha256:
            digest = hashlib.sha256(content.encode("utf-8")).hexdigest()
            if digest != expected_sha256:
                raise ReplayError(
                    f"Replay artifact hash mismatch. Expected {expected_sha256}, got {digest}"
                )

        try:
            data = json.loads(content)
        except json.JSONDecodeError as e:
            raise ReplayError(f"Malformed replay JSON artifact: {e}")

        if isinstance(data, list):
            self.run_id = "unknown_replay_run"
            self.records = {
                item["question_id"]: item
                for item in data
                if isinstance(item, dict) and "question_id" in item
            }
        elif isinstance(data, dict):
            self.run_id = data.get("run_id", "unknown_replay_run")
            self.records = data.get("records", {})
        else:
            raise ReplayError("Replay artifact must be a JSON object or list")

    def get_record(self, question_id: str) -> Dict[str, Any]:
        """Fetch recorded outputs for a given question ID or fail explicitly."""
        if question_id not in self.records:
            raise ReplayError(
                f"Missing replay record for question ID '{question_id}'. "
                "Offline replay forbids implicit live fallback."
            )
        return self.records[question_id]

    def replay_retrieval(self, question_id: str) -> Dict[str, Any]:
        """Return recorded retrieval predictions."""
        rec = self.get_record(question_id)
        return {
            "question_id": question_id,
            "predicted_parents": rec.get("predicted_parents", []),
            "scores": rec.get("evidence_scores", []),
            "retrieval_mode": "replay",
        }

    def replay_agent_turn(self, question_id: str) -> Dict[str, Any]:
        """Return recorded agent answer, evidence, and serving model."""
        rec = self.get_record(question_id)
        return {
            "question_id": question_id,
            "answer_text": rec.get("answer_text", ""),
            "answer_blocks": rec.get("answer_blocks", []),
            "citations": rec.get("citations", []),
            "serving_model": rec.get("serving_model", "replay-model"),
            "status": rec.get("status", "completed"),
        }


class PipelineReplay:
    """Stage-level lookup that executes the real controller and release gate."""
    def __init__(self, traces, expected_config_hash, recorded_config_hash):
        if expected_config_hash!=recorded_config_hash:
            raise ReplayError('Pipeline replay effective configuration mismatch')
        self.stages={};self.retrievals={}
        self.lookup_error=None
        for trace in traces:
            for stage in trace['stages']:
                key=(stage['stage'],stage['input_hash'])
                if key in self.stages and self.stages[key]['output']!=stage['output']:
                    raise ReplayError('Conflicting stage replay records')
                self.stages[key]=stage
            for retrieval in trace['retrievals']:
                key=retrieval['input_hash']
                if key in self.retrievals and self.retrievals[key]!=retrieval:
                    raise ReplayError('Conflicting retrieval replay observations')
                self.retrievals[key]=retrieval
        self.expected_stage=''

    async def generate_step(self, *, messages, model, **kwargs):
        from backend.app.retrieval.context import digest
        from backend.app.agent.schemas import DraftAnswer,VerificationReport
        key=(self.expected_stage,digest(messages))
        if key not in self.stages:
            self.lookup_error=ReplayError('Missing stage/input/prompt hash: '+str(key))
            raise self.lookup_error
        schema=VerificationReport if self.expected_stage.startswith('audit') else DraftAnswer
        envelope='verification_report' if self.expected_stage.startswith('audit') else 'answer_draft'
        if self.stages[key]['output'] is None:
            attempt=self.stages[key].get('attempt')
            if not attempt or attempt['success']:
                self.lookup_error=ReplayError('Incomplete stage replay record')
                raise self.lookup_error
            raise RecordedProviderFailure(attempt)
        try: value=schema.model_validate(self.stages[key]['output'])
        except ValueError as e:
            self.lookup_error=ReplayError('Corrupt stage payload')
            raise self.lookup_error from e
        # Replay accounting is recorded usage, never a new serving model/latency.
        attempt=self.stages[key]['attempt']
        return {envelope:value,'usage':{'input_tokens':attempt['input_tokens'],'output_tokens':attempt['output_tokens']},
                'returned_model':attempt.get('returned_model'),'finish_reason':attempt.get('finish_reason')}

    async def retrieve(self, **kwargs):
        from backend.app.core.schemas import EvidenceResult
        from backend.app.retrieval.context import retrieval_key
        key=retrieval_key(kwargs['query'],kwargs['top_k'],kwargs['chunks'],kwargs['paper_id'],kwargs['retrieval_config'],kwargs['request_id'])
        if key not in self.retrievals:
            self.lookup_error=ReplayError('Missing retrieval observation hash: '+key)
            raise self.lookup_error
        row=self.retrievals[key]
        if row.get('error_type'):
            raise RuntimeError('Recorded retrieval error: '+row['error_type'])
        try:
            return EvidenceResult(request_id=kwargs['request_id'],paper_id=kwargs['paper_id'],status='ok',
                retrieval_mode=row['retrieval_mode'],fallback_reason=row['fallback_reason'],evidence=row['evidence'],
                candidate_passage_ids=row['candidate_passage_ids'])
        except ValueError as e: raise ReplayError('Corrupt retrieval observation') from e


class RecordedProviderFailure(RuntimeError):
    def __init__(self, attempt):
        super().__init__('Recorded provider failure: '+str(attempt['error_type']))
        self.error_type=attempt['error_type']
        self.usage={'input_tokens':attempt['input_tokens'],'output_tokens':attempt['output_tokens']}
        self.usage_estimated=attempt['usage_estimated']
        self.finish_reason=attempt.get('finish_reason')
        self.returned_model=attempt.get('returned_model')
