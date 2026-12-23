from pydantic import BaseModel
from typing import Optional
from enum import Enum


class ActionType(str, Enum):
    DELEGATE = "delegate"
    API_CALL = "api_call"
    PAYMENT = "payment"
    DECISION = "decision"
    OUTPUT = "output"
    VERIFY = "verify"


class Receipt(BaseModel):
    job_id: str
    agent_id: str
    agent_address: str
    action_type: ActionType
    input_hash: str
    output_hash: str
    parent_job_id: Optional[str] = None
    timestamp: int
    receipt_hash: str
    tx_hash: Optional[str] = None
    # On-chain linking: every receipt in one pipeline run shares root_job_id, and
    # parent_receipt_id is the parent's on-chain receipt id (not a job id).
    root_job_id: Optional[str] = None
    receipt_id: Optional[str] = None
    parent_receipt_id: Optional[str] = None
    passed: bool = True


class AgentIdentity(BaseModel):
    name: str
    role: str
    address: str
    agent_id: Optional[str] = None
    on_chain: bool = False


class JobResult(BaseModel):
    job_id: str
    agent_name: str
    output: str
    receipt: Receipt
    sub_results: list["JobResult"] = []
