
from pydantic import BaseModel, Field
from typing import Optional

class ProfitRequest(BaseModel):
    price_cny: float
    cost_cny: float
    shipping_cny: float = 0
    platform_fee_rate: float = 0
    ad_rate: float = 0
    return_rate: float = 0
    return_loss_rate: float = 0
    fixed_cost_cny: float = 0

class Weights(BaseModel):
    demand: float = 0.25
    competition: float = 0.20
    margin: float = 0.25
    trend: float = 0.15
    risk: float = 0.15

class SelectionRequest(BaseModel):
    keyword: str
    market: str = "both"
    budget_cny: float = 10000
    weights: Optional[Weights] = None
    use_real: bool = True

class TriageRequest(BaseModel):
    text: str
    order_hint: Optional[str] = None

class ApproveRequest(BaseModel):
    approver: str = ""
    final_text: str | None = None

class ImportRecord(BaseModel):
    platform: str
    title: str
    url: str
    likes: Optional[int] = None
    comments: Optional[int] = None
    ts: Optional[str] = None

class ImportRequest(BaseModel):
    source_name: str
    records: list

class TeamRunRequest(BaseModel):
    goal: str
    market: Optional[str] = "all"

class ResumeRequest(BaseModel):
    decision: str

class AnalysisStartRequest(BaseModel):
    question: str
    market: Optional[str] = "both"

class AnalysisFollowupRequest(BaseModel):
    question: str

class KnowledgeImportRequest(BaseModel):
    url: Optional[str] = None
    text: Optional[str] = None
    scene: str = "general"
    market: str = "both"

class PipelineStartRequest(BaseModel):
    category: str
    market: str = "both"
    budget_cny: float = 10000

class PipelineApproveRequest(BaseModel):
    gate: str
    decision: str
    reason: Optional[str] = None
